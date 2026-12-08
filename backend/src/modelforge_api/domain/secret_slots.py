"""Contracts for the sole supported retrievable platform secret."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

SLOT = "huggingface_control_plane"


class SecretSlotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    expected_revision: int = Field(ge=0)
    reason: str = Field(min_length=8, max_length=500)

    @field_validator("reason")
    @classmethod
    def safe_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 8 or any(prefix in value for prefix in ("hf_", "mfop", "mfsvc_", "mfnode_", "mfenroll_")):
            raise ValueError("Provide a non-secret explanation of at least eight characters")
        return value


class SecretSlotSet(SecretSlotRequest):
    value: SecretStr = Field(min_length=1, max_length=4096)

    @field_validator("value")
    @classmethod
    def valid_token(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if not raw.startswith("hf_") or not raw.isascii() or not all(c.isalnum() or c in "_-" for c in raw) or len(raw) < 8:
            raise ValueError("Provide a valid Hugging Face token without whitespace")
        return value


class SecretSlotVersionRequest(SecretSlotRequest):
    version: int = Field(ge=1)


class SecretSlotRevoke(SecretSlotRequest):
    confirm_slot: Literal["huggingface_control_plane"]


class SecretVersionMetadata(BaseModel):
    version: int
    key_id: str
    created_at: datetime
    revoked_at: datetime | None
    test_status: Literal["untested", "passed", "failed"]
    tested_at: datetime | None
    test_code: str | None


class SecretSlotMetadata(BaseModel):
    slot: Literal["huggingface_control_plane"] = "huggingface_control_plane"
    revision: int
    source: Literal["deployment", "managed"]
    state: Literal["deployment", "pending", "active", "revoked", "quarantined"]
    configured: bool
    consumer: Literal["huggingface_control_plane_metadata"] = "huggingface_control_plane_metadata"
    application_mode: Literal["new_requests"] = "new_requests"
    root_key_available: bool
    candidate_version: int | None
    active_version: int | None
    versions: list[SecretVersionMetadata]
    node_credentials_managed: Literal[False] = False


class DeploymentSecretMetadata(BaseModel):
    key: str
    configured: bool
    consumer: str
    application_mode: Literal["restart_required"] = "restart_required"
    editable: Literal[False] = False


class SecretSlotCatalog(BaseModel):
    slot: SecretSlotMetadata
    deployment_secrets: list[DeploymentSecretMetadata]
