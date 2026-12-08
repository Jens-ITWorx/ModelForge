"""Online personal-key lifecycle, isolated from deployment and machine identities."""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import cast

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from modelforge_api.api.authorization import Principal, PrincipalRole
from modelforge_api.db import rows_affected
from modelforge_api.domain.managed_identity import (
    DeploymentIdentityMetadata,
    ManagedCredentialMetadata,
    ManagedIdentityChange,
    ManagedIdentityCreate,
    ManagedIdentityIssued,
    ManagedIdentityList,
    ManagedIdentityMetadata,
    ManagedIdentityResult,
    ManagedIdentityRevoke,
    ManagedIdentityRotate,
    Role,
)
from modelforge_api.domain.operator_identity import parse_operator_identities
from modelforge_api.persistence.models import (
    ManagedOperatorCredential,
    ManagedOperatorCredentialActivation,
    ManagedOperatorIdentity,
    ManagedOperatorState,
)
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.settings import Settings


class ManagedIdentityError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code, self.code, self.message = status_code, code, message


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _usable(credential: ManagedOperatorCredential, identity: ManagedOperatorIdentity,
            activated: bool) -> bool:
    return (identity.enabled and activated and credential.revoked_at is None
            and _aware(credential.expires_at) > datetime.now(UTC))


def authenticate_managed_operator(session: Session, token: str) -> Principal:
    if not re.fullmatch(r"mfopm_[A-Za-z0-9_-]{43}", token):
        raise ManagedIdentityError(401, "MANAGED_CREDENTIAL_INVALID", "invalid operator credential")
    credential = session.scalar(select(ManagedOperatorCredential).where(
        ManagedOperatorCredential.token_sha256 == hashlib.sha256(token.encode()).hexdigest(),
    ))
    identity = session.get(ManagedOperatorIdentity, credential.identity_slug) if credential else None
    activation = session.get(ManagedOperatorCredentialActivation, credential.id) if credential else None
    if credential is None or identity is None or not _usable(credential, identity, activation is not None):
        raise ManagedIdentityError(401, "MANAGED_CREDENTIAL_INVALID", "invalid operator credential")
    credential.last_used_at = datetime.now(UTC)
    return Principal(
        subject=f"managed:{identity.slug}", role=PrincipalRole(identity.role),
        authentication_method="managed_operator_key", credential_id=str(credential.id),
        expires_at=_aware(credential.expires_at),
    )


class ManagedIdentityService:
    def __init__(self, session: Session, principal: Principal, correlation_id: str) -> None:
        self.session, self.principal = session, principal
        self.audit = AuditWriter(session, context=AuditContext(
            "operator", principal.subject, correlation_id,
        ))

    def _admin(self) -> None:
        if self.principal.role != PrincipalRole.ADMIN:
            raise ManagedIdentityError(403, "MANAGED_ADMIN_REQUIRED", "administrator role required")

    @contextmanager
    def _mutation(self) -> Iterator[ManagedOperatorState]:
        self._admin()
        try:
            # Updating the singleton serializes every administration transaction, including two
            # administrators removing one another. It also locks SQLite's test write transaction.
            claimed = self.session.execute(update(ManagedOperatorState).where(
                ManagedOperatorState.singleton_id == 1,
            ).values(revision=ManagedOperatorState.revision))
            if rows_affected(claimed) != 1:
                raise ManagedIdentityError(503, "MANAGED_IDENTITY_STATE_MISSING", "identity state unavailable")
            self.session.expire_all()
            state = self.session.get(ManagedOperatorState, 1)
            if state is None:
                raise ManagedIdentityError(503, "MANAGED_IDENTITY_STATE_MISSING", "identity state unavailable")
            if self.principal.authentication_method == "managed_operator_key":
                try:
                    credential_id = uuid.UUID(self.principal.credential_id or "")
                except ValueError as exc:
                    raise ManagedIdentityError(401, "MANAGED_CREDENTIAL_INVALID", "invalid operator credential") from exc
                credential = self.session.get(ManagedOperatorCredential, credential_id)
                identity = self.session.get(ManagedOperatorIdentity, credential.identity_slug) if credential else None
                active = self.session.get(ManagedOperatorCredentialActivation, credential_id)
                if (credential is None or identity is None or identity.role != "admin"
                    or self.principal.subject != f"managed:{identity.slug}"
                    or not _usable(credential, identity, active is not None)):
                    raise ManagedIdentityError(403, "MANAGED_ADMIN_NO_LONGER_AUTHORIZED", "administrator authorization changed")
            yield state
            self.session.flush()
            usable_admin = self.session.scalar(select(ManagedOperatorIdentity.slug).join(
                ManagedOperatorCredential,
                ManagedOperatorCredential.identity_slug == ManagedOperatorIdentity.slug,
            ).join(ManagedOperatorCredentialActivation,
                   ManagedOperatorCredentialActivation.credential_id == ManagedOperatorCredential.id).where(
                ManagedOperatorIdentity.role == "admin", ManagedOperatorIdentity.enabled.is_(True),
                ManagedOperatorCredential.revoked_at.is_(None),
                ManagedOperatorCredential.expires_at > datetime.now(UTC),
            ).limit(1))
            if usable_admin is None:
                raise ManagedIdentityError(409, "LAST_MANAGED_ADMIN", "retain a usable managed administrator; recovery requires an external administrator to issue a new admin key")
            state.revision += 1
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

    def _identity(self, slug: str, version: int) -> ManagedOperatorIdentity:
        identity = self.session.get(ManagedOperatorIdentity, slug)
        if identity is None:
            raise ManagedIdentityError(404, "MANAGED_IDENTITY_NOT_FOUND", "managed identity not found")
        if identity.version != version:
            raise ManagedIdentityError(409, "MANAGED_IDENTITY_VERSION_CONFLICT", "identity changed; reload before retrying")
        return identity

    def _metadata(self, identity: ManagedOperatorIdentity) -> ManagedIdentityMetadata:
        credentials = list(self.session.scalars(select(ManagedOperatorCredential).where(
            ManagedOperatorCredential.identity_slug == identity.slug,
        ).order_by(ManagedOperatorCredential.created_at.desc(), ManagedOperatorCredential.id.desc()).limit(10)))
        active = set(self.session.scalars(select(ManagedOperatorCredentialActivation.credential_id).where(
            ManagedOperatorCredentialActivation.credential_id.in_([item.id for item in credentials]),
        )))
        return ManagedIdentityMetadata(
            subject=f"managed:{identity.slug}", slug=identity.slug, role=cast(Role, identity.role),
            enabled=identity.enabled, version=identity.version, created_at=_aware(identity.created_at),
            credentials=[ManagedCredentialMetadata(
                id=str(item.id), expires_at=_aware(item.expires_at),
                revoked_at=_aware(item.revoked_at) if item.revoked_at else None,
                superseded_at=_aware(item.superseded_at) if item.superseded_at else None,
                last_used_at=_aware(item.last_used_at) if item.last_used_at else None,
                activated=item.id in active, usable=_usable(item, identity, item.id in active),
            ) for item in credentials],
        )

    def list(self, settings: Settings | None = None) -> ManagedIdentityList:
        self._admin()
        state = self.session.get(ManagedOperatorState, 1)
        if state is None:
            raise ManagedIdentityError(503, "MANAGED_IDENTITY_STATE_MISSING", "identity state unavailable")
        identities = list(self.session.scalars(select(ManagedOperatorIdentity).order_by(ManagedOperatorIdentity.slug).limit(100)))
        document = settings.operator_identities if settings else None
        deployed = parse_operator_identities(document.get_secret_value()) if document else ()
        return ManagedIdentityList(revision=state.revision, initialized=state.revision > 0,
            identities=[self._metadata(item) for item in identities],
            deployment_identities=[DeploymentIdentityMetadata(
                subject=item.subject, role=item.role, credential_id=item.credential_id,
                expires_at=item.expires_at,
            ) for item in deployed])

    def _issue(self, identity: ManagedOperatorIdentity, days: int) -> str:
        token = "mfopm_" + secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        credential = ManagedOperatorCredential(
            id=uuid.uuid4(), identity_slug=identity.slug,
            token_sha256=hashlib.sha256(token.encode()).hexdigest(),
            expires_at=now + timedelta(days=days), created_at=now,
        )
        self.session.add(credential)
        self.session.flush()
        self.session.add(ManagedOperatorCredentialActivation(credential_id=credential.id, activated_at=now))
        return token

    def _audit(self, action: str, identity: ManagedOperatorIdentity, reason: str) -> None:
        self.audit.write(action, "managed_operator_identity", f"managed:{identity.slug}", {
            "role": identity.role, "enabled": identity.enabled, "version": identity.version,
            "initiating_credential_id": self.principal.credential_id, "reason": reason,
        })

    def create(self, request: ManagedIdentityCreate) -> ManagedIdentityIssued:
        with self._mutation() as state:
            if state.revision != request.expected_revision:
                raise ManagedIdentityError(409, "MANAGED_IDENTITY_VERSION_CONFLICT", "registry changed; reload before retrying")
            if self.session.get(ManagedOperatorIdentity, request.slug):
                raise ManagedIdentityError(409, "MANAGED_IDENTITY_EXISTS", "managed subject already exists")
            count = self.session.scalar(select(func.count()).select_from(ManagedOperatorIdentity)) or 0
            if count >= 100:
                raise ManagedIdentityError(409, "MANAGED_IDENTITY_LIMIT", "maximum 100 managed identities")
            if count == 0 and request.role != "admin":
                raise ManagedIdentityError(409, "FIRST_MANAGED_ADMIN_REQUIRED", "first managed identity must be an administrator")
            identity = ManagedOperatorIdentity(slug=request.slug, role=request.role,
                enabled=True, version=1, created_at=datetime.now(UTC))
            self.session.add(identity)
            self.session.flush()
            token = self._issue(identity, request.expires_in_days)
            self._audit("managed_identity.created", identity, request.reason)
            result = ManagedIdentityIssued(revision=state.revision + 1, identity=self._metadata(identity), one_time_key=token)
        return result

    def rotate(self, slug: str, request: ManagedIdentityRotate) -> ManagedIdentityIssued:
        with self._mutation() as state:
            identity = self._identity(slug, request.expected_version)
            now = datetime.now(UTC)
            credentials = list(self.session.scalars(select(ManagedOperatorCredential).where(
                ManagedOperatorCredential.identity_slug == slug, ManagedOperatorCredential.revoked_at.is_(None),
            )))
            for credential in credentials:
                if credential.superseded_at is not None or request.overlap_seconds == 0:
                    credential.revoked_at = now
                else:
                    credential.superseded_at = now
                    credential.expires_at = min(_aware(credential.expires_at), now + timedelta(seconds=request.overlap_seconds))
            self.session.flush()
            token = self._issue(identity, request.expires_in_days)
            identity.version += 1
            self._audit("managed_identity.rotated", identity, request.reason)
            result = ManagedIdentityIssued(revision=state.revision + 1, identity=self._metadata(identity), one_time_key=token)
        return result

    def change(self, slug: str, request: ManagedIdentityChange) -> ManagedIdentityResult:
        with self._mutation() as state:
            identity = self._identity(slug, request.expected_version)
            identity.role, identity.enabled = request.role, request.enabled
            identity.version += 1
            self._audit("managed_identity.changed", identity, request.reason)
            result = ManagedIdentityResult(revision=state.revision + 1, identity=self._metadata(identity))
        return result

    def revoke(self, slug: str, request: ManagedIdentityRevoke) -> ManagedIdentityResult:
        with self._mutation() as state:
            identity = self._identity(slug, request.expected_version)
            if request.confirm_subject != f"managed:{slug}":
                raise ManagedIdentityError(422, "MANAGED_IDENTITY_CONFIRMATION_REQUIRED", "type the exact managed subject to revoke all keys")
            self.session.execute(update(ManagedOperatorCredential).where(
                ManagedOperatorCredential.identity_slug == slug, ManagedOperatorCredential.revoked_at.is_(None),
            ).values(revoked_at=datetime.now(UTC)))
            identity.version += 1
            self._audit("managed_identity.revoked", identity, request.reason)
            result = ManagedIdentityResult(revision=state.revision + 1, identity=self._metadata(identity))
        return result
