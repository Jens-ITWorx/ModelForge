from __future__ import annotations

import re
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class TelemetryType(StrEnum):
    COUNTER = "COUNTER"
    GAUGE = "GAUGE"
    HISTOGRAM = "HISTOGRAM"
    EVENT = "EVENT"
    STATE = "STATE"


class SLOState(StrEnum):
    HEALTHY = "HEALTHY"
    AT_RISK = "AT_RISK"
    BREACHED = "BREACHED"
    INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
    STALE = "STALE"
    DISABLED = "DISABLED"


class AlertState(StrEnum):
    PENDING = "PENDING"
    FIRING = "FIRING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    RESOLVED = "RESOLVED"
    SUPPRESSED = "SUPPRESSED"


class AlertSeverity(StrEnum):
    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class OperationalModel(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


class MetricDefinition(OperationalModel):
    name: str = Field(pattern=r"^modelforge_[a-z][a-z0-9_]*$")
    type: TelemetryType
    help: str = Field(min_length=3, max_length=500)
    labels: tuple[str, ...] = ()

    @field_validator("labels")
    @classmethod
    def bounded_labels(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        forbidden = {
            "request_id",
            "artifact_sha",
            "query",
            "project_uuid",
            "filename",
            "error_text",
        }
        if len(value) > 6 or len(set(value)) != len(value) or forbidden.intersection(value):
            raise ValueError("metric labels must be unique, bounded and non-sensitive")
        if any(not re.fullmatch(r"[a-z][a-z0-9_]*", item) for item in value):
            raise ValueError("metric label names must use snake_case")
        return value


class MetricRegistry:
    """Process-local Prometheus registry; DB history is deliberately a separate concern."""

    def __init__(self) -> None:
        self._definitions: dict[str, MetricDefinition] = {}
        self._values: dict[tuple[str, tuple[tuple[str, str], ...]], float] = defaultdict(float)
        self._histograms: dict[tuple[str, tuple[tuple[str, str], ...]], list[float]] = defaultdict(
            list
        )
        self._lock = threading.Lock()
        self.started_at = time.time()

    def define(self, definition: MetricDefinition) -> None:
        current = self._definitions.get(definition.name)
        if current and current != definition:
            raise ValueError(f"metric {definition.name} is already defined differently")
        self._definitions[definition.name] = definition

    def _key(self, name: str, labels: dict[str, str]) -> tuple[str, tuple[tuple[str, str], ...]]:
        definition = self._definitions[name]
        if set(labels) != set(definition.labels):
            raise ValueError(f"metric {name} requires labels {definition.labels}")
        if any(len(value) > 128 or "\n" in value for value in labels.values()):
            raise ValueError("metric label values must be bounded single-line values")
        return name, tuple(sorted(labels.items()))

    def increment(self, name: str, labels: dict[str, str], value: float = 1.0) -> None:
        if self._definitions[name].type is not TelemetryType.COUNTER or value < 0:
            raise ValueError("only counters accept non-negative increments")
        with self._lock:
            self._values[self._key(name, labels)] += value

    def gauge(self, name: str, labels: dict[str, str], value: float) -> None:
        if self._definitions[name].type is not TelemetryType.GAUGE:
            raise ValueError("only gauges accept current values")
        with self._lock:
            self._values[self._key(name, labels)] = value

    def observe(self, name: str, labels: dict[str, str], value: float) -> None:
        if self._definitions[name].type is not TelemetryType.HISTOGRAM or value < 0:
            raise ValueError("only histograms accept non-negative observations")
        with self._lock:
            samples = self._histograms[self._key(name, labels)]
            samples.append(value)
            if len(samples) > 10_000:
                del samples[: len(samples) - 10_000]

    def histogram(self, name: str, labels: dict[str, str]) -> list[float]:
        with self._lock:
            return list(self._histograms.get(self._key(name, labels), []))

    def samples(self, name: str) -> list[tuple[dict[str, str], float]]:
        with self._lock:
            return [
                (dict(labels), value)
                for (metric, labels), value in self._values.items()
                if metric == name
            ]

    @staticmethod
    def _label_text(labels: tuple[tuple[str, str], ...]) -> str:
        if not labels:
            return ""
        escaped = [f'{key}="{value.replace(chr(92), chr(92) * 2).replace(chr(34), chr(92) + chr(34))}"' for key, value in labels]
        return "{" + ",".join(escaped) + "}"

    def render(self) -> str:
        buckets = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
        lines: list[str] = []
        with self._lock:
            for name, definition in sorted(self._definitions.items()):
                lines.extend((f"# HELP {name} {definition.help}", f"# TYPE {name} {definition.type.value.lower()}"))
                for (metric, labels), value in sorted(self._values.items()):
                    if metric == name:
                        lines.append(f"{name}{self._label_text(labels)} {value}")
                for (metric, labels), values in sorted(self._histograms.items()):
                    if metric != name:
                        continue
                    label_text = self._label_text(labels)
                    for upper_bound in buckets:
                        bucket_labels = tuple(sorted((*labels, ("le", str(upper_bound)))))
                        count = sum(value <= upper_bound for value in values)
                        lines.append(f"{name}_bucket{self._label_text(bucket_labels)} {count}")
                    infinite_labels = tuple(sorted((*labels, ("le", "+Inf"))))
                    lines.append(
                        f"{name}_bucket{self._label_text(infinite_labels)} {len(values)}"
                    )
                    lines.append(f"{name}_count{label_text} {len(values)}")
                    lines.append(f"{name}_sum{label_text} {sum(values)}")
        lines.append(f"modelforge_process_uptime_seconds {max(0.0, time.time() - self.started_at)}")
        return "\n".join(lines) + "\n"


metrics = MetricRegistry()
for _definition in (
    MetricDefinition(name="modelforge_api_requests_total", type=TelemetryType.COUNTER, help="Bounded API request outcomes", labels=("method", "route_class", "status_class")),
    MetricDefinition(name="modelforge_api_request_duration_seconds", type=TelemetryType.HISTOGRAM, help="API request duration", labels=("method", "route_class")),
    MetricDefinition(name="modelforge_observability_degraded", type=TelemetryType.GAUGE, help="Historical observability persistence is degraded", labels=()),
):
    metrics.define(_definition)


class SLIDefinitionCreate(OperationalModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,127}$")
    name: str = Field(min_length=3, max_length=255)
    service: str = Field(min_length=2, max_length=128)
    capability: str | None = Field(default=None, max_length=128)
    measurement: Literal["SUCCESS_RATIO", "LATENCY_P95", "FRESHNESS", "CORRECTNESS_RATIO"]
    valid_population: dict[str, Any]
    success_condition: dict[str, Any]
    default_window_seconds: int = Field(ge=60, le=2_592_000)


class SLOPolicyCreate(OperationalModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,127}$")
    sli_definition_id: uuid.UUID
    objective: float = Field(gt=0, le=1)
    threshold_ms: float | None = Field(default=None, gt=0)
    rolling_window_seconds: int = Field(ge=60, le=2_592_000)
    minimum_sample_count: int = Field(ge=1, le=1_000_000)
    severity: AlertSeverity
    environment: Literal["PRODUCTION", "LAB", "BACKGROUND"]
    effective_from: datetime
    rationale: str = Field(min_length=10, max_length=4000)
    created_by: str = Field(default="operator", min_length=1, max_length=255)


class AlertRuleCreate(OperationalModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_.-]{2,127}$")
    alert_type: str = Field(pattern=r"^[A-Z][A-Z0-9_]{2,63}$")
    signal: str = Field(min_length=3, max_length=128)
    slo_policy_id: uuid.UUID | None = None
    condition: dict[str, Any]
    pending_seconds: int = Field(ge=0, le=86_400)
    severity: AlertSeverity
    labels: dict[str, str] = Field(default_factory=dict)
    cooldown_seconds: int = Field(ge=0, le=604_800)
    recovery_condition: dict[str, Any]
    created_by: str = Field(default="operator", min_length=1, max_length=255)

    @field_validator("labels")
    @classmethod
    def validate_labels(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > 8 or any(len(key) > 64 or len(item) > 128 for key, item in value.items()):
            raise ValueError("alert labels must be bounded")
        return value


class MaintenanceWindowCreate(OperationalModel):
    name: str = Field(min_length=3, max_length=255)
    starts_at: datetime
    ends_at: datetime
    matcher: dict[str, str]
    reason: str = Field(min_length=5, max_length=2000)
    created_by: str = Field(default="operator", min_length=1, max_length=255)

    @model_validator(mode="after")
    def ordered(self) -> MaintenanceWindowCreate:
        if self.ends_at <= self.starts_at:
            raise ValueError("maintenance window end must follow start")
        return self


class AlertAction(OperationalModel):
    actor: str = Field(min_length=1, max_length=255)
    reason: str = Field(min_length=3, max_length=2000)


class SLIDefinitionResponse(SLIDefinitionCreate):
    id: uuid.UUID
    enabled: bool
    created_at: datetime


class SLOPolicyResponse(SLOPolicyCreate):
    id: uuid.UUID
    revision: int
    active: bool
    fingerprint: str
    created_at: datetime


class AlertRuleResponse(AlertRuleCreate):
    id: uuid.UUID
    revision: int
    active: bool
    fingerprint: str
    created_at: datetime


class MaintenanceWindowResponse(MaintenanceWindowCreate):
    id: uuid.UUID
    active: bool
    created_at: datetime


class AlertHistoryResponse(OperationalModel):
    id: uuid.UUID
    alert_id: uuid.UUID
    from_state: str | None
    to_state: str
    actor: str
    reason: str
    evidence: dict[str, Any]
    occurred_at: datetime


class IncidentResponse(OperationalModel):
    id: uuid.UUID
    fingerprint: str
    title: str
    state: str
    severity: str
    root_subject_type: str
    root_subject_ref: str
    correlation: Literal["RELATED", "LIKELY_ROOT", "DOWNSTREAM", "UNKNOWN"]
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None


class SLOEvaluationResponse(OperationalModel):
    id: uuid.UUID
    policy_id: uuid.UUID
    policy_key: str
    policy_revision: int
    sli_key: str
    environment: str
    objective: float
    observed_value: float | None
    threshold_ms: float | None
    sample_count: int
    good_count: int
    bad_count: int
    state: SLOState
    window_start: datetime
    window_end: datetime
    observed_at: datetime
    freshness_seconds: float | None
    allowed_bad: float | None
    consumed_bad: int | None
    remaining_bad: float | None
    short_burn_rate: float | None
    long_burn_rate: float | None
    evidence: dict[str, Any]


class AlertResponse(OperationalModel):
    id: uuid.UUID
    rule_id: uuid.UUID
    fingerprint: str
    alert_type: str
    severity: str
    state: AlertState
    source: str
    subject_type: str
    subject_ref: str
    summary: str
    details: dict[str, Any]
    first_seen_at: datetime
    last_seen_at: datetime
    firing_at: datetime | None
    acknowledged_at: datetime | None
    acknowledged_by: str | None
    resolved_at: datetime | None
    suppressed_until: datetime | None
    occurrence_count: int


class CapacitySnapshotResponse(OperationalModel):
    id: uuid.UUID
    observed_at: datetime
    received_at: datetime
    node_id: uuid.UUID
    node_name: str
    accelerator_id: uuid.UUID | None
    gpu_total_bytes: int | None
    gpu_observed_bytes: int | None
    gpu_external_bytes: int | None
    gpu_managed_resident_bytes: int | None
    gpu_leased_bytes: int | None
    gpu_reserve_bytes: int | None
    gpu_schedulable_bytes: int | None
    pressure_state: str
    system_ram_total_bytes: int | None
    system_ram_available_bytes: int | None
    storage_total_bytes: int | None
    storage_free_bytes: int | None
    availability: str
    freshness_seconds: float


class ActiveSchedulerLeaseResponse(OperationalModel):
    lease_id: uuid.UUID
    project_id: uuid.UUID | None
    node_id: uuid.UUID | None
    accelerator_id: uuid.UUID
    deployment_id: uuid.UUID
    lease_state: Literal["PENDING", "GRANTED", "ACTIVE", "RELEASING"]
    workload_status: Literal["QUEUED", "RUNNING", "UNKNOWN"]
    priority: str
    lease_type: Literal[
        "RESIDENCY_RESERVATION", "REQUEST_EXECUTION", "LOAD_TRANSITION", "UNKNOWN"
    ]
    reserved_vram_bytes: int
    materialized_vram_bytes: int
    created_at: datetime
    acquired_at: datetime | None
    heartbeat_at: datetime | None
    expires_at: datetime


class ActiveSchedulerLeaseInventoryResponse(OperationalModel):
    observed_at: datetime
    completeness: Literal["COMPLETE", "TRUNCATED"]
    limit: int
    returned_count: int
    leases: list[ActiveSchedulerLeaseResponse]


class TrendResponse(OperationalModel):
    subject: str
    sample_count: int
    period_start: datetime | None
    period_end: datetime | None
    status: Literal["AVAILABLE", "INSUFFICIENT_DATA", "STALE"]
    metrics: dict[str, float | int | None]
    forecast: dict[str, Any]


class OperationsOverview(OperationalModel):
    status: Literal["HEALTHY", "DEGRADED", "OBSERVABILITY_DEGRADED"]
    observed_at: datetime
    active_alerts: list[AlertResponse]
    slo_evaluations: list[SLOEvaluationResponse]
    capacity: list[CapacitySnapshotResponse]
    capability_health: list[dict[str, Any]]
    project_health: list[dict[str, Any]]
    recent_failures: list[dict[str, Any]]
    history_available: bool


# Endpoints an idle worker, agent or container health check calls every few seconds. A successful
# call is only counted in the metrics; a failure is still logged.
ROUTINE_POLL_PATHS = frozenset(
    {
        "/api/v1/agent/serving-jobs/next",
        "/api/v1/agent/runtime-probes/next",
        "/api/v1/agent/artifact-jobs/next",
        "/api/v1/agent/serving-state",
        "/api/v1/agent/heartbeat",
        "/api/v1/agent/telemetry",
        "/api/v1/agent/external-creative/demand",
        "/api/v1/agent/ollama-inventory",
        "/api/v1/health/live",
    }
)


def is_routine_poll(path: str, status_code: int) -> bool:
    return status_code < 400 and path in ROUTINE_POLL_PATHS


def route_class(path: str) -> str:
    if path.startswith("/api/v1/capabilities/") or path == "/v1/embeddings":
        return "gateway"
    if path.startswith("/api/v1/agent/"):
        return "agent"
    if path.startswith("/api/v1/admin/"):
        return "admin"
    if path.startswith("/api/v1/health/"):
        return "health"
    if path == "/metrics":
        return "metrics"
    return "control_plane"
