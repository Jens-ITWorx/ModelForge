from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from modelforge_api.domain.configuration_reference import Sensitivity


class ConfigurationSource(StrEnum):
    """Source that supplied the effective value in Pydantic's unchanged priority order."""

    PYDANTIC_DEFAULT = "pydantic_default"
    INITIALIZATION = "initialization"
    PROCESS_ENVIRONMENT = "process_environment"
    DOTENV = "dotenv"
    SECRETS_FILE = "secrets_file"
    RUNTIME_UPDATE = "runtime_update"
    OPERATOR_OVERRIDE = "operator_override"


class ConfigurationApplicationMode(StrEnum):
    """How a setting can take effect in the current product contract."""

    DYNAMIC = "dynamic"
    RESTART_REQUIRED = "restart_required"


class ConfigurationScope(StrEnum):
    CONTROL_PLANE = "control_plane"


class ConfigurationSettingResponse(BaseModel):
    key: str
    environment_variable: str
    description: str
    sensitivity: Sensitivity
    scope: ConfigurationScope = ConfigurationScope.CONTROL_PLANE
    required_in_production: bool
    application_mode: ConfigurationApplicationMode
    editable: bool = False
    configured: bool
    source: ConfigurationSource
    value: str | int | float | bool | None = None
    display_name: str = ""
    category: str = "process"
    data_type: str = "string"
    default_value: str | int | float | bool | None = None
    validation_rules: dict[str, str | int | float] = Field(default_factory=dict)
    consumer: str | None = None
    rollback: str = "Restore deployment configuration and restart the component."


class ConfigurationCatalogResponse(BaseModel):
    environment: str
    read_only: bool = True
    settings: list[ConfigurationSettingResponse] = Field(default_factory=list)
    revision: int = 0
    overrides: dict[str, int | float] = Field(default_factory=dict)


class ConfigurationChange(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: int = Field(ge=0)
    # Null removes the operator override and reveals the deployment-resolved value.
    changes: dict[str, int | float | None] = Field(min_length=1, max_length=14)


class ConfigurationApply(ConfigurationChange):
    preview_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm: Literal[True]


class ConfigurationDifference(BaseModel):
    key: str
    before: int | float
    after: int | float
    source_before: ConfigurationSource
    source_after: ConfigurationSource


class ConfigurationPreview(BaseModel):
    expected_revision: int
    preview_digest: str
    differences: list[ConfigurationDifference]
    affected_components: list[str]
    impact: str
    rollback: str
    overrides: dict[str, int | float]


class ConfigurationApplied(BaseModel):
    revision: int
    status: Literal["accepted_for_new_requests"] = "accepted_for_new_requests"
    acknowledged_by: str
    preview_digest: str


class ConfigurationRevisionResponse(BaseModel):
    revision: int
    previous_revision: int
    created_at: datetime
    actor: str
    correlation_id: str
    overrides: dict[str, int | float]
    preview_digest: str


class ConfigurationExport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    format: str
    product: Literal["ModelForge"] = "ModelForge"
    source_version: str
    overrides: dict[str, int | float] = Field(max_length=14)
    secret_slots: list[str] = Field(max_length=20)


class ConfigurationImport(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: int = Field(ge=0)
    document: ConfigurationExport


class ConfigurationProposal(BaseModel):
    change: ConfigurationChange
    preview: ConfigurationPreview


class ConfigurationRollback(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected_revision: int = Field(ge=0)
