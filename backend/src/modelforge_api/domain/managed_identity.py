"""Bounded, secret-safe contracts for the managed personal-key provider."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Role = Literal["viewer", "operator", "admin"]


class ManagedIdentityRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, strict=True)
    reason: str = Field(min_length=8, max_length=500)

    @field_validator("reason")
    @classmethod
    def safe_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 8 or any(prefix in value for prefix in ("mfopm_", "mfop_", "mfsvc_", "mfnode_", "mfenroll_")):
            raise ValueError("Use a non-secret explanation of at least eight characters")
        return value


class ManagedIdentityCreate(ManagedIdentityRequest):
    slug: str = Field(pattern=r"^[a-z][a-z0-9-]{0,62}$")
    role: Role
    expires_in_days: int = Field(ge=1, le=365)
    expected_revision: int = Field(ge=0)


class ManagedIdentityRotate(ManagedIdentityRequest):
    expected_version: int = Field(ge=1)
    expires_in_days: int = Field(ge=1, le=365)
    overlap_seconds: int = Field(ge=0, le=900)


class ManagedIdentityChange(ManagedIdentityRequest):
    expected_version: int = Field(ge=1)
    role: Role
    enabled: bool


class ManagedIdentityRevoke(ManagedIdentityRequest):
    expected_version: int = Field(ge=1)
    confirm_subject: str = Field(max_length=71)


class ManagedCredentialMetadata(BaseModel):
    id: str
    expires_at: datetime
    revoked_at: datetime | None
    superseded_at: datetime | None
    last_used_at: datetime | None
    activated: bool
    usable: bool


class ManagedIdentityMetadata(BaseModel):
    subject: str
    slug: str
    source: Literal["managed"] = "managed"
    role: Role
    enabled: bool
    version: int
    created_at: datetime
    credentials: list[ManagedCredentialMetadata]


class DeploymentIdentityMetadata(BaseModel):
    subject: str
    role: Role
    credential_id: str
    expires_at: datetime
    source: Literal["deployment"] = "deployment"


class ManagedIdentityList(BaseModel):
    revision: int
    initialized: bool
    identities: list[ManagedIdentityMetadata]
    deployment_identities: list[DeploymentIdentityMetadata]


class ManagedIdentityResult(BaseModel):
    revision: int
    identity: ManagedIdentityMetadata


class ManagedIdentityIssued(ManagedIdentityResult):
    one_time_key: str = Field(repr=False)
