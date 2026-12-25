from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from modelforge_api.api.authorization import BODY_SCOPED_CAPABILITY
from modelforge_api.api.routes.serving import get_serving_service
from modelforge_api.domain.projects import ProjectCreate, ProjectRequirementCreate
from modelforge_api.domain.serving import ServiceClientCreate
from modelforge_api.main import app
from modelforge_api.persistence.models import Base, ServiceClient, ServiceCredential
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.projects import ProjectService
from modelforge_api.services.serving import ServingError, ServingService
from modelforge_api.services.transient_payloads import MemoryPayloadStore
from modelforge_api.settings import Settings, get_settings


def body(model: str) -> dict[str, Any]:
    return {"model": model, "messages": [{"role": "user", "content": "hallo"}]}


@dataclass
class ChatEnv:
    client: TestClient
    service: ServingService
    general_key: str
    unbound_general_key: str
    portfolio_creative_key: str
    privatemuse_creative_key: str
    multi_scope_key: str
    embedding_key: str

    def _headers(self, key: str | None) -> dict[str, str]:
        return {} if key is None else {"Authorization": f"Bearer {key}"}

    def post(self, path: str, *, key: str | None, json: dict[str, Any]) -> Any:
        return self.client.post(path, headers=self._headers(key), json=json)

    def get(self, path: str, *, key: str | None) -> Any:
        return self.client.get(path, headers=self._headers(key))


def _client(
    service: ServingService,
    name: str,
    capabilities: list[str],
    project_key: str | None,
    binding_id: Any = None,
) -> str:
    created = service.create_client(
        ServiceClientCreate(
            name=name,
            allowed_capabilities=capabilities,
            project_key=project_key,
            project_binding_id=binding_id,
            integration_environment="lab" if project_key else None,
            purpose="chat authorization test" if project_key else None,
            credential_expires_at=datetime.now(UTC) + timedelta(days=30),
            workload_priority="interactive",
        )
    )
    return created.credential


@pytest.fixture
def chat_env() -> Iterator[ChatEnv]:
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    settings = Settings(_env_file=None, env="test")
    with Session(engine) as session:
        service = ServingService(session, settings, ManifestRegistry(), MemoryPayloadStore())
        projects = ProjectService(service)
        for key in ("portfolio", "privatemuse"):
            projects.create(
                ProjectCreate(key=key, name=key, description="chat test", owner="Alice")
            )
        bound: dict[tuple[str, str], Any] = {}
        for project, capability in (
            ("portfolio", "assistant.general@2"),
            ("portfolio", "assistant.fast@1"),
            ("portfolio", "assistant.creative@1"),
            ("portfolio", "rag.embedding@1"),
            ("privatemuse", "assistant.creative@1"),
        ):
            workspace = projects.bind(
                project, ProjectRequirementCreate(capability=capability, migration_support="reindex")
            )
            bound[(project, capability)] = next(
                item.id for item in workspace.requirements if item.capability == capability
            )
        general_key = _client(service, "general-client", ["assistant.general@2"], "portfolio")
        unbound_key = _client(service, "unbound-client", ["assistant.general@2"], None)
        portfolio_creative = _client(
            service, "portfolio-creative", ["assistant.creative@1"], "portfolio"
        )
        privatemuse_creative = _client(
            service, "privatemuse-creative", ["assistant.creative@1"], "privatemuse"
        )
        multi_scope = _client(service, "multi-scope", ["assistant.general@2"], "portfolio")
        # The API refuses multi-scope project clients; force the row to prove the binding still holds.
        widened = session.scalars(select(ServiceClient).where(ServiceClient.name == "multi-scope")).one()
        widened.allowed_capabilities = ["assistant.general@2", "assistant.fast@1"]
        session.commit()
        embedding_key = _client(service, "embedding-client", ["rag.embedding@1"], "portfolio")
        app.dependency_overrides[get_settings] = lambda: settings
        app.dependency_overrides[get_serving_service] = lambda: service
        try:
            yield ChatEnv(
                client=TestClient(app),
                service=service,
                general_key=general_key,
                unbound_general_key=unbound_key,
                portfolio_creative_key=portfolio_creative,
                privatemuse_creative_key=privatemuse_creative,
                multi_scope_key=multi_scope,
                embedding_key=embedding_key,
            )
        finally:
            app.dependency_overrides.clear()
    engine.dispose()


def test_key_for_general_cannot_call_fast(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/chat/completions", key=chat_env.general_key, json=body("assistant.fast@1")
    )
    assert response.status_code == 401 and response.json()["error"]["code"] == "CAPABILITY_NOT_AUTHORIZED"


def test_unbound_credential_is_refused(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/chat/completions", key=chat_env.unbound_general_key, json=body("assistant.general@2")
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "CAPABILITY_NOT_AUTHORIZED"
    assert chat_env.get("/v1/models", key=chat_env.unbound_general_key).status_code == 401


def test_creative_refused_for_other_project_even_if_granted(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/chat/completions",
        key=chat_env.portfolio_creative_key,
        json=body("assistant.creative@1"),
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "CAPABILITY_NOT_AUTHORIZED"


def test_creative_is_allowed_for_privatemuse(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/chat/completions",
        key=chat_env.privatemuse_creative_key,
        json=body("assistant.creative@1"),
    )
    assert_reached_serving(response)


def assert_reached_serving(response: Any) -> None:
    """Authorized: the request got past every credential check to serving (nothing deployed)."""

    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "CAPABILITY_UNAVAILABLE"


def test_authorized_chat_reaches_serving(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/chat/completions", key=chat_env.general_key, json=body("assistant.general@2")
    )
    assert_reached_serving(response)


def test_models_lists_only_allowed_chat_capabilities(chat_env: ChatEnv) -> None:
    response = chat_env.get("/v1/models", key=chat_env.general_key)
    assert response.status_code == 200
    assert [m["id"] for m in response.json()["data"]] == ["assistant.general@2"]


def test_models_hides_restricted_capability_from_other_projects(chat_env: ChatEnv) -> None:
    other = chat_env.get("/v1/models", key=chat_env.portfolio_creative_key)
    assert other.status_code == 200 and other.json()["data"] == []
    owner = chat_env.get("/v1/models", key=chat_env.privatemuse_creative_key)
    assert [m["id"] for m in owner.json()["data"]] == ["assistant.creative@1"]


def test_missing_and_garbage_credentials_are_refused(chat_env: ChatEnv) -> None:
    for key in (None, "mf_not-a-real-key"):
        assert chat_env.post(
            "/v1/chat/completions", key=key, json=body("assistant.general@2")
        ).status_code == 401
        assert chat_env.get("/v1/models", key=key).status_code == 401


def test_unknown_model_is_not_served(chat_env: ChatEnv) -> None:
    """A model that is not a chat capability is not found (the OpenAI route's 404)."""

    for model in ("assistant.nope@1", "assistant.ops@1", "assistant.general@1", "rag.embedding@1"):
        response = chat_env.post(
            "/v1/chat/completions", key=chat_env.general_key, json=body(model)
        )
        assert response.status_code == 404, model
        assert response.json()["error"]["code"] == "CAPABILITY_NOT_FOUND", model


def test_unknown_model_still_needs_a_valid_credential(chat_env: ChatEnv) -> None:
    for key in (None, "mf_not-a-real-key"):
        response = chat_env.post("/v1/chat/completions", key=key, json=body("assistant.nope@1"))
        assert response.status_code == 401


def test_revoked_expired_and_disabled_credentials_are_refused(chat_env: ChatEnv) -> None:
    session = chat_env.service.session
    credential = session.scalars(
        select(ServiceCredential).order_by(ServiceCredential.created_at).limit(1)
    ).one()
    client = session.get(ServiceClient, credential.service_client_id)
    assert client is not None and client.name == "general-client"

    credential.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()
    assert chat_env.get("/v1/models", key=chat_env.general_key).status_code == 401
    assert chat_env.post(
        "/v1/chat/completions", key=chat_env.general_key, json=body("assistant.general@2")
    ).status_code == 401

    credential.expires_at = None
    credential.revoked_at = datetime.now(UTC)
    session.commit()
    assert chat_env.get("/v1/models", key=chat_env.general_key).status_code == 401

    credential.revoked_at = None
    client.status = "disabled"
    session.commit()
    assert chat_env.get("/v1/models", key=chat_env.general_key).status_code in {401, 403}
    assert chat_env.post(
        "/v1/chat/completions", key=chat_env.general_key, json=body("assistant.general@2")
    ).status_code in {401, 403}


def test_scoped_key_for_another_capability_cannot_use_chat(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/chat/completions", key=chat_env.embedding_key, json=body("assistant.general@2")
    )
    assert response.status_code == 401
    assert chat_env.get("/v1/models", key=chat_env.embedding_key).json()["data"] == []


def test_chat_key_cannot_reach_other_capability_routes(chat_env: ChatEnv) -> None:
    response = chat_env.post(
        "/v1/embeddings", key=chat_env.general_key, json={"input": "tekst"}
    )
    assert response.status_code in {401, 403}


def test_multi_scope_key_is_bound_to_its_binding_capability(chat_env: ChatEnv) -> None:
    allowed = chat_env.post(
        "/v1/chat/completions", key=chat_env.multi_scope_key, json=body("assistant.general@2")
    )
    assert_reached_serving(allowed)
    other = chat_env.post(
        "/v1/chat/completions", key=chat_env.multi_scope_key, json=body("assistant.fast@1")
    )
    assert other.status_code in {401, 403}


def test_authorize_chat_rejects_evidence_for_a_different_credential(chat_env: ChatEnv) -> None:
    service = chat_env.service
    _client_row, evidence = service.authenticate_with_evidence(
        f"Bearer {chat_env.general_key}", BODY_SCOPED_CAPABILITY
    )
    with pytest.raises(ServingError) as raised:
        service.authorize_chat(
            evidence, f"Bearer {chat_env.multi_scope_key}", "assistant.general@2"
        )
    assert raised.value.status_code in {401, 403}
    assert raised.value.code == "CAPABILITY_NOT_AUTHORIZED"


def test_body_scoped_authentication_does_not_authorize_a_concrete_capability(
    chat_env: ChatEnv,
) -> None:
    with pytest.raises(ServingError) as raised:
        chat_env.service.authenticate(f"Bearer {chat_env.general_key}", "assistant.fast@1")
    assert raised.value.code == "CAPABILITY_NOT_AUTHORIZED"
