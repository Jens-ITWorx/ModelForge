"""The shared Ollama estate: models applications use directly, outside the capability gateway.

ModelForge does not serve or manage these models. It observes them through the runtime worker and
compares them with the consumers declared in `config/estate/shared-ollama.yaml`, so an operator can
see what is stored, who relies on it and where the two disagree.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MODEL_NAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,254}$"
CONSUMER_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"


class EstateModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OllamaModelObservation(EstateModel):
    name: str = Field(pattern=MODEL_NAME_PATTERN)
    digest: str | None = Field(default=None, max_length=255)
    size_bytes: int | None = Field(default=None, ge=0)
    modified_at: str | None = Field(default=None, max_length=64)
    family: str | None = Field(default=None, max_length=64)
    parameter_size: str | None = Field(default=None, max_length=64)
    quantization: str | None = Field(default=None, max_length=64)
    resident: bool = False
    resident_vram_bytes: int | None = Field(default=None, ge=0)
    resident_until: str | None = Field(default=None, max_length=64)


class AgentOllamaInventoryReport(EstateModel):
    observed_at: datetime
    reachable: bool
    models: list[OllamaModelObservation] = Field(default_factory=list, max_length=256)


class SharedOllamaDeclaration(EstateModel):
    """One model an application is configured to call on the shared Ollama."""

    name: str = Field(pattern=MODEL_NAME_PATTERN)
    purpose: str = Field(min_length=1, max_length=255)
    consumers: list[str] = Field(default_factory=list, max_length=64)


class SharedOllamaManifest(EstateModel):
    schema_version: Literal[1] = 1
    models: list[SharedOllamaDeclaration] = Field(default_factory=list, max_length=256)


EstateStatus = Literal["in_use", "unclaimed", "missing", "managed"]


class SharedOllamaModelResponse(EstateModel):
    name: str
    # in_use: stored and declared; unclaimed: stored, nobody declares it; missing: declared but not
    # stored; managed: a ModelForge-approved alias served through the gateway.
    status: EstateStatus
    purpose: str | None
    consumers: list[str]
    stored: bool
    digest: str | None
    size_bytes: int | None
    modified_at: str | None
    family: str | None
    parameter_size: str | None
    quantization: str | None
    resident: bool
    resident_vram_bytes: int | None
    resident_until: str | None


class SharedOllamaNodeResponse(EstateModel):
    node_id: uuid.UUID
    node_name: str
    # None: the worker on this node has not reported within the retention window.
    observed_at: datetime | None
    received_at: datetime | None
    reachable: bool | None
    stored_bytes: int
    models: list[SharedOllamaModelResponse]


class SharedOllamaEstateResponse(EstateModel):
    retention_seconds: int
    nodes: list[SharedOllamaNodeResponse]
