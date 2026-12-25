from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, PrivateAttr, SecretStr, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from modelforge_api.domain.operator_identity import parse_operator_identities

_active_settings_source_capture: ContextVar[dict[str, str] | None] = ContextVar(
    "modelforge_settings_source_capture", default=None
)


class _CapturedSettingsSource(PydanticBaseSettingsSource):
    """Delegate a Pydantic source unchanged while capturing only its field names."""

    def __init__(self, source: PydanticBaseSettingsSource, origin: str) -> None:
        super().__init__(source.settings_cls, _init_state=source._init_state)
        self._source = source
        self._origin = origin

    @property
    def __name__(self) -> str:
        return type(self._source).__name__

    def get_field_value(
        self, field: FieldInfo, field_name: str
    ) -> tuple[Any, str, bool]:
        raise NotImplementedError("captured sources delegate their complete call")

    def __call__(self) -> dict[str, Any]:
        self._source._set_current_state(self.current_state)
        self._source._set_settings_sources_data(self.settings_sources_data)
        values = self._source()

        # Capture names and source labels only. Never retain source values, which may include
        # SecretStr credentials or URLs containing userinfo.
        captured = _active_settings_source_capture.get()
        if captured is not None:
            for field_name in values:
                if field_name in self.settings_cls.model_fields:
                    captured.setdefault(field_name, self._origin)
        return values


def default_config_root() -> Path:
    current = Path.cwd()
    local = current / "config"
    return local if local.is_dir() else current.parent / "config"


class Settings(BaseSettings):
    _setting_sources: dict[str, str] = PrivateAttr(default_factory=dict)

    model_config = SettingsConfigDict(
        env_prefix="MODELFORGE_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    def __init__(self, *args: Any, **values: Any) -> None:
        captured: dict[str, str] = {}
        token = _active_settings_source_capture.set(captured)
        try:
            super().__init__(*args, **values)
            object.__setattr__(self, "_setting_sources", captured)
        finally:
            _active_settings_source_capture.reset(token)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Track source provenance without changing Pydantic's built-in source priority."""

        return (
            _CapturedSettingsSource(init_settings, "initialization"),
            _CapturedSettingsSource(env_settings, "process_environment"),
            _CapturedSettingsSource(dotenv_settings, "dotenv"),
            _CapturedSettingsSource(file_secret_settings, "secrets_file"),
        )

    def setting_source(self, field_name: str) -> str:
        """Return the source that supplied a resolved field, or its Pydantic default."""

        return self._setting_sources.get(field_name, "pydantic_default")

    def _inherit_setting_sources(self, source_settings: Settings) -> None:
        """Retain resolved origins after validated reconstruction from this settings object."""

        object.__setattr__(self, "_setting_sources", dict(source_settings._setting_sources))

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if (
            name in type(self).model_fields
            and _active_settings_source_capture.get() is None
            and getattr(self, "__pydantic_private__", None) is not None
        ):
            sources = dict(self._setting_sources)
            sources[name] = "runtime_update"
            object.__setattr__(self, "_setting_sources", sources)

    def model_copy(
        self, *, update: Mapping[str, Any] | None = None, deep: bool = False
    ) -> Settings:
        copied = super().model_copy(update=update, deep=deep)
        if update:
            sources = dict(self._setting_sources)
            for field_name in update:
                if field_name in type(self).model_fields:
                    sources[field_name] = "runtime_update"
            object.__setattr__(copied, "_setting_sources", sources)
        return copied

    env: Literal["development", "test", "production"] = "development"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    database_url: str = "postgresql+psycopg://modelforge_runtime@localhost:5432/modelforge"
    migration_database_url: SecretStr | None = None
    # SQLAlchemy QueuePool for the API's engine (SQLAlchemy's own defaults). A waiting gateway
    # request holds no connection while it sleeps, so these bound concurrent database work only.
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: str = "http://localhost:3000"
    log_level: str = "INFO"
    hf_home: str = "/data/hf-cache"
    hf_token: SecretStr | None = None
    secret_slot_root_key: SecretStr | None = None
    secret_slot_root_key_id: str = Field(default="hf-control-plane-1", pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    hf_timeout_seconds: float = Field(default=30, gt=0, le=300)
    hf_snapshot_ttl_seconds: int = Field(default=3600, ge=60, le=86400)
    artifact_root: str = "/data/artifacts"
    quarantine_root: str = "/data/quarantine"
    runtime_artifact_root: str = "/models/model-registry"
    allow_remote_code: bool = False
    enable_gpu_telemetry: bool = True
    hardware_refresh_on_startup: bool = False
    hardware_poll_interval_seconds: int = Field(default=30, ge=5)
    node_identity: str | None = None
    node_identity_mode: Literal["auto", "persisted"] = "auto"
    node_identity_file: Path = Path("/data/state/node-id")
    operator_api_key: SecretStr | None = None
    operator_identities: SecretStr | None = None

    @field_validator("operator_identities")
    @classmethod
    def validate_operator_identities(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and value.get_secret_value():
            parse_operator_identities(value.get_secret_value())
        return value

    @field_validator("alert_webhook_url", mode="before")
    @classmethod
    def unset_empty_alert_webhook_url(cls, value: object) -> object:
        if value == "" or (
            isinstance(value, SecretStr) and value.get_secret_value() == ""
        ):
            return None
        return value

    operator_password_hash: SecretStr | None = None
    node_stale_after_seconds: int = Field(default=30, ge=10)
    node_offline_after_seconds: int = Field(default=90, ge=20)
    liveness_poll_interval_seconds: int = Field(default=5, ge=1)
    agent_max_clock_skew_seconds: int = Field(default=300, ge=0, le=86400)
    node_agent_max_payload_bytes: int = Field(
        default=4_194_304,
        ge=65_536,
        le=67_108_864,
    )
    node_liveness_monitor_enabled: bool = False
    agent_protocol_version: int = 1
    service_name: str = Field(default="modelforge-api")
    config_root: Path = Field(default_factory=default_config_root)
    registry_seed_on_startup: bool = False
    gateway_max_batch_size: int = Field(default=8, ge=1, le=128)
    gateway_max_input_characters: int = Field(default=8192, ge=1, le=1000000)
    gateway_max_payload_bytes: int = Field(default=65536, ge=1024, le=10000000)
    control_plane_max_payload_bytes: int = Field(
        default=1_048_576,
        ge=65_536,
        le=16_777_216,
    )
    gateway_request_timeout_seconds: int = Field(default=45, ge=5, le=900)
    # Chat capabilities from the catalog: a cold load from disk (77 s measured for gemma4:12b)
    # plus generation must fit, so chat gets its own, longer deadline.
    gateway_chat_request_timeout_seconds: int = Field(default=420, ge=30, le=900)
    gateway_queue_timeout_seconds: int = Field(default=30, ge=1, le=900)
    serving_job_lease_seconds: int = Field(default=120, ge=30, le=900)
    serving_payload_ttl_seconds: int = Field(default=120, ge=30, le=3600)
    scheduler_safety_reserve_bytes: int = Field(default=1073741824, ge=0)
    scheduler_safety_reserve_percentage: float = Field(default=0.05, ge=0.0, le=0.5)
    scheduler_runtime_margin_bytes: int = Field(default=268435456, ge=0)
    scheduler_deployment_margin_bytes: int = Field(default=134217728, ge=0)
    scheduler_deployment_margin_percentage: float = Field(default=0.10, ge=0.0, le=1.0)
    scheduler_global_queue_limit: int = Field(default=128, ge=1, le=10000)
    scheduler_telemetry_stale_seconds: int = Field(default=90, ge=10, le=3600)
    scheduler_pressure_stable_seconds: int = Field(default=30, ge=1, le=600)
    scheduler_eviction_cooldown_seconds: int = Field(default=60, ge=1, le=3600)
    scheduler_placement_history_limit: int = Field(default=500, ge=10, le=10000)
    # Providers whose runtime claims whatever VRAM is free (ComfyUI). Their measured peaks are
    # telemetry only; the approved configured profile decides external creative admission.
    external_creative_elastic_providers: str = "configured-comfyui"
    serving_reconciliation_enabled: bool = False
    serving_reconciliation_interval_seconds: int = Field(default=5, ge=1, le=300)
    lifecycle_reconciliation_enabled: bool = False
    migration_reconciliation_enabled: bool = False
    observability_monitor_enabled: bool = False
    observability_poll_interval_seconds: int = Field(default=60, ge=30, le=3600)
    alert_notifications_enabled: bool = False
    alert_webhook_url: SecretStr | None = None
    alert_webhook_allowed_hosts: str = ""
    alert_webhook_min_severity: Literal["INFO", "WARNING", "CRITICAL"] = "WARNING"
    alert_notification_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    alert_notification_max_attempts: int = Field(default=8, ge=1, le=20)
    alert_notification_batch_size: int = Field(default=20, ge=1, le=100)
    alert_notification_lease_seconds: int = Field(default=60, ge=15, le=600)
    alert_notification_retry_base_seconds: int = Field(default=15, ge=1, le=3600)
    model_update_monitor_enabled: bool = True
    model_update_check_interval_seconds: int = Field(default=86400, ge=3600, le=604800)
    backup_root: Path = Path("/data/backups")
    backup_restore_root: Path = Path("/data/restore")
    backup_encryption_key: SecretStr | None = None
    backup_encryption_key_id: str = Field(default="modelforge-backup-key-1", max_length=128)
    alembic_directory: Path | None = None
    backup_pg_dump_path: str = "pg_dump"
    backup_pg_restore_path: str = "pg_restore"
    backup_psql_path: str = "psql"
    backup_command_timeout_seconds: int = Field(default=1800, ge=30, le=86_400)
    backup_stale_after_seconds: int = Field(default=93_600, ge=3600, le=2_592_000)
    backup_minimum_free_bytes: int = Field(default=1_073_741_824, ge=0)
    backup_capacity_headroom_ratio: float = Field(default=3.0, ge=1.0, le=100.0)
    recovery_reconciliation_enabled: bool = False
    restore_allow_production_target: bool = False

    @field_validator("alert_webhook_allowed_hosts")
    @classmethod
    def normalize_alert_webhook_allowed_hosts(cls, value: str) -> str:
        hosts = [item.strip().casefold().rstrip(".") for item in value.split(",") if item.strip()]
        if len(hosts) > 20 or len(hosts) != len(set(hosts)):
            raise ValueError("alert webhook allowlist must contain up to 20 unique exact hosts")
        for host in hosts:
            try:
                ipaddress.ip_address(host)
                continue
            except ValueError:
                pass
            if len(host) > 253 or not re.fullmatch(
                r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
                host,
            ):
                raise ValueError("alert webhook allowlist requires exact DNS names or IP addresses")
        return ",".join(hosts)

    @model_validator(mode="after")
    def validate_alert_webhook_settings(self) -> Settings:
        if not self.alert_notifications_enabled:
            return self
        if self.alert_webhook_url is None or not self.alert_webhook_allowed_hosts:
            raise ValueError("enabled alert notifications require a webhook URL and exact host allowlist")
        raw = self.alert_webhook_url.get_secret_value()
        try:
            parsed = urlsplit(raw)
            host = (parsed.hostname or "").casefold().rstrip(".")
            port = parsed.port
        except ValueError:
            raise ValueError("alert webhook URL must be a valid HTTPS URL on an allowed host") from None
        allowed = set(self.alert_webhook_allowed_hosts.split(","))
        if (
            parsed.scheme.casefold() != "https"
            or not host
            or host not in allowed
            or parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or port not in (None, 443)
        ):
            raise ValueError("alert webhook URL must be HTTPS on an exact allowlisted host")
        return self

    # Build identity. These are stamped into the image at build time and are never inferred at
    # runtime: a build identity a running process can talk itself into is worth nothing during an
    # incident. Absent values are reported as null rather than guessed.
    build_commit: str | None = None
    build_timestamp: str | None = None
    build_image_digest: str | None = None

    @field_validator("operator_password_hash", mode="before")
    @classmethod
    def unset_empty_password_hash(cls, value: object) -> object:
        if value == "" or (isinstance(value, SecretStr) and value.get_secret_value() == ""):
            return None
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def external_creative_elastic_provider_set(self) -> frozenset[str]:
        return frozenset(
            item.strip()
            for item in self.external_creative_elastic_providers.split(",")
            if item.strip()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
