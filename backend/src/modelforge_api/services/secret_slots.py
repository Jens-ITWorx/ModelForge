"""A single versioned, write-only HF control-plane secret; no generic vault."""
from __future__ import annotations

import base64
import binascii
import json
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Principal, PrincipalRole
from modelforge_api.db import rows_affected
from modelforge_api.domain.secret_slots import (
    SLOT,
    DeploymentSecretMetadata,
    SecretSlotCatalog,
    SecretSlotMetadata,
    SecretSlotRequest,
    SecretSlotRevoke,
    SecretSlotSet,
    SecretSlotVersionRequest,
    SecretVersionMetadata,
)
from modelforge_api.persistence.models import (
    ManagedOperatorCredential,
    ManagedOperatorCredentialActivation,
    ManagedOperatorIdentity,
    ManagedOperatorState,
    SecretSlotActivation,
    SecretSlotState,
    SecretSlotTest,
    SecretSlotVersion,
)
from modelforge_api.providers.huggingface import OfficialHuggingFaceProvider, ProviderSnapshot
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.settings import Settings


class SecretSlotError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code, self.code, self.message = status_code, code, message


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _root_key(settings: Settings) -> bytes:
    try:
        key = base64.b64decode(settings.secret_slot_root_key.get_secret_value(), validate=True) if settings.secret_slot_root_key else b""
        if len(key) != 32:
            raise ValueError
        return key
    except (ValueError, binascii.Error):
        raise SecretSlotError(503, "SECRET_SLOT_KEY_UNAVAILABLE", "A valid external 32-byte slot root key is required") from None


def _key_available(settings: Settings) -> bool:
    try:
        _root_key(settings)
        return True
    except SecretSlotError:
        return False


def _aad(version: int, key_id: str) -> bytes:
    return f"modelforge:secret-slot:v1:{SLOT}:{version}:{key_id}".encode()


def _decrypt(row: SecretSlotVersion, settings: Settings) -> str:
    key = _root_key(settings)
    if row.key_id != settings.secret_slot_root_key_id:
        raise SecretSlotError(503, "SECRET_SLOT_KEY_UNAVAILABLE", "The external key for this version is unavailable")
    try:
        return AESGCM(key).decrypt(base64.b64decode(row.secret_nonce, validate=True),
            base64.b64decode(row.secret_ciphertext, validate=True), _aad(row.version, row.key_id)).decode()
    except (InvalidTag, ValueError, UnicodeError, binascii.Error):
        raise SecretSlotError(503, "SECRET_SLOT_DECRYPTION_FAILED", "The managed credential cannot be decrypted") from None


def test_huggingface_token(token: str) -> tuple[bool, str]:
    """Only provider authentication; never follow a response URL or retain response details."""
    deadline = time.monotonic() + 10.0
    try:
        with httpx.Client(timeout=httpx.Timeout(10.0), follow_redirects=False, trust_env=False) as client:  # noqa: SIM117
            with client.stream("GET", "https://huggingface.co/api/whoami-v2",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json",
                         "Accept-Encoding": "identity"}) as response:
                if response.status_code in (401, 403):
                    return False, "HF_AUTHENTICATION_REJECTED"
                if response.status_code != 200:
                    return False, "HF_PROVIDER_UNAVAILABLE"
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    return False, "HF_RESPONSE_INVALID"
                body = bytearray()
                for chunk in response.iter_raw():
                    if time.monotonic() > deadline:
                        return False, "HF_PROVIDER_TIMEOUT"
                    if len(body) + len(chunk) > 65536:
                        return False, "HF_RESPONSE_INVALID"
                    body.extend(chunk)
                if time.monotonic() > deadline:
                    return False, "HF_PROVIDER_TIMEOUT"
                payload = json.loads(body)
                if not isinstance(payload, dict) or not isinstance(payload.get("name"), str) or not payload["name"]:
                    return False, "HF_RESPONSE_INVALID"
                return True, "HF_AUTHENTICATED"
    except RecursionError:
        return False, "HF_RESPONSE_INVALID"
    except (httpx.HTTPError, ValueError):
        return False, "HF_PROVIDER_UNAVAILABLE"


def resolve_huggingface_token(session: Session, settings: Settings) -> str | None:
    state = session.get(SecretSlotState, 1)
    if state is None:
        raise SecretSlotError(503, "SECRET_SLOT_STATE_MISSING", "Secret slot state is unavailable")
    if not state.initialized:
        return settings.hf_token.get_secret_value() if settings.hf_token else None
    activation = session.get(SecretSlotActivation, 1)
    row = session.get(SecretSlotVersion, activation.version) if activation else None
    if row is None or row.revoked_at is not None:
        raise SecretSlotError(409, "SECRET_SLOT_INACTIVE", "Managed HF authentication requires a tested, explicitly activated version")
    return _decrypt(row, settings)


class SecretAwareHuggingFaceProvider:
    """Resolve once when upstream access starts, without blocking local job bookkeeping."""

    def __init__(self, session: Session, settings: Settings) -> None:
        self.session, self.settings = session, settings
        self._resolved: OfficialHuggingFaceProvider | None = None

    def resolve(self) -> OfficialHuggingFaceProvider:
        if self._resolved is None:
            self._resolved = OfficialHuggingFaceProvider(
                token=resolve_huggingface_token(self.session, self.settings),
                timeout=self.settings.hf_timeout_seconds,
            )
        return self._resolved

    def credential_configured(self) -> bool:
        return bool(self.resolve().token)

    def search(self, query: str, *, limit: int, sort: str,
               pipeline_tag: str | None) -> list[dict[str, Any]]:
        return self.resolve().search(query, limit=limit, sort=sort, pipeline_tag=pipeline_tag)

    def snapshot(self, repository_id: str, revision: str) -> ProviderSnapshot:
        return self.resolve().snapshot(repository_id, revision)


class SecretSlotService:
    def __init__(self, session: Session, settings: Settings, principal: Principal, correlation_id: str) -> None:
        self.session, self.settings, self.principal = session, settings, principal
        self.audit = AuditWriter(session, context=AuditContext("operator", principal.subject, correlation_id))

    def _state(self) -> SecretSlotState:
        state = self.session.get(SecretSlotState, 1)
        if state is None:
            raise SecretSlotError(503, "SECRET_SLOT_STATE_MISSING", "Secret slot state is unavailable")
        return state

    @contextmanager
    def _mutation(self, request: SecretSlotRequest) -> Iterator[SecretSlotState]:
        if self.principal.role != PrincipalRole.ADMIN:
            raise SecretSlotError(403, "SECRET_SLOT_ADMIN_REQUIRED", "Administrator role required")
        try:
            # Match identity administration lock order; revocation cannot race authorization.
            if self.principal.authentication_method == "managed_operator_key":
                self.session.execute(update(ManagedOperatorState).where(ManagedOperatorState.singleton_id == 1).values(revision=ManagedOperatorState.revision))
            claimed = self.session.execute(update(SecretSlotState).where(SecretSlotState.singleton_id == 1).values(revision=SecretSlotState.revision))
            if rows_affected(claimed) != 1:
                raise SecretSlotError(503, "SECRET_SLOT_STATE_MISSING", "Secret slot state is unavailable")
            self.session.expire_all()
            if self.principal.authentication_method == "managed_operator_key":
                try:
                    identifier = uuid.UUID(self.principal.credential_id or "")
                except ValueError:
                    raise SecretSlotError(403, "SECRET_SLOT_ADMIN_REQUIRED", "Administrator authorization changed") from None
                credential = self.session.get(ManagedOperatorCredential, identifier)
                identity = self.session.get(ManagedOperatorIdentity, credential.identity_slug) if credential else None
                active = self.session.get(ManagedOperatorCredentialActivation, identifier)
                if (credential is None or identity is None or active is None or not identity.enabled or identity.role != "admin"
                    or credential.revoked_at is not None or _aware(credential.expires_at) <= datetime.now(UTC)
                    or self.principal.subject != f"managed:{identity.slug}"):
                    raise SecretSlotError(403, "SECRET_SLOT_ADMIN_REQUIRED", "Administrator authorization changed")
            state = self._state()
            if state.revision != request.expected_revision:
                raise SecretSlotError(409, "SECRET_SLOT_VERSION_CONFLICT", "Secret slot changed; refresh before retrying")
            yield state
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

    def metadata(self) -> SecretSlotMetadata:
        state = self._state()
        rows = list(self.session.scalars(select(SecretSlotVersion).order_by(SecretSlotVersion.version.desc()).limit(10)))
        tests = {item.version: item for item in self.session.scalars(select(SecretSlotTest).where(SecretSlotTest.version.in_([row.version for row in rows])))}
        active = self.session.get(SecretSlotActivation, 1)
        candidate = rows[0] if rows else None
        status: Literal["deployment", "pending", "active", "revoked", "quarantined"] = "deployment"
        if state.initialized:
            status = "active" if active else "revoked" if candidate and candidate.revoked_at else "pending" if candidate and candidate.version in tests else "quarantined"
            if candidate and not active and candidate.revoked_at is None and state.revision == 1:
                status = "pending"
        return SecretSlotMetadata(revision=state.revision, source="managed" if state.initialized else "deployment",
            state=status, configured=bool(candidate and candidate.revoked_at is None) if state.initialized else bool(self.settings.hf_token),
            root_key_available=_key_available(self.settings), candidate_version=candidate.version if candidate else None,
            active_version=active.version if active else None,
            versions=[SecretVersionMetadata(version=row.version, key_id=row.key_id, created_at=_aware(row.created_at),
                revoked_at=_aware(row.revoked_at) if row.revoked_at else None,
                test_status="passed" if row.version in tests and tests[row.version].passed else "failed" if row.version in tests and tests[row.version].code != "SECRET_SLOT_UNTESTED" else "untested",
                tested_at=_aware(tests[row.version].tested_at) if row.version in tests and tests[row.version].code != "SECRET_SLOT_UNTESTED" else None,
                test_code=tests[row.version].code if row.version in tests and tests[row.version].code != "SECRET_SLOT_UNTESTED" else None) for row in rows])

    def catalog(self) -> SecretSlotCatalog:
        consumers = {"database_url": "API database bootstrap", "migration_database_url": "one-shot schema migration",
            "operator_api_key": "deployment recovery administrator", "operator_identities": "deployment operator identities",
            "backup_encryption_key": "backup encryption and historical restore", "secret_slot_root_key": "HF slot decryption",
            "hf_token": "deployment HF metadata and separately provisioned node downloads", "redis_url": "Redis deployment connection",
            "alert_webhook_url": "deployment-managed operational alert notifications"}
        return SecretSlotCatalog(slot=self.metadata(), deployment_secrets=[DeploymentSecretMetadata(
            key=key, configured=bool(getattr(self.settings, key)), consumer=consumer) for key, consumer in consumers.items()])

    def _finish(self, state: SecretSlotState, action: str, request: SecretSlotRequest, version: int | None) -> SecretSlotMetadata:
        state.revision += 1
        self.audit.write(f"secret_slot.{action}", "platform_secret_slot", SLOT,
            {"version": version, "revision": state.revision, "reason": request.reason,
             "consumer": "huggingface_control_plane_metadata"})
        self.session.flush()
        return self.metadata()

    def set(self, request: SecretSlotSet) -> SecretSlotMetadata:
        key = _root_key(self.settings)
        with self._mutation(request) as state:
            version = (self.session.scalar(select(func.max(SecretSlotVersion.version))) or 0) + 1
            nonce = os.urandom(12)
            encrypted = AESGCM(key).encrypt(nonce, request.value.get_secret_value().encode(), _aad(version, self.settings.secret_slot_root_key_id))
            self.session.add(SecretSlotVersion(version=version, key_id=self.settings.secret_slot_root_key_id,
                secret_nonce=base64.b64encode(nonce).decode(), secret_ciphertext=base64.b64encode(encrypted).decode(), created_at=datetime.now(UTC)))
            self.session.flush()
            self.session.add(SecretSlotTest(version=version, passed=False, code="SECRET_SLOT_UNTESTED", tested_at=datetime.now(UTC)))
            state.initialized = True
            result = self._finish(state, "set", request, version)
        return result

    def _candidate(self, version: int) -> SecretSlotVersion:
        row = self.session.get(SecretSlotVersion, version)
        latest = self.session.scalar(select(func.max(SecretSlotVersion.version)))
        if row is None or row.revoked_at is not None or version != latest:
            raise SecretSlotError(409, "SECRET_SLOT_VERSION_CONFLICT", "Select the latest unrevoked candidate")
        return row

    def test(self, request: SecretSlotVersionRequest) -> SecretSlotMetadata:
        # Check current managed-admin admission before sending a secret, then release all
        # locks. Recheck both authorization and CAS before recording the external result.
        with self._mutation(request):
            token = _decrypt(self._candidate(request.version), self.settings)
        passed, code = test_huggingface_token(token)
        with self._mutation(request) as state:
            self._candidate(request.version)
            existing = self.session.get(SecretSlotTest, request.version)
            if existing:
                existing.passed, existing.code, existing.tested_at = passed, code, datetime.now(UTC)
            else:
                self.session.add(SecretSlotTest(version=request.version, passed=passed, code=code, tested_at=datetime.now(UTC)))
            result = self._finish(state, "tested", request, request.version)
        return result

    def activate(self, request: SecretSlotVersionRequest) -> SecretSlotMetadata:
        with self._mutation(request) as state:
            row = self._candidate(request.version)
            test = self.session.get(SecretSlotTest, request.version)
            if test is None or not test.passed or _aware(test.tested_at) < datetime.now(UTC) - timedelta(minutes=5):
                raise SecretSlotError(409, "SECRET_SLOT_TEST_REQUIRED", "A successful test within five minutes is required")
            _decrypt(row, self.settings)  # Local consumer acceptance, not node acknowledgement.
            active = self.session.get(SecretSlotActivation, 1)
            if active:
                active.version, active.activated_at = request.version, datetime.now(UTC)
            else:
                self.session.add(SecretSlotActivation(singleton_id=1, version=request.version, activated_at=datetime.now(UTC)))
            result = self._finish(state, "activated", request, request.version)
        return result

    def revoke(self, request: SecretSlotRevoke) -> SecretSlotMetadata:
        with self._mutation(request) as state:
            if not state.initialized:
                raise SecretSlotError(409, "SECRET_SLOT_INACTIVE", "Deployment credentials require deployment revocation")
            self.session.execute(update(SecretSlotVersion).where(SecretSlotVersion.revoked_at.is_(None)).values(revoked_at=datetime.now(UTC)))
            self.session.execute(delete(SecretSlotActivation))
            self.session.execute(delete(SecretSlotTest))
            result = self._finish(state, "revoked", request, None)
        return result
