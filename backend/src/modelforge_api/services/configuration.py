from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from pydantic import SecretStr

from modelforge_api.domain.configuration import (
    ConfigurationApplicationMode,
    ConfigurationCatalogResponse,
    ConfigurationSettingResponse,
    ConfigurationSource,
)
from modelforge_api.domain.configuration_policy import CONFIGURATION_CONSUMER, SERVING_OVERRIDE_KEYS
from modelforge_api.domain.configuration_reference import SETTING_DOCS, Sensitivity
from modelforge_api.settings import Settings


def _environment_variable_name(setting_key: str) -> str:
    return f"MODELFORGE_{setting_key.upper()}"


def _is_configured(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, SecretStr):
        return bool(value.get_secret_value())
    if isinstance(value, str):
        return bool(value)
    return True


def _redact_url_userinfo(value: str) -> str:
    """Remove URL userinfo even when a legacy setting is not classified as SECRET."""

    try:
        parsed = urlsplit(value)
    except ValueError:
        return value
    if not parsed.scheme or "@" not in parsed.netloc:
        return value
    # Keep useful topology without leaking a username or password. rsplit handles userinfo that
    # legitimately contains percent-encoded separators while preserving the complete host/port.
    safe_netloc = parsed.netloc.rsplit("@", 1)[-1]
    return urlunsplit((parsed.scheme, safe_netloc, parsed.path, parsed.query, parsed.fragment))


def _safe_effective_value(
    value: object, sensitivity: Sensitivity
) -> str | int | float | bool | None:
    if sensitivity is Sensitivity.SECRET:
        return None
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _redact_url_userinfo(value)
    if isinstance(value, int | float):
        return value
    if isinstance(value, Path):
        return str(value)
    # Future settings may gain structured values. A read-only catalog must not guess a wire format
    # or accidentally serialise an object with surprising/revealing repr semantics.
    return None


def build_configuration_catalog(
    settings: Settings,
    *,
    revision: int = 0,
    overrides: dict[str, int | float] | None = None,
) -> ConfigurationCatalogResponse:
    """Return the runtime configuration reference without exposing credential material."""

    setting_fields = set(type(settings).model_fields)
    documented_fields = set(SETTING_DOCS)
    if setting_fields != documented_fields:
        missing_docs = sorted(setting_fields - documented_fields)
        unknown_docs = sorted(documented_fields - setting_fields)
        raise RuntimeError(
            "configuration reference is out of sync with Settings: "
            f"missing_docs={missing_docs}, unknown_docs={unknown_docs}"
        )

    active = overrides or {}
    schema = Settings.model_json_schema()["properties"]
    entries: list[ConfigurationSettingResponse] = []
    for key in type(settings).model_fields:
        documentation = SETTING_DOCS[key]
        environment_variable = _environment_variable_name(key)
        value = getattr(settings, key)
        field = type(settings).model_fields[key]
        rules = {
            name: rule
            for name, rule in schema[key].items()
            if name in {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "maxLength"}
        }
        editable = key in SERVING_OVERRIDE_KEYS
        if key == "scheduler_safety_reserve_percentage":
            rules.pop("maximum", None)
            rules["exclusiveMaximum"] = 0.5
        if key == "gateway_queue_timeout_seconds":
            rules["less_than_setting"] = "gateway_request_timeout_seconds"
        entries.append(
            ConfigurationSettingResponse(
                key=key,
                display_name=key.replace("_", " ").capitalize(),
                category=key.split("_", 1)[0],
                data_type=schema[key].get("type", "optional"),
                default_value=_safe_effective_value(field.default, documentation.sensitivity),
                validation_rules=rules,
                editable=editable,
                consumer=CONFIGURATION_CONSUMER if editable else None,
                rollback=(
                    "Preview a previous revision or remove the override, then apply."
                    if editable
                    else "Restore deployment configuration and restart the component."
                ),
                environment_variable=environment_variable,
                description=documentation.description,
                sensitivity=documentation.sensitivity,
                required_in_production=documentation.required_in_production,
                application_mode=(
                    ConfigurationApplicationMode.DYNAMIC
                    if editable
                    else ConfigurationApplicationMode.RESTART_REQUIRED
                ),
                configured=_is_configured(value),
                source=(
                    ConfigurationSource.OPERATOR_OVERRIDE
                    if key in active
                    else ConfigurationSource(settings.setting_source(key))
                ),
                value=_safe_effective_value(value, documentation.sensitivity),
            )
        )

    return ConfigurationCatalogResponse(
        environment=settings.env,
        settings=entries,
        read_only=False,
        revision=revision,
        overrides=active,
    )
