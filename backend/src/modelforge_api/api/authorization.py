from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Final

from fastapi import Depends, Header, HTTPException, Request

from modelforge_api.domain.operator_identity import parse_operator_identities
from modelforge_api.settings import Settings, get_settings


class PrincipalRole(StrEnum):
    """Closed operator-console roles, ordered from read-only to security administration."""

    VIEWER = "viewer"
    OPERATOR = "operator"
    ADMIN = "admin"


class AccessBoundary(StrEnum):
    """Mutually exclusive request authentication boundaries.

    The control-plane boundary is deliberately the default. New endpoints therefore fail closed
    behind the human operator credential until their narrower machine/public policy is explicitly
    recorded here and in the route inventory tests.
    """

    PUBLIC = "public"
    SINGLE_USE_ENROLLMENT = "single_use_enrollment"
    NODE = "node"
    CAPABILITY_CLIENT = "capability_client"
    CONTROL_PLANE = "control_plane"


_PUBLIC_REQUESTS = {
    ("POST", "/api/v1/operator/login"),
    ("GET", "/"),
    ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/health/ready"),
    ("GET", "/api/v1/version"),
}
_INTERACTIVE_API_PATHS = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}
_NODE_REQUESTS = {
    ("POST", "/api/v1/agent/heartbeat"),
    ("PUT", "/api/v1/agent/inventory"),
    ("PUT", "/api/v1/agent/telemetry"),
    ("PUT", "/api/v1/agent/ollama-inventory"),
    ("GET", "/api/v1/agent/artifact-jobs/next"),
    ("POST", "/api/v1/agent/artifact-jobs/{job_id}/progress"),
    ("POST", "/api/v1/agent/artifact-jobs/{job_id}/complete"),
    ("POST", "/api/v1/agent/artifact-jobs/{job_id}/fail"),
    ("GET", "/api/v1/agent/runtime-probes/next"),
    ("POST", "/api/v1/agent/runtime-probes/{probe_id}/progress"),
    ("POST", "/api/v1/agent/runtime-probes/{probe_id}/complete"),
    ("POST", "/api/v1/agent/runtime-probes/{probe_id}/fail"),
    ("GET", "/api/v1/agent/serving-jobs/next"),
    ("POST", "/api/v1/agent/serving-jobs/{job_id}/complete"),
    ("POST", "/api/v1/agent/serving-jobs/{job_id}/fail"),
    ("POST", "/api/v1/agent/serving-jobs/{job_id}/chunks"),
    ("POST", "/api/v1/agent/serving-jobs/{job_id}/cancellation"),
    ("POST", "/api/v1/agent/serving-jobs/{job_id}/cancelled"),
    ("POST", "/api/v1/agent/serving-state"),
    ("GET", "/api/v1/agent/external-creative/demand"),
}
_NODE_PARAMETERIZED_REQUESTS = (
    ("POST", re.compile(r"^/api/v1/agent/artifact-jobs/[^/]+/(?:progress|complete|fail)$")),
    ("POST", re.compile(r"^/api/v1/agent/runtime-probes/[^/]+/(?:progress|complete|fail)$")),
    ("POST", re.compile(r"^/api/v1/agent/serving-jobs/[^/]+/(?:complete|fail|chunks|cancellation|cancelled)$")),
)
# Routes whose capability is named in the request body (or is the caller's whole chat scope). The
# middleware authenticates the credential and its project binding up front; the per-capability check
# runs once the body is parsed (ServingService.authorize_chat).
BODY_SCOPED_CAPABILITY: Final = "*"
_CAPABILITY_REQUIREMENTS = {
    ("POST", "/api/v1/capabilities/assistant.ops@1/invoke"): "assistant.ops@1",
    ("POST", "/api/v1/capabilities/creative.resource@1/allocations"): "creative.resource@1",
    ("POST", "/api/v1/capabilities/creative.resource@1/profiles/observations"): "creative.resource@1",
    ("POST", "/api/v1/capabilities/creative.cpu.resource@1/allocations"): "creative.cpu.resource@1",
    ("GET", "/api/v1/capabilities/creative.cpu.resource@1/allocations/lookup"): "creative.cpu.resource@1",
    ("POST", "/api/v1/capabilities/rag.embedding@1/invoke"): "rag.embedding@1",
    ("POST", "/api/v1/capabilities/rag.reranking@1/invoke"): "rag.reranking@1",
    ("POST", "/api/v1/capabilities/document.ocr@1/invoke"): "document.ocr@1",
    ("POST", "/api/v1/capabilities/vision.embedding@1/invoke"): "vision.embedding@1",
    ("POST", "/api/v1/capabilities/speech.transcription@1/invoke"): "speech.transcription@1",
    ("POST", "/api/v1/capability-experiments/{route_key}/invoke"): "rag.embedding@1",
    ("POST", "/v1/embeddings"): "rag.embedding@1",
    ("POST", "/v1/chat/completions"): BODY_SCOPED_CAPABILITY,
    ("GET", "/v1/models"): BODY_SCOPED_CAPABILITY,
}
for _capability in (
    "assistant.ops@1",
    "rag.embedding@1", "rag.reranking@1", "document.ocr@1",
    "vision.embedding@1", "speech.transcription@1",
):
    _CAPABILITY_REQUIREMENTS[("GET", f"/api/v1/capabilities/{_capability}/check")] = _capability
_CAPABILITY_CLIENT_REQUESTS = set(_CAPABILITY_REQUIREMENTS)
_CAPABILITY_REQUIREMENTS[("GET", "/api/v1/selected-model-comparisons/assigned")] = "rag.embedding@1"
_CAPABILITY_CLIENT_REQUESTS.add(("GET", "/api/v1/selected-model-comparisons/assigned"))
_CAPABILITY_EXPERIMENT_REQUEST = re.compile(r"^/api/v1/capability-experiments/[^/]+/invoke$")
_CREATIVE_ALLOCATION_REQUEST = re.compile(r"^/api/v1/capabilities/creative\.resource@1/allocations/[^/]+(?:/(?:attest|heartbeat|release|uncertain))?$")
_CREATIVE_CPU_ALLOCATION_REQUEST = re.compile(
    r"^/api/v1/capabilities/creative\.cpu\.resource@1/allocations/[^/]+"
    r"(?:/(?:completion|heartbeat|release|uncertain))?$"
)
_COMPARISON_CONSUMER_REQUEST = re.compile(
    r"^/api/v1/selected-model-comparisons/[^/]+/(claim|progress|result|finish)$"
)


def access_boundary_for_request(
    method: str,
    path: str,
) -> AccessBoundary:
    """Classify an HTTP request without reading its body or accepting credential aliases."""

    normalized_method = method.upper()
    if (normalized_method, path) in _PUBLIC_REQUESTS:
        return AccessBoundary.PUBLIC
    if path in _INTERACTIVE_API_PATHS:
        # These routes exist only when the FastAPI app is explicitly constructed for development.
        # In test/production they must reach routing unauthenticated so the disabled surface is a
        # genuine 404 rather than an operator-auth challenge that reveals a hidden endpoint.
        return AccessBoundary.PUBLIC
    if normalized_method == "POST" and path == "/api/v1/agent/enroll":
        return AccessBoundary.SINGLE_USE_ENROLLMENT
    if (normalized_method, path) in _NODE_REQUESTS or any(
        normalized_method == rule_method and pattern.fullmatch(path)
        for rule_method, pattern in _NODE_PARAMETERIZED_REQUESTS
    ):
        return AccessBoundary.NODE
    if (normalized_method, path) in _CAPABILITY_CLIENT_REQUESTS or (
        normalized_method in {"GET", "POST"} and _CREATIVE_ALLOCATION_REQUEST.fullmatch(path)
    ) or (
        normalized_method in {"GET", "POST"}
        and _CREATIVE_CPU_ALLOCATION_REQUEST.fullmatch(path)
    ) or (
        normalized_method == "POST" and (
            _CAPABILITY_EXPERIMENT_REQUEST.fullmatch(path)
            or _COMPARISON_CONSUMER_REQUEST.fullmatch(path)
        )
    ):
        return AccessBoundary.CAPABILITY_CLIENT
    return AccessBoundary.CONTROL_PLANE


def required_capability_for_request(method: str, path: str) -> str | None:
    """Return the exact capability scope for a registered project-facing route."""

    normalized_method = method.upper()
    requirement = _CAPABILITY_REQUIREMENTS.get((normalized_method, path))
    if requirement is not None:
        return requirement
    if normalized_method in {"GET", "POST"} and _CREATIVE_ALLOCATION_REQUEST.fullmatch(path):
        return "creative.resource@1"
    if (
        normalized_method in {"GET", "POST"}
        and _CREATIVE_CPU_ALLOCATION_REQUEST.fullmatch(path)
    ):
        return "creative.cpu.resource@1"
    if normalized_method == "POST" and (
        _CAPABILITY_EXPERIMENT_REQUEST.fullmatch(path)
        or _COMPARISON_CONSUMER_REQUEST.fullmatch(path)
    ):
        return "rag.embedding@1"
    return None


def request_body_limit_bytes(settings: Settings, boundary: AccessBoundary) -> int:
    """Select an explicit pre-parser body limit for every request boundary."""

    if boundary is AccessBoundary.CAPABILITY_CLIENT:
        return settings.gateway_max_payload_bytes
    if boundary in {AccessBoundary.NODE, AccessBoundary.SINGLE_USE_ENROLLMENT}:
        return settings.node_agent_max_payload_bytes
    return settings.control_plane_max_payload_bytes


_ROLE_RANK = {
    PrincipalRole.VIEWER: 0,
    PrincipalRole.OPERATOR: 1,
    PrincipalRole.ADMIN: 2,
}


@dataclass(frozen=True, slots=True)
class Principal:
    """An authenticated human/control-plane principal.

    Node and capability credentials deliberately never become a ``Principal``. Their separate
    dependencies remain the only way into node-agent and inference surfaces, preventing credential
    confusion at the type and dependency boundaries.
    """

    subject: str
    role: PrincipalRole
    authentication_method: str
    credential_id: str | None = None
    expires_at: datetime | None = None

    def permits(self, required: PrincipalRole) -> bool:
        return _ROLE_RANK[self.role] >= _ROLE_RANK[required]


def authenticate_operator_token(settings: Settings, token: str | None) -> Principal:
    """Authenticate a named expiring human key or the legacy bootstrap administrator."""

    configured = settings.operator_api_key
    document = settings.operator_identities
    identities = parse_operator_identities(document.get_secret_value()) if (
        document is not None and document.get_secret_value()
    ) else ()
    if not identities and (configured is None or not configured.get_secret_value()):
        raise HTTPException(status_code=503, detail="operator API authentication is not configured")
    if token is None or len(token) > 512 or token.startswith(("mfopm_", "mfsvc_", "mfnode_", "mfenroll_")):
        raise HTTPException(status_code=401, detail="invalid operator credential")
    if token.startswith("mfop_"):
        if not re.fullmatch(r"mfop_[A-Za-z0-9_-]{43}", token):
            raise HTTPException(status_code=401, detail="invalid operator credential")
        digest = hashlib.sha256(token.encode()).hexdigest()
        for identity in identities:
            if hmac.compare_digest(digest, identity.token_sha256):
                if identity.expires_at <= datetime.now(UTC):
                    raise HTTPException(status_code=401, detail="invalid operator credential")
                return Principal(
                    subject=identity.subject,
                    role=PrincipalRole(identity.role),
                    authentication_method="named_operator_key",
                    credential_id=identity.credential_id,
                    expires_at=identity.expires_at,
                )
        # The named namespace never falls back to the legacy administrator.
        raise HTTPException(status_code=401, detail="invalid operator credential")
    if configured is not None and hmac.compare_digest(
        token.encode("utf-8"), configured.get_secret_value().encode("utf-8")
    ):
        return Principal(
            subject="legacy-operator",
            role=PrincipalRole.ADMIN,
            authentication_method="legacy_admin_token",
        )
    if configured is not None and token.startswith("mfpw_"):
        from modelforge_api.services.operator_password import verify_session

        password_hash = settings.operator_password_hash
        if password_hash is not None and verify_session(
            token, configured.get_secret_value(), password_hash.get_secret_value()
        ):
            return Principal(
                "password-operator", PrincipalRole.ADMIN, "password_session",
                expires_at=datetime.fromtimestamp(int(token[5:].split(".")[1]), UTC),
            )
    raise HTTPException(status_code=401, detail="invalid operator credential")


def operator_token_from_headers(admin_token: str | None, authorization: str | None) -> str | None:
    if admin_token is not None:
        return admin_token
    if authorization is not None and authorization.startswith("Bearer mfpw_"):
        return authorization.removeprefix("Bearer ")
    return None


def authenticate_operator_principal(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
    token: Annotated[str | None, Header(alias="X-ModelForge-Admin-Token")] = None,
) -> Principal:
    """Reuse the pre-body principal and retain a safe direct-dependency fallback."""

    principal = getattr(request.state, "principal", None)
    if isinstance(principal, Principal):
        return principal
    return authenticate_operator_token(
        settings, operator_token_from_headers(token, request.headers.get("authorization"))
    )


AuthenticatedPrincipal = Annotated[Principal, Depends(authenticate_operator_principal)]


def _require_role(principal: Principal, required: PrincipalRole) -> Principal:
    if not principal.permits(required):
        raise HTTPException(
            status_code=403,
            detail=f"This action requires the {required.value} role; your role is {principal.role.value}.",
        )
    return principal


def require_viewer(principal: AuthenticatedPrincipal) -> Principal:
    return _require_role(principal, PrincipalRole.VIEWER)


def require_operator(principal: AuthenticatedPrincipal) -> Principal:
    return _require_role(principal, PrincipalRole.OPERATOR)


def require_admin(principal: AuthenticatedPrincipal) -> Principal:
    return _require_role(principal, PrincipalRole.ADMIN)


Viewer = Annotated[Principal, Depends(require_viewer)]
Operator = Annotated[Principal, Depends(require_operator)]
Admin = Annotated[Principal, Depends(require_admin)]
