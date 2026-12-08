"""Atomic, preview-bound safe overrides; all persisted payloads are numeric and allowlisted."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.db import rows_affected
from modelforge_api.domain.configuration import (
    ConfigurationApplied,
    ConfigurationApply,
    ConfigurationChange,
    ConfigurationDifference,
    ConfigurationExport,
    ConfigurationImport,
    ConfigurationPreview,
    ConfigurationRevisionResponse,
    ConfigurationSource,
)
from modelforge_api.domain.configuration_policy import (
    CONFIGURATION_CONSUMER,
    CONFIGURATION_FORMAT,
    SERVING_OVERRIDE_KEYS,
)
from modelforge_api.domain.configuration_reference import SETTING_DOCS, Sensitivity
from modelforge_api.domain.release import PRODUCT_VERSION
from modelforge_api.persistence.models import ConfigurationRevision, ConfigurationState
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.settings import Settings


class ConfigurationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _validate_overrides(settings: Settings, overrides: dict[str, int | float]) -> Settings:
    for key, value in overrides.items():
        if key not in SERVING_OVERRIDE_KEYS:
            raise ConfigurationError(
                "CONFIGURATION_KEY_NOT_EDITABLE",
                "Only the documented serving settings can be changed here.",
                422,
            )
        if type(value) not in (int, float) or (
            isinstance(value, float) and not math.isfinite(value)
        ):
            raise ConfigurationError("CONFIGURATION_INVALID", "A finite number is required.", 422)
        if Settings.model_fields[key].annotation is int and type(value) is not int:
            raise ConfigurationError("CONFIGURATION_INVALID", f"{key} requires an integer.", 422)
    try:
        candidate = Settings.model_validate(settings.model_dump() | overrides)
        candidate._inherit_setting_sources(settings)
    except ValidationError as exc:
        # Validation input may contain credentials from the deployment settings. Never echo it.
        raise ConfigurationError(
            "CONFIGURATION_INVALID",
            "A value is outside the documented validation bounds.",
            422,
        ) from exc
    if candidate.gateway_queue_timeout_seconds >= candidate.gateway_request_timeout_seconds:
        raise ConfigurationError(
            "CONFIGURATION_INVALID",
            "Queue timeout must be lower than request timeout.",
            422,
        )
    if candidate.scheduler_safety_reserve_percentage >= 0.5:
        raise ConfigurationError(
            "CONFIGURATION_INVALID",
            "The GPU safety reserve must be below 50%.",
            422,
        )
    return candidate


def configuration_state(session: Session) -> tuple[int, dict[str, int | float]]:
    row = session.execute(
        select(
            ConfigurationState.revision,
            ConfigurationState.overrides,
        ).where(ConfigurationState.id == 1)
    ).first()
    if row is None:
        # Empty create_all test databases use the same first-write CAS as a fresh registry.
        return 0, {}
    return row.revision, dict(row.overrides)


def resolve_serving_settings(session: Session, settings: Settings) -> Settings:
    return resolved_configuration(session, settings)[2]


def resolved_configuration(
    session: Session,
    settings: Settings,
) -> tuple[int, dict[str, int | float], Settings]:
    revision, overrides = configuration_state(session)
    return revision, overrides, _validate_overrides(settings, overrides) if overrides else settings


class ConfigurationService:
    def __init__(self, session: Session, settings: Settings, context: AuditContext) -> None:
        self.session = session
        self.settings = settings
        self.context = context

    def preview(self, request: ConfigurationChange) -> ConfigurationPreview:
        revision, current = configuration_state(self.session)
        if request.expected_revision != revision:
            raise ConfigurationError(
                "CONFIGURATION_CONFLICT", "Configuration changed; refresh and preview again."
            )
        desired = dict(current)
        for key, value in request.changes.items():
            if key not in SERVING_OVERRIDE_KEYS:
                raise ConfigurationError(
                    "CONFIGURATION_KEY_NOT_EDITABLE",
                    "The requested setting is deployment-managed.",
                    422,
                )
            if value is None:
                desired.pop(key, None)
            else:
                desired[key] = value
        before = _validate_overrides(self.settings, current)
        after = _validate_overrides(self.settings, desired)
        differences = [
            ConfigurationDifference(
                key=key,
                before=getattr(before, key),
                after=getattr(after, key),
                source_before=(
                    ConfigurationSource.OPERATOR_OVERRIDE
                    if key in current
                    else ConfigurationSource(self.settings.setting_source(key))
                ),
                source_after=(
                    ConfigurationSource.OPERATOR_OVERRIDE
                    if key in desired
                    else ConfigurationSource(self.settings.setting_source(key))
                ),
            )
            for key in sorted(request.changes)
            if getattr(before, key) != getattr(after, key) or (key in current) != (key in desired)
        ]
        if not differences:
            raise ConfigurationError(
                "CONFIGURATION_NO_CHANGE", "The proposal does not change configuration.", 422
            )
        # Include every editable base value: deployment changes invalidate earlier previews, even
        # if the operator revision has not advanced. No credential enters this digest.
        baseline = {key: getattr(self.settings, key) for key in sorted(SERVING_OVERRIDE_KEYS)}
        payload = {
            "format": CONFIGURATION_FORMAT,
            "revision": revision,
            "base": baseline,
            "current": current,
            "desired": desired,
        }
        digest = hashlib.sha256(
            json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode()
        ).hexdigest()
        return ConfigurationPreview(
            expected_revision=revision,
            preview_digest=digest,
            differences=differences,
            affected_components=[CONFIGURATION_CONSUMER],
            overrides=desired,
            impact="New serving requests use this snapshot. In-flight requests retain their settings. "
            "Admission and queue changes may reject new work; no model is promoted or worker restarted.",
            rollback="Preview a retained revision or remove an override, then explicitly apply it as a new revision.",
        )

    def apply(self, request: ConfigurationApply) -> ConfigurationApplied:
        preview = self.preview(request)
        if not hmac.compare_digest(request.preview_digest, preview.preview_digest):
            raise ConfigurationError(
                "CONFIGURATION_PREVIEW_STALE", "The proposal changed; preview it again."
            )
        next_revision = request.expected_revision + 1
        try:
            result = self.session.execute(
                update(ConfigurationState)
                .where(
                    ConfigurationState.id == 1,
                    ConfigurationState.revision == request.expected_revision,
                )
                .values(revision=next_revision, overrides=preview.overrides)
            )
            if rows_affected(result) != 1:
                if request.expected_revision != 0:
                    raise ConfigurationError(
                        "CONFIGURATION_CONFLICT", "A concurrent configuration change won."
                    )
                self.session.add(ConfigurationState(id=1, revision=1, overrides=preview.overrides))
                self.session.flush()  # Unique singleton also protects the empty-registry race.
            self.session.add(
                ConfigurationRevision(
                    revision=next_revision,
                    previous_revision=request.expected_revision,
                    created_at=datetime.now(UTC),
                    actor=self.context.actor_id,
                    correlation_id=self.context.correlation_id or "unknown",
                    overrides=preview.overrides,
                    preview_digest=preview.preview_digest,
                )
            )
            self.session.flush()
            # Exercise the exact reader used by every new ServingService before acknowledging.
            resolve_serving_settings(self.session, self.settings)
            AuditWriter(self.session, context=self.context).write(
                "configuration.applied",
                "configuration_revision",
                str(next_revision),
                {
                    "previous_revision": request.expected_revision,
                    "preview_digest": preview.preview_digest,
                    "differences": [item.model_dump() for item in preview.differences],
                    "acknowledged_by": CONFIGURATION_CONSUMER,
                },
            )
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise ConfigurationError(
                "CONFIGURATION_CONFLICT", "A concurrent configuration change won."
            ) from exc
        except Exception:
            self.session.rollback()
            raise
        return ConfigurationApplied(
            revision=next_revision,
            acknowledged_by=CONFIGURATION_CONSUMER,
            preview_digest=preview.preview_digest,
        )

    def history(self, limit: int = 30) -> list[ConfigurationRevisionResponse]:
        rows = self.session.scalars(
            select(ConfigurationRevision)
            .order_by(
                ConfigurationRevision.revision.desc(),
            )
            .limit(limit)
        )
        return [
            ConfigurationRevisionResponse.model_validate(row, from_attributes=True) for row in rows
        ]

    def rollback_change(self, revision: int, expected_revision: int) -> ConfigurationChange:
        _, current = configuration_state(self.session)
        if revision == 0:
            desired: dict[str, int | float] = {}
        else:
            row = self.session.get(ConfigurationRevision, revision)
            if row is None:
                raise ConfigurationError(
                    "CONFIGURATION_REVISION_NOT_FOUND", "Configuration revision was not found.", 404
                )
            desired = row.overrides
        if desired == current:
            raise ConfigurationError("CONFIGURATION_NO_CHANGE", "That revision is already effective.", 422)
        return ConfigurationChange(
            expected_revision=expected_revision,
            changes={key: desired.get(key) for key in current.keys() | desired.keys()},
        )

    def export(self) -> ConfigurationExport:
        _, overrides = configuration_state(self.session)
        _validate_overrides(self.settings, overrides)
        return ConfigurationExport(
            format=CONFIGURATION_FORMAT,
            source_version=PRODUCT_VERSION,
            overrides=overrides,
            secret_slots=sorted({"huggingface_control_plane"} | {
                key for key, doc in SETTING_DOCS.items() if doc.sensitivity is Sensitivity.SECRET
            }),
        )

    def import_change(self, request: ConfigurationImport) -> ConfigurationChange:
        document = request.document
        if document.format != CONFIGURATION_FORMAT:
            raise ConfigurationError(
                "CONFIGURATION_FORMAT_UNSUPPORTED", "Unsupported configuration format.", 422
            )
        if document.source_version.split(".")[0] != PRODUCT_VERSION.split(".")[0]:
            raise ConfigurationError(
                "CONFIGURATION_VERSION_UNSUPPORTED", "Incompatible product major version.", 422
            )
        expected_slots = {"huggingface_control_plane"} | {
            key for key, doc in SETTING_DOCS.items() if doc.sensitivity is Sensitivity.SECRET
        }
        if (
            len(document.secret_slots) != len(set(document.secret_slots))
            or set(document.secret_slots) != expected_slots
        ):
            raise ConfigurationError(
                "CONFIGURATION_SLOTS_INVALID",
                "Secret slot references do not match this product.",
                422,
            )
        _validate_overrides(self.settings, document.overrides)
        _, current = configuration_state(self.session)
        changes = {
            key: document.overrides.get(key) for key in current.keys() | document.overrides.keys()
        }
        if not changes:
            raise ConfigurationError(
                "CONFIGURATION_NO_CHANGE", "The import contains no overrides to change.", 422
            )
        return ConfigurationChange(expected_revision=request.expected_revision, changes=changes)
