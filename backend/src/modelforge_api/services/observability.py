from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from statistics import mean, median
from typing import Any, Literal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from modelforge_api.db import rows_affected
from modelforge_api.domain.observability import (
    ActiveSchedulerLeaseInventoryResponse,
    ActiveSchedulerLeaseResponse,
    AlertAction,
    AlertResponse,
    AlertRuleCreate,
    AlertRuleResponse,
    AlertSeverity,
    AlertState,
    CapacitySnapshotResponse,
    MaintenanceWindowCreate,
    MaintenanceWindowResponse,
    OperationsOverview,
    SLIDefinitionCreate,
    SLIDefinitionResponse,
    SLOEvaluationResponse,
    SLOPolicyCreate,
    SLOPolicyResponse,
    SLOState,
    TrendResponse,
    metrics,
)
from modelforge_api.persistence.models import (
    Accelerator,
    AcceleratorTelemetryLatest,
    AlertHistoryEvent,
    AlertRuleRevision,
    ArtifactJob,
    BackupSet,
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    CapabilityResourceEnvelope,
    CapacityAggregate,
    CapacitySnapshot,
    ComputeNode,
    EvaluationRun,
    GatewayRequest,
    HostTelemetryLatest,
    IncidentTimelineEvent,
    LifecycleOperation,
    MaintenanceWindow,
    MigrationCutoverOperation,
    MigrationPlan,
    ModelArtifact,
    OperationalAlert,
    OperationalIncident,
    PlacementPlanRecord,
    Project,
    ProjectBinding,
    RecoveryAssetRecord,
    ResidencyAllocation,
    RestoreOperation,
    SchedulerAcceleratorState,
    ServiceClient,
    ServiceLevelIndicator,
    ServingGpuLease,
    ServingJob,
    SLOEvaluation,
    SLOPolicyRevision,
    StorageRoot,
    StorageVolumeState,
)
from modelforge_api.services.alert_notifications import enqueue_alert_transition
from modelforge_api.services.audit import AuditWriter
from modelforge_api.settings import Settings, get_settings


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _hash(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _metric_label(value: object) -> str:
    """Escape and bound one low-cardinality Prometheus label value."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")[:128]


def _metric_line(name: str, value: float, **labels: object) -> str:
    label_text = ",".join(f'{key}="{_metric_label(item)}"' for key, item in sorted(labels.items()))
    return f"{name}{{{label_text}}} {value}" if label_text else f"{name} {value}"


class ObservabilityError(Exception):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class ObservabilityService:
    RAW_RETENTION_DAYS = 7
    AGGREGATE_RETENTION_DAYS = 90
    MIN_FORECAST_SAMPLES = 12
    MIN_FORECAST_SPAN = timedelta(hours=1)

    def __init__(
        self,
        session: Session,
        settings: Settings | None = None,
        actor: str = "observability-engine",
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.audit = AuditWriter(session, "system", actor)

    def ensure_defaults(self) -> None:
        definitions = (
            SLIDefinitionCreate(
                key="platform.api.availability",
                name="Platform API availability",
                service="platform-api",
                measurement="SUCCESS_RATIO",
                valid_population={"route_classes": ["control_plane", "health"]},
                success_condition={"status_classes": ["2xx", "3xx"]},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="gateway.availability",
                name="Gateway request availability",
                service="gateway",
                measurement="SUCCESS_RATIO",
                valid_population={"authenticated": True},
                success_condition={"status": "completed"},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="gateway.latency.p95",
                name="Gateway p95 latency",
                service="gateway",
                measurement="LATENCY_P95",
                valid_population={"status": "completed"},
                success_condition={"field": "total_latency_ms"},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="scheduler.correctness",
                name="Scheduler decision correctness",
                service="scheduler",
                measurement="CORRECTNESS_RATIO",
                valid_population={"persisted_plans": True},
                success_condition={"typed_verdict": True},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="node.freshness",
                name="Production node freshness",
                service="node-agent",
                measurement="FRESHNESS",
                valid_population={"production_eligible": True},
                success_condition={"max_age_seconds": 90},
                default_window_seconds=3600,
            ),
            SLIDefinitionCreate(
                key="runtime.success",
                name="Runtime operation success",
                service="runtime",
                measurement="SUCCESS_RATIO",
                valid_population={"operations": ["load", "invoke", "unload", "health"]},
                success_condition={"status": "completed"},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="migration.reliability",
                name="Migration operation reliability",
                service="migration",
                measurement="CORRECTNESS_RATIO",
                valid_population={"terminal": True},
                success_condition={"failure_states": ["FAILED", "MANUAL_INTERVENTION_REQUIRED"]},
                default_window_seconds=604_800,
            ),
            SLIDefinitionCreate(
                key="rag.embedding.success",
                name="RAG embedding success",
                service="gateway",
                capability="rag.embedding@1",
                measurement="SUCCESS_RATIO",
                valid_population={"capability": "rag.embedding"},
                success_condition={"status": "completed"},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="rag.embedding.latency.p95",
                name="RAG embedding p95 latency",
                service="gateway",
                capability="rag.embedding@1",
                measurement="LATENCY_P95",
                valid_population={"capability": "rag.embedding", "status": "completed"},
                success_condition={"field": "total_latency_ms"},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="vision.embedding.lab.success",
                name="Vision LAB success",
                service="gateway",
                capability="vision.embedding@1",
                measurement="SUCCESS_RATIO",
                valid_population={"capability": "vision.embedding", "environment": "LAB"},
                success_condition={"status": "completed"},
                default_window_seconds=86_400,
            ),
            SLIDefinitionCreate(
                key="speech.transcription.lab.success",
                name="Speech LAB success",
                service="gateway",
                capability="speech.transcription@1",
                measurement="SUCCESS_RATIO",
                valid_population={"capability": "speech.transcription", "environment": "LAB"},
                success_condition={"status": "completed"},
                default_window_seconds=86_400,
            ),
        )
        existing = {item.key for item in self.session.scalars(select(ServiceLevelIndicator))}
        for definition_request in definitions:
            if definition_request.key not in existing:
                self.session.add(ServiceLevelIndicator(**definition_request.model_dump()))
        self.session.flush()
        ids = {item.key: item.id for item in self.session.scalars(select(ServiceLevelIndicator))}
        effective = datetime(2026, 8, 27, tzinfo=UTC)
        policies = (
            SLOPolicyCreate(
                key="platform.api.production",
                sli_definition_id=ids["platform.api.availability"],
                objective=0.99,
                rolling_window_seconds=86_400,
                minimum_sample_count=20,
                severity=AlertSeverity.CRITICAL,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="A local control plane must serve at least 99% of valid API requests; fewer than twenty samples are not representative.",
            ),
            SLOPolicyCreate(
                key="gateway.production",
                sli_definition_id=ids["gateway.availability"],
                objective=0.99,
                rolling_window_seconds=86_400,
                minimum_sample_count=20,
                severity=AlertSeverity.CRITICAL,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="Stable capability routing must fail closed while maintaining a 99% valid-request success objective.",
            ),
            SLOPolicyCreate(
                key="rag.embedding.production.success",
                sli_definition_id=ids["rag.embedding.success"],
                objective=0.99,
                rolling_window_seconds=86_400,
                minimum_sample_count=20,
                severity=AlertSeverity.CRITICAL,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="RAG embedding is the established stable capability and receives the production error budget.",
            ),
            SLOPolicyCreate(
                key="rag.embedding.production.latency",
                sli_definition_id=ids["rag.embedding.latency.p95"],
                objective=0.95,
                threshold_ms=1000.0,
                rolling_window_seconds=86_400,
                minimum_sample_count=20,
                severity=AlertSeverity.WARNING,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="One second p95 allows measured shared-GPU variance while detecting a material regression from M13 warm baselines.",
            ),
            SLOPolicyCreate(
                key="gpu_node.production.freshness",
                sli_definition_id=ids["node.freshness"],
                objective=0.99,
                threshold_ms=90_000.0,
                rolling_window_seconds=3600,
                minimum_sample_count=1,
                severity=AlertSeverity.CRITICAL,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="The existing server-received 30/90 second stale/offline contract is the authoritative node freshness boundary.",
            ),
            SLOPolicyCreate(
                key="scheduler.production.correctness",
                sli_definition_id=ids["scheduler.correctness"],
                objective=0.995,
                rolling_window_seconds=86_400,
                minimum_sample_count=20,
                severity=AlertSeverity.CRITICAL,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="Admission, queue and typed refusal are valid decisions; internal scheduler failures consume budget.",
            ),
            SLOPolicyCreate(
                key="migration.production.reliability",
                sli_definition_id=ids["migration.reliability"],
                objective=0.99,
                rolling_window_seconds=604_800,
                minimum_sample_count=1,
                severity=AlertSeverity.CRITICAL,
                environment="PRODUCTION",
                effective_from=effective,
                rationale="Completed, cancelled and deliberately rolled-back migrations are valid; unresolved or failed operations are not.",
            ),
            SLOPolicyCreate(
                key="vision.embedding.lab",
                sli_definition_id=ids["vision.embedding.lab.success"],
                objective=0.95,
                rolling_window_seconds=86_400,
                minimum_sample_count=5,
                severity=AlertSeverity.WARNING,
                environment="LAB",
                effective_from=effective,
                rationale="Vision remains LAB and is evaluated operationally without a production error budget.",
            ),
            SLOPolicyCreate(
                key="speech.transcription.lab",
                sli_definition_id=ids["speech.transcription.lab.success"],
                objective=0.95,
                rolling_window_seconds=86_400,
                minimum_sample_count=5,
                severity=AlertSeverity.WARNING,
                environment="LAB",
                effective_from=effective,
                rationale="Speech remains LAB and is evaluated operationally without a production error budget.",
            ),
        )
        existing_policies = {
            item.key
            for item in self.session.scalars(
                select(SLOPolicyRevision).where(SLOPolicyRevision.active.is_(True))
            )
        }
        for policy_request in policies:
            if policy_request.key not in existing_policies:
                self._create_policy(policy_request, audit=False)
        self.session.flush()
        policy_ids = {
            item.key: item.id
            for item in self.session.scalars(
                select(SLOPolicyRevision).where(SLOPolicyRevision.active.is_(True))
            )
        }
        rule_specs: tuple[tuple[str, str, str, dict[str, Any], int, AlertSeverity], ...] = (
            (
                "node.offline",
                "NODE_OFFLINE",
                "node_liveness",
                {"production_only": True},
                10,
                AlertSeverity.CRITICAL,
            ),
            (
                "gpu.pressure",
                "GPU_PRESSURE",
                "gpu_pressure",
                {"states": ["HIGH", "CRITICAL"]},
                30,
                AlertSeverity.WARNING,
            ),
            (
                "storage.low",
                "STORAGE_LOW",
                "storage_headroom",
                {"minimum_usable_bytes": 53_687_091_200},
                0,
                AlertSeverity.WARNING,
            ),
            (
                "gateway.error-rate",
                "GATEWAY_ERROR_RATE",
                "gateway_error_ratio",
                {"maximum_ratio": 0.01, "minimum_samples": 20},
                60,
                AlertSeverity.CRITICAL,
            ),
            (
                "capability.unavailable",
                "CAPABILITY_UNAVAILABLE",
                "capability_health",
                {"production_only": True},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "capability.lab-unavailable",
                "CAPABILITY_UNAVAILABLE",
                "capability_health",
                {"lab_only": True},
                10,
                AlertSeverity.WARNING,
            ),
            (
                "runtime.crash-loop",
                "RUNTIME_CRASH_LOOP",
                "runtime_crash_count",
                {"maximum_failures": 2, "window_seconds": 600},
                60,
                AlertSeverity.CRITICAL,
            ),
            (
                "queue.saturation",
                "QUEUE_SATURATION",
                "queue_depth",
                {"maximum_depth": 8},
                60,
                AlertSeverity.WARNING,
            ),
            (
                "migration.failure",
                "MIGRATION_FAILURE",
                "migration_failure",
                {},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "rollback.failure",
                "ROLLBACK_FAILURE",
                "rollback_failure",
                {},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "artifact.integrity",
                "ARTIFACT_INTEGRITY",
                "artifact_integrity",
                {},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "capability.capacity-headroom",
                "CAPABILITY_CAPACITY",
                "capability_capacity",
                {"production_only": True},
                60,
                AlertSeverity.WARNING,
            ),
            (
                "recovery.backup-stale",
                "BACKUP_STALE",
                "backup_freshness",
                {"maximum_age_seconds": 93_600},
                0,
                AlertSeverity.WARNING,
            ),
            (
                "recovery.backup-failed",
                "BACKUP_FAILED",
                "backup_failure",
                {"window_seconds": 86_400},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "recovery.backup-verification-failed",
                "BACKUP_VERIFICATION_FAILED",
                "backup_failure",
                {"window_seconds": 86_400, "verification_only": True},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "recovery.restore-failed",
                "RESTORE_FAILED",
                "restore_failure",
                {"window_seconds": 86_400},
                0,
                AlertSeverity.CRITICAL,
            ),
            (
                "recovery.readiness-degraded",
                "RECOVERY_READINESS_DEGRADED",
                "recovery_readiness",
                {},
                0,
                AlertSeverity.WARNING,
            ),
        )
        existing_rules = {
            item.key
            for item in self.session.scalars(
                select(AlertRuleRevision).where(AlertRuleRevision.active.is_(True))
            )
        }
        for key, alert_type, signal, condition, pending, severity in rule_specs:
            if key in existing_rules:
                continue
            self._create_rule(
                AlertRuleCreate(
                    key=key,
                    alert_type=alert_type,
                    signal=signal,
                    slo_policy_id=policy_ids.get("gateway.production")
                    if alert_type == "GATEWAY_ERROR_RATE"
                    else None,
                    condition=condition,
                    pending_seconds=pending,
                    severity=severity,
                    labels={"owner": "modelforge"},
                    cooldown_seconds=300,
                    recovery_condition={"condition_clear": True},
                ),
                audit=False,
            )
        self.session.commit()

    def definitions(self) -> list[SLIDefinitionResponse]:
        return [
            SLIDefinitionResponse.model_validate(item)
            for item in self.session.scalars(
                select(ServiceLevelIndicator).order_by(ServiceLevelIndicator.key)
            )
        ]

    def policies(self) -> list[SLOPolicyResponse]:
        return [
            SLOPolicyResponse.model_validate(item)
            for item in self.session.scalars(
                select(SLOPolicyRevision).order_by(
                    SLOPolicyRevision.key, SLOPolicyRevision.revision.desc()
                )
            )
        ]

    def create_policy(self, request: SLOPolicyCreate) -> SLOPolicyResponse:
        result = self._create_policy(request, audit=True)
        self.session.commit()
        return SLOPolicyResponse.model_validate(result)

    def _create_policy(self, request: SLOPolicyCreate, *, audit: bool) -> SLOPolicyRevision:
        if not self.session.get(ServiceLevelIndicator, request.sli_definition_id):
            raise ObservabilityError(404, "SLI_NOT_FOUND", "SLI definition does not exist")
        previous = self.session.scalar(
            select(SLOPolicyRevision)
            .where(SLOPolicyRevision.key == request.key)
            .order_by(SLOPolicyRevision.revision.desc())
            .limit(1)
        )
        if previous and previous.active:
            previous.active = False
        revision = (previous.revision + 1) if previous else 1
        payload = {**request.model_dump(mode="json"), "revision": revision}
        row = SLOPolicyRevision(
            **request.model_dump(), revision=revision, active=True, fingerprint=_hash(payload)
        )
        self.session.add(row)
        self.session.flush()
        if audit:
            self.audit.write(
                "SLO_POLICY_REVISION_CREATED",
                "slo_policy",
                str(row.id),
                {"key": row.key, "revision": row.revision, "environment": row.environment},
            )
        return row

    def rules(self) -> list[AlertRuleResponse]:
        return [
            AlertRuleResponse.model_validate(item)
            for item in self.session.scalars(
                select(AlertRuleRevision).order_by(
                    AlertRuleRevision.key, AlertRuleRevision.revision.desc()
                )
            )
        ]

    def create_rule(self, request: AlertRuleCreate) -> AlertRuleResponse:
        row = self._create_rule(request, audit=True)
        self.session.commit()
        return AlertRuleResponse.model_validate(row)

    def _create_rule(self, request: AlertRuleCreate, *, audit: bool) -> AlertRuleRevision:
        if request.slo_policy_id and not self.session.get(SLOPolicyRevision, request.slo_policy_id):
            raise ObservabilityError(404, "SLO_POLICY_NOT_FOUND", "SLO policy does not exist")
        previous = self.session.scalar(
            select(AlertRuleRevision)
            .where(AlertRuleRevision.key == request.key)
            .order_by(AlertRuleRevision.revision.desc())
            .limit(1)
        )
        if previous and previous.active:
            previous.active = False
        revision = (previous.revision + 1) if previous else 1
        payload = {**request.model_dump(mode="json"), "revision": revision}
        row = AlertRuleRevision(
            **request.model_dump(), revision=revision, active=True, fingerprint=_hash(payload)
        )
        self.session.add(row)
        self.session.flush()
        if audit:
            self.audit.write(
                "ALERT_RULE_REVISION_CREATED",
                "alert_rule",
                str(row.id),
                {"key": row.key, "revision": revision, "severity": row.severity},
            )
        return row

    def maintenance_windows(self) -> list[MaintenanceWindowResponse]:
        return [
            MaintenanceWindowResponse.model_validate(item)
            for item in self.session.scalars(
                select(MaintenanceWindow).order_by(MaintenanceWindow.starts_at.desc())
            )
        ]

    def create_maintenance_window(
        self, request: MaintenanceWindowCreate
    ) -> MaintenanceWindowResponse:
        row = MaintenanceWindow(**request.model_dump(), active=True)
        self.session.add(row)
        self.session.flush()
        self.audit.write(
            "MAINTENANCE_WINDOW_CREATED",
            "maintenance_window",
            str(row.id),
            {
                "name": row.name,
                "starts_at": row.starts_at.isoformat(),
                "ends_at": row.ends_at.isoformat(),
                "matcher": row.matcher,
            },
        )
        self.session.commit()
        return MaintenanceWindowResponse.model_validate(row)

    def _measurement(
        self,
        sli: ServiceLevelIndicator,
        start: datetime,
        end: datetime,
        *,
        latency_threshold_ms: float | None = None,
    ) -> tuple[float | None, int, int, int, float | None, dict[str, Any]]:
        capability = sli.valid_population.get("capability")
        if sli.key == "platform.api.availability":
            samples = metrics.samples("modelforge_api_requests_total")
            filtered = [
                (labels, value)
                for labels, value in samples
                if labels.get("route_class") in {"control_plane", "health"}
            ]
            total = int(sum(value for _, value in filtered))
            good = int(
                sum(
                    value
                    for labels, value in filtered
                    if labels.get("status_class") in {"2xx", "3xx"}
                )
            )
            return (
                good / total if total else None,
                total,
                good,
                total - good,
                max(0.0, end.timestamp() - metrics.started_at),
                {"source": "process_registry", "since_process_start": True},
            )
        if sli.measurement in {"SUCCESS_RATIO", "LATENCY_P95"} and sli.service == "gateway":
            statement = select(GatewayRequest).where(
                GatewayRequest.created_at >= start, GatewayRequest.created_at <= end
            )
            if capability:
                statement = statement.where(GatewayRequest.capability_key == capability)
            gateway_rows = list(self.session.scalars(statement))
            good_rows = [item for item in gateway_rows if item.status == "completed"]
            if sli.measurement == "LATENCY_P95":
                values = [
                    float(item.total_latency_ms)
                    for item in good_rows
                    if item.total_latency_ms is not None
                ]
                threshold = (
                    latency_threshold_ms
                    if latency_threshold_ms is not None
                    else float(sli.success_condition.get("threshold_ms", math.inf))
                )
                bad = sum(value > threshold for value in values) if math.isfinite(threshold) else 0
                return (
                    _percentile(values, 0.95),
                    len(values),
                    len(values) - bad,
                    bad,
                    None,
                    {
                        "source": "gateway_requests",
                        "percentile": 0.95,
                        "latency_p50_ms": _percentile(values, 0.50),
                        "latency_p95_ms": _percentile(values, 0.95),
                        "latency_p99_ms": _percentile(values, 0.99),
                    },
                )
            return (
                len(good_rows) / len(gateway_rows) if gateway_rows else None,
                len(gateway_rows),
                len(good_rows),
                len(gateway_rows) - len(good_rows),
                None,
                {"source": "gateway_requests"},
            )
        if sli.key == "scheduler.correctness":
            placement_rows = list(
                self.session.scalars(
                    select(PlacementPlanRecord).where(
                        PlacementPlanRecord.created_at >= start,
                        PlacementPlanRecord.created_at <= end,
                    )
                )
            )
            valid = {
                "ADMIT",
                "ADMIT_AFTER_EVICTION",
                "QUEUE",
                "REJECT_CAPACITY",
                "REJECT_HEALTH",
                "REJECT_POLICY",
            }
            good = sum(item.verdict in valid for item in placement_rows)
            return (
                good / len(placement_rows) if placement_rows else None,
                len(placement_rows),
                good,
                len(placement_rows) - good,
                None,
                {"source": "placement_plans"},
            )
        if sli.key == "node.freshness":
            nodes = list(
                self.session.scalars(
                    select(ComputeNode).where(
                        ComputeNode.production_eligible.is_(True), ComputeNode.enabled.is_(True)
                    )
                )
            )
            ages = [
                (end - _aware(item.last_heartbeat_at)).total_seconds()
                for item in nodes
                if item.last_heartbeat_at
            ]
            max_age = float(sli.success_condition.get("max_age_seconds", 90))
            good = sum(item <= max_age for item in ages)
            missing = len(nodes) - len(ages)
            worst = max(ages, default=None)
            return (
                good / len(nodes) if nodes else None,
                len(nodes),
                good,
                len(nodes) - good,
                worst,
                {
                    "source": "compute_nodes",
                    "missing_heartbeat": missing,
                    "max_age_seconds": max_age,
                },
            )
        if sli.key == "runtime.success":
            runtime_rows = list(
                self.session.scalars(
                    select(ServingJob).where(
                        ServingJob.created_at >= start,
                        ServingJob.created_at <= end,
                        ServingJob.operation.in_(["load", "invoke", "unload", "health"]),
                    )
                )
            )
            runtime_terminal = [
                item for item in runtime_rows if item.status in {"completed", "failed"}
            ]
            good = sum(item.status == "completed" for item in runtime_terminal)
            return (
                good / len(runtime_terminal) if runtime_terminal else None,
                len(runtime_terminal),
                good,
                len(runtime_terminal) - good,
                None,
                {"source": "serving_jobs"},
            )
        if sli.key == "migration.reliability":
            migration_rows = list(
                self.session.scalars(
                    select(MigrationPlan).where(
                        MigrationPlan.created_at >= start, MigrationPlan.created_at <= end
                    )
                )
            )
            migration_terminal = [
                item
                for item in migration_rows
                if item.state
                in {
                    "COMPLETED",
                    "ROLLED_BACK",
                    "CANCELLED",
                    "FAILED",
                    "MANUAL_INTERVENTION_REQUIRED",
                }
            ]
            bad = sum(
                item.state in {"FAILED", "MANUAL_INTERVENTION_REQUIRED"}
                for item in migration_terminal
            )
            return (
                (len(migration_terminal) - bad) / len(migration_terminal)
                if migration_terminal
                else None,
                len(migration_terminal),
                len(migration_terminal) - bad,
                bad,
                None,
                {"source": "migration_plans"},
            )
        return None, 0, 0, 0, None, {"source": "unavailable"}

    def evaluate_slos(self, observed_at: datetime | None = None) -> list[SLOEvaluationResponse]:
        now = observed_at or _now()
        policies = list(
            self.session.scalars(
                select(SLOPolicyRevision)
                .where(SLOPolicyRevision.active.is_(True), SLOPolicyRevision.effective_from <= now)
                .order_by(SLOPolicyRevision.key)
            )
        )
        results: list[SLOEvaluationResponse] = []
        for policy in policies:
            sli = self.session.get(ServiceLevelIndicator, policy.sli_definition_id)
            if not sli:
                continue
            start = now - timedelta(seconds=policy.rolling_window_seconds)
            observed, count, good, bad, freshness, evidence = self._measurement(
                sli,
                start,
                now,
                latency_threshold_ms=policy.threshold_ms,
            )
            if not sli.enabled:
                state = SLOState.DISABLED
            elif count < policy.minimum_sample_count or observed is None:
                state = SLOState.INSUFFICIENT_DATA
            elif (
                sli.key == "node.freshness"
                and freshness is not None
                and freshness > float(policy.threshold_ms or 90_000) / 1000
            ):
                state = SLOState.STALE
            elif sli.measurement == "LATENCY_P95":
                threshold = float(policy.threshold_ms or 0)
                state = (
                    SLOState.BREACHED
                    if observed > threshold
                    else (SLOState.AT_RISK if observed > threshold * 0.9 else SLOState.HEALTHY)
                )
            else:
                state = (
                    SLOState.HEALTHY
                    if observed >= policy.objective
                    else (
                        SLOState.AT_RISK
                        if observed >= max(0.0, policy.objective - (1 - policy.objective))
                        else SLOState.BREACHED
                    )
                )
            production = policy.environment == "PRODUCTION"
            allowed = (1 - policy.objective) * count if production else None
            remaining = max(0.0, float(allowed or 0) - bad) if production else None
            allowed_ratio = max(1e-12, 1 - policy.objective)
            long_burn = ((bad / count) / allowed_ratio) if production and count else None
            short_start = now - timedelta(seconds=min(300, policy.rolling_window_seconds))
            _, short_count, _, short_bad, _, _ = self._measurement(
                sli,
                short_start,
                now,
                latency_threshold_ms=policy.threshold_ms,
            )
            short_burn = (
                ((short_bad / short_count) / allowed_ratio) if production and short_count else None
            )
            row = SLOEvaluation(
                policy_id=policy.id,
                window_start=start,
                window_end=now,
                observed_value=observed,
                sample_count=count,
                good_count=good,
                bad_count=bad,
                state=state.value,
                freshness_seconds=freshness,
                allowed_bad=allowed,
                consumed_bad=bad if production else None,
                remaining_bad=remaining,
                short_burn_rate=short_burn,
                long_burn_rate=long_burn,
                evidence=evidence,
                observed_at=now,
            )
            self.session.add(row)
            self.session.flush()
            results.append(self._evaluation_response(row, policy, sli))
        self.session.commit()
        return results

    def evaluations(self, limit: int = 100) -> list[SLOEvaluationResponse]:
        rows = list(
            self.session.scalars(
                select(SLOEvaluation).order_by(SLOEvaluation.observed_at.desc()).limit(limit)
            )
        )
        policies = (
            {
                item.id: item
                for item in self.session.scalars(
                    select(SLOPolicyRevision).where(
                        SLOPolicyRevision.id.in_([row.policy_id for row in rows])
                    )
                )
            }
            if rows
            else {}
        )
        slis = (
            {
                item.id: item
                for item in self.session.scalars(
                    select(ServiceLevelIndicator).where(
                        ServiceLevelIndicator.id.in_(
                            [item.sli_definition_id for item in policies.values()]
                        )
                    )
                )
            }
            if policies
            else {}
        )
        return [
            self._evaluation_response(
                row, policies[row.policy_id], slis[policies[row.policy_id].sli_definition_id]
            )
            for row in rows
        ]

    @staticmethod
    def _evaluation_response(
        row: SLOEvaluation, policy: SLOPolicyRevision, sli: ServiceLevelIndicator
    ) -> SLOEvaluationResponse:
        return SLOEvaluationResponse(
            id=row.id,
            policy_id=policy.id,
            policy_key=policy.key,
            policy_revision=policy.revision,
            sli_key=sli.key,
            environment=policy.environment,
            objective=policy.objective,
            observed_value=row.observed_value,
            threshold_ms=policy.threshold_ms,
            sample_count=row.sample_count,
            good_count=row.good_count,
            bad_count=row.bad_count,
            state=SLOState(row.state),
            window_start=row.window_start,
            window_end=row.window_end,
            observed_at=row.observed_at,
            freshness_seconds=row.freshness_seconds,
            allowed_bad=row.allowed_bad,
            consumed_bad=row.consumed_bad,
            remaining_bad=row.remaining_bad,
            short_burn_rate=row.short_burn_rate,
            long_burn_rate=row.long_burn_rate,
            evidence=row.evidence,
        )

    def collect_capacity(
        self, observed_at: datetime | None = None
    ) -> list[CapacitySnapshotResponse]:
        now = observed_at or _now()
        snapshots: list[CapacitySnapshotResponse] = []
        for node in self.session.scalars(
            select(ComputeNode)
            .where(ComputeNode.enabled.is_(True))
            .order_by(ComputeNode.display_name)
        ):
            host = self.session.scalar(
                select(HostTelemetryLatest).where(HostTelemetryLatest.compute_node_id == node.id)
            )
            storage = self.session.scalar(
                select(StorageVolumeState)
                .where(StorageVolumeState.compute_node_id == node.id)
                .order_by(StorageVolumeState.observed_at.desc())
                .limit(1)
            )
            accelerators = list(
                self.session.scalars(
                    select(Accelerator).where(
                        Accelerator.compute_node_id == node.id, Accelerator.status == "active"
                    )
                )
            )
            accelerator_options: list[Accelerator | None] = (
                list(accelerators) if accelerators else [None]
            )
            for accelerator in accelerator_options:
                telemetry = (
                    self.session.scalar(
                        select(AcceleratorTelemetryLatest).where(
                            AcceleratorTelemetryLatest.accelerator_id == accelerator.id
                        )
                    )
                    if accelerator
                    else None
                )
                observed = (
                    int(telemetry.used_vram_bytes)
                    if telemetry and telemetry.used_vram_bytes is not None
                    else None
                )
                resident = (
                    int(
                        self.session.scalar(
                            select(
                                func.coalesce(
                                    func.sum(ResidencyAllocation.measured_resident_vram_bytes), 0
                                )
                            ).where(ResidencyAllocation.accelerator_id == accelerator.id)
                        )
                        or 0
                    )
                    if accelerator
                    else None
                )
                leased = (
                    int(
                        self.session.scalar(
                            select(
                                func.coalesce(
                                    func.sum(
                                        ServingGpuLease.reserved_vram_bytes
                                        - ServingGpuLease.materialized_vram_bytes
                                    ),
                                    0,
                                )
                            ).where(
                                ServingGpuLease.accelerator_id == accelerator.id,
                                ServingGpuLease.state.in_(["pending", "granted", "active"]),
                            )
                        )
                        or 0
                    )
                    if accelerator
                    else None
                )
                external = max(0, observed - int(resident or 0)) if observed is not None else None
                total = accelerator.total_vram_bytes if accelerator else None
                reserve = self.settings.scheduler_safety_reserve_bytes if accelerator else None
                schedulable = (
                    max(
                        0,
                        int(total or 0) - int(observed or 0) - int(leased or 0) - int(reserve or 0),
                    )
                    if total is not None and observed is not None
                    else None
                )
                pressure_row = (
                    self.session.scalar(
                        select(SchedulerAcceleratorState).where(
                            SchedulerAcceleratorState.accelerator_id == accelerator.id
                        )
                    )
                    if accelerator
                    else None
                )
                source_at = (
                    telemetry.received_at or telemetry.observed_at
                    if telemetry
                    else (node.last_telemetry_received_at or node.last_heartbeat_at or now)
                )
                freshness = max(0.0, (now - _aware(source_at)).total_seconds())
                availability = (
                    "KNOWN"
                    if (accelerator is None or observed is not None)
                    and freshness <= self.settings.scheduler_telemetry_stale_seconds
                    else (
                        "STALE"
                        if freshness > self.settings.scheduler_telemetry_stale_seconds
                        else "UNAVAILABLE"
                    )
                )
                row = CapacitySnapshot(
                    observed_at=_aware(telemetry.observed_at) if telemetry else now,
                    received_at=now,
                    node_id=node.id,
                    node_name=node.display_name or node.hostname,
                    accelerator_id=accelerator.id if accelerator else None,
                    gpu_total_bytes=total,
                    gpu_observed_bytes=observed,
                    gpu_external_bytes=external,
                    gpu_managed_resident_bytes=resident,
                    gpu_leased_bytes=leased,
                    gpu_reserve_bytes=reserve,
                    gpu_schedulable_bytes=schedulable,
                    pressure_state=pressure_row.pressure_state if pressure_row else "UNKNOWN",
                    system_ram_total_bytes=node.total_ram_bytes,
                    system_ram_available_bytes=host.available_ram_bytes if host else None,
                    storage_total_bytes=storage.total_bytes if storage else None,
                    storage_free_bytes=storage.free_bytes if storage else None,
                    availability=availability,
                    freshness_seconds=freshness,
                )
                duplicate = self.session.scalar(
                    select(CapacitySnapshot.id).where(
                        CapacitySnapshot.node_id == row.node_id,
                        CapacitySnapshot.accelerator_id == row.accelerator_id,
                        CapacitySnapshot.observed_at == row.observed_at,
                    )
                )
                if not duplicate:
                    self.session.add(row)
                    self.session.flush()
                    snapshots.append(CapacitySnapshotResponse.model_validate(row))
        self.session.commit()
        return snapshots

    def capacity(self, limit: int = 500) -> list[CapacitySnapshotResponse]:
        return [
            CapacitySnapshotResponse.model_validate(item)
            for item in self.session.scalars(
                select(CapacitySnapshot).order_by(CapacitySnapshot.observed_at.desc()).limit(limit)
            )
        ]

    def active_scheduler_leases(
        self,
        *,
        limit: int = 100,
        sort_by: Literal["expires_at", "created_at", "priority"] = "expires_at",
        order: Literal["asc", "desc"] = "asc",
        observed_at: datetime | None = None,
    ) -> ActiveSchedulerLeaseInventoryResponse:
        """Read current, unexpired scheduler leases without touching reconciliation state."""

        now = observed_at or _now()
        sort_column = {
            "expires_at": ServingGpuLease.expires_at,
            "created_at": ServingGpuLease.created_at,
            "priority": ServingGpuLease.priority,
        }[sort_by]
        primary_order = sort_column.asc() if order == "asc" else sort_column.desc()
        rows = self.session.execute(
            select(
                ServingGpuLease,
                Accelerator.compute_node_id,
                GatewayRequest.status,
                GatewayRequest.capability_deployment_id,
                GatewayRequest.compute_node_id,
                ProjectBinding.project_id,
            )
            .outerjoin(Accelerator, Accelerator.id == ServingGpuLease.accelerator_id)
            .outerjoin(GatewayRequest, GatewayRequest.request_id == ServingGpuLease.request_id)
            .outerjoin(ServiceClient, ServiceClient.id == GatewayRequest.service_client_id)
            .outerjoin(ProjectBinding, ProjectBinding.id == ServiceClient.project_binding_id)
            .where(
                ServingGpuLease.state.in_(("pending", "granted", "active", "releasing")),
                ServingGpuLease.expires_at > now,
            )
            .order_by(primary_order, ServingGpuLease.id.asc())
            .limit(limit + 1)
        ).all()
        truncated = len(rows) > limit
        selected = rows[:limit]
        lease_states: dict[str, Literal["PENDING", "GRANTED", "ACTIVE", "RELEASING"]] = {
            "pending": "PENDING",
            "granted": "GRANTED",
            "active": "ACTIVE",
            "releasing": "RELEASING",
        }
        lease_types: dict[
            str, Literal["RESIDENCY_RESERVATION", "REQUEST_EXECUTION", "LOAD_TRANSITION"]
        ] = {
            "residency_reservation": "RESIDENCY_RESERVATION",
            "request_execution": "REQUEST_EXECUTION",
            "load_transition": "LOAD_TRANSITION",
        }
        known_priorities = {
            "production",
            "interactive",
            "background",
            "benchmark",
            "lab",
            "maintenance",
        }
        def linked_workload_status(
            lease: ServingGpuLease,
            request_status: str | None,
            request_deployment_id: uuid.UUID | None,
            request_node_id: uuid.UUID | None,
            node_id: uuid.UUID | None,
        ) -> Literal["QUEUED", "RUNNING", "UNKNOWN"]:
            if (
                request_status is None
                or request_deployment_id != lease.capability_deployment_id
                or request_node_id is None
                or request_node_id != node_id
                or node_id is None
            ):
                return "UNKNOWN"
            status = request_status.casefold()
            if status == "queued" and lease.state in {"pending", "granted"}:
                return "QUEUED"
            if status == "running" and lease.state == "active":
                return "RUNNING"
            return "UNKNOWN"

        inventory = [
            ActiveSchedulerLeaseResponse(
                lease_id=lease.id,
                project_id=project_id,
                node_id=node_id,
                accelerator_id=lease.accelerator_id,
                deployment_id=lease.capability_deployment_id,
                lease_state=lease_states[lease.state],
                workload_status=linked_workload_status(
                    lease,
                    request_status,
                    request_deployment_id,
                    request_node_id,
                    node_id,
                ),
                priority=(
                    lease.priority.upper()
                    if lease.priority in known_priorities
                    else "UNKNOWN"
                ),
                lease_type=lease_types.get(lease.lease_type, "UNKNOWN"),
                reserved_vram_bytes=lease.reserved_vram_bytes,
                materialized_vram_bytes=lease.materialized_vram_bytes,
                created_at=_aware(lease.created_at),
                acquired_at=_aware(lease.acquired_at) if lease.acquired_at else None,
                heartbeat_at=_aware(lease.heartbeat_at) if lease.heartbeat_at else None,
                expires_at=_aware(lease.expires_at),
            )
            for (
                lease,
                node_id,
                request_status,
                request_deployment_id,
                request_node_id,
                project_id,
            ) in selected
        ]
        return ActiveSchedulerLeaseInventoryResponse(
            observed_at=now,
            completeness="TRUNCATED" if truncated else "COMPLETE",
            limit=limit,
            returned_count=len(inventory),
            leases=inventory,
        )

    def capacity_trend(self, node_id: uuid.UUID, hours: int = 24) -> TrendResponse:
        start = _now() - timedelta(hours=hours)
        rows = list(
            self.session.scalars(
                select(CapacitySnapshot)
                .where(CapacitySnapshot.node_id == node_id, CapacitySnapshot.observed_at >= start)
                .order_by(CapacitySnapshot.observed_at)
            )
        )
        if not rows:
            return TrendResponse(
                subject=str(node_id),
                sample_count=0,
                period_start=None,
                period_end=None,
                status="INSUFFICIENT_DATA",
                metrics={},
                forecast={"status": "INSUFFICIENT_DATA"},
            )
        gpu = [
            float(item.gpu_schedulable_bytes)
            for item in rows
            if item.gpu_schedulable_bytes is not None
        ]
        external = [
            float(item.gpu_external_bytes) for item in rows if item.gpu_external_bytes is not None
        ]
        storage = [
            float(item.storage_free_bytes) for item in rows if item.storage_free_bytes is not None
        ]
        status: Literal["AVAILABLE", "INSUFFICIENT_DATA", "STALE"] = (
            "STALE"
            if rows[-1].availability == "STALE"
            else ("AVAILABLE" if len(rows) >= 3 else "INSUFFICIENT_DATA")
        )
        forecast: dict[str, Any] = {"status": "INSUFFICIENT_DATA"}
        span = _aware(rows[-1].observed_at) - _aware(rows[0].observed_at)
        if len(storage) >= self.MIN_FORECAST_SAMPLES and span >= self.MIN_FORECAST_SPAN:
            change_per_day = (storage[-1] - storage[0]) / max(span.total_seconds() / 86_400, 1e-9)
            forecast = {
                "status": "AVAILABLE",
                "storage_change_bytes_per_day": change_per_day,
                "days_to_reserve": (storage[-1] / -change_per_day) if change_per_day < 0 else None,
            }
        pressure_count = sum(item.pressure_state in {"HIGH", "CRITICAL"} for item in rows)
        return TrendResponse(
            subject=str(node_id),
            sample_count=len(rows),
            period_start=rows[0].observed_at,
            period_end=rows[-1].observed_at,
            status=status,
            metrics={
                "gpu_schedulable_min": min(gpu) if gpu else None,
                "gpu_schedulable_max": max(gpu) if gpu else None,
                "gpu_schedulable_average": mean(gpu) if gpu else None,
                "gpu_schedulable_p50": median(gpu) if gpu else None,
                "gpu_schedulable_p95": _percentile(gpu, 0.95),
                "external_gpu_min": min(external) if external else None,
                "external_gpu_max": max(external) if external else None,
                "storage_free_min": min(storage) if storage else None,
                "storage_free_max": max(storage) if storage else None,
                "pressure_samples": pressure_count,
            },
            forecast=forecast,
        )

    def _signals(self, rule: AlertRuleRevision, now: datetime) -> list[dict[str, Any]]:
        if rule.signal == "node_liveness":
            statement = select(ComputeNode).where(
                ComputeNode.enabled.is_(True), ComputeNode.decommissioned_at.is_(None)
            )
            if rule.condition.get("production_only", True):
                statement = statement.where(ComputeNode.production_eligible.is_(True))
            return [
                {
                    "subject_type": "node",
                    "subject_ref": str(item.id),
                    "bad": item.liveness_state != "online",
                    "summary": f"{item.display_name or item.hostname} is {item.liveness_state}",
                    "details": {
                        "node_name": item.display_name or item.hostname,
                        "liveness": item.liveness_state,
                        "last_heartbeat_at": item.last_heartbeat_at.isoformat()
                        if item.last_heartbeat_at
                        else None,
                    },
                    "source": "node_agent",
                }
                for item in self.session.scalars(statement)
            ]
        if rule.signal == "gpu_pressure":
            states = set(rule.condition.get("states", ["HIGH", "CRITICAL"]))
            return [
                {
                    "subject_type": "accelerator",
                    "subject_ref": str(item.accelerator_id),
                    "bad": item.pressure_state in states,
                    "summary": f"GPU pressure is {item.pressure_state}",
                    "details": {
                        "pressure_state": item.pressure_state,
                        "observed_at": item.last_observed_at.isoformat(),
                    },
                    "source": "nvml_scheduler",
                }
                for item in self.session.scalars(select(SchedulerAcceleratorState))
            ]
        if rule.signal == "storage_headroom":
            minimum = int(rule.condition.get("minimum_usable_bytes", 0))
            result = []
            for item in self.session.scalars(
                select(StorageRoot).where(StorageRoot.deprecated_at.is_(None))
            ):
                reserve = max(
                    item.reserve_bytes, int((item.capacity_bytes or 0) * item.reserve_percent / 100)
                )
                usable = (
                    max(0, int(item.free_bytes or 0) - reserve)
                    if item.free_bytes is not None
                    else None
                )
                result.append(
                    {
                        "subject_type": "storage_root",
                        "subject_ref": str(item.id),
                        "bad": usable is None or usable < minimum,
                        "summary": f"Storage headroom for {item.name} is low or unknown",
                        "details": {
                            "usable_bytes": usable,
                            "reserve_bytes": reserve,
                            "status": item.status,
                        },
                        "source": "storage_registry",
                    }
                )
            return result
        if rule.signal == "gateway_error_ratio":
            start = now - timedelta(seconds=300)
            gateway_rows = list(
                self.session.scalars(
                    select(GatewayRequest).where(GatewayRequest.created_at >= start)
                )
            )
            errors = sum(item.status == "failed" for item in gateway_rows)
            ratio = errors / len(gateway_rows) if gateway_rows else 0.0
            minimum = int(rule.condition.get("minimum_samples", 20))
            return [
                {
                    "subject_type": "service",
                    "subject_ref": "gateway",
                    "bad": len(gateway_rows) >= minimum
                    and ratio > float(rule.condition.get("maximum_ratio", 0.01)),
                    "summary": "Gateway error ratio exceeds policy",
                    "details": {
                        "sample_count": len(gateway_rows),
                        "error_count": errors,
                        "error_ratio": ratio,
                    },
                    "source": "gateway_requests",
                }
            ]
        if rule.signal == "capability_health":
            capability_statement = (
                select(CapabilityDeployment, ComputeNode, Capability)
                .join(ComputeNode, ComputeNode.id == CapabilityDeployment.compute_node_id)
                .join(
                    CapabilityContract,
                    CapabilityContract.id == CapabilityDeployment.capability_contract_id,
                )
                .join(Capability, Capability.id == CapabilityContract.capability_id)
                .where(CapabilityDeployment.status == "stable")
            )
            if rule.condition.get("production_only", False):
                capability_statement = capability_statement.where(
                    CapabilityDeployment.production.is_(True)
                )
            elif rule.condition.get("lab_only", False):
                capability_statement = capability_statement.where(
                    CapabilityDeployment.production.is_(False)
                )
            capability_rows = self.session.execute(capability_statement).all()
            return [
                {
                    "subject_type": "capability",
                    "subject_ref": f"{capability.key}@1",
                    "bad": deployment.health_status in {"failed", "unavailable", "degraded"}
                    or node.liveness_state != "online",
                    "summary": f"Stable {capability.key} cannot serve",
                    "details": {
                        "health_status": deployment.health_status,
                        "node_id": str(node.id),
                        "node_liveness": node.liveness_state,
                    },
                    "source": "capability_deployment",
                }
                for deployment, node, capability in capability_rows
            ]
        if rule.signal == "runtime_crash_count":
            start = now - timedelta(seconds=int(rule.condition.get("window_seconds", 600)))
            runtime_rows = list(
                self.session.scalars(
                    select(ServingJob).where(
                        ServingJob.created_at >= start, ServingJob.status == "failed"
                    )
                )
            )
            crashes = sum(
                item.failure_code in {"RUNTIME_CRASH", "MODEL_LOAD_FAILED", "GPU_OOM"}
                for item in runtime_rows
            )
            return [
                {
                    "subject_type": "service",
                    "subject_ref": "runtime",
                    "bad": crashes > int(rule.condition.get("maximum_failures", 2)),
                    "summary": "Runtime failure threshold exceeded",
                    "details": {"crash_count": crashes},
                    "source": "serving_jobs",
                }
            ]
        if rule.signal == "queue_depth":
            depth = int(
                self.session.scalar(
                    select(func.count())
                    .select_from(ServingJob)
                    .where(ServingJob.status == "queued")
                )
                or 0
            )
            return [
                {
                    "subject_type": "service",
                    "subject_ref": "scheduler-queue",
                    "bad": depth > int(rule.condition.get("maximum_depth", 8)),
                    "summary": "Scheduler queue is saturated",
                    "details": {"queue_depth": depth},
                    "source": "serving_jobs",
                }
            ]
        if rule.signal == "migration_failure":
            migration_rows = list(
                self.session.scalars(
                    select(MigrationPlan).where(
                        MigrationPlan.state.in_(["FAILED", "MANUAL_INTERVENTION_REQUIRED"])
                    )
                )
            )
            return [
                {
                    "subject_type": "migration_plan",
                    "subject_ref": str(item.id),
                    "bad": True,
                    "summary": f"Migration requires attention: {item.state}",
                    "details": {"state": item.state, "failure_code": item.failure_code},
                    "source": "migration_engine",
                }
                for item in migration_rows
            ]
        if rule.signal == "rollback_failure":
            lifecycle = list(
                self.session.scalars(
                    select(LifecycleOperation).where(
                        LifecycleOperation.failure_code == "ROLLBACK_FAILED"
                    )
                )
            )
            migrations = list(
                self.session.scalars(
                    select(MigrationCutoverOperation).where(
                        MigrationCutoverOperation.failure_code == "ROLLBACK_FAILED"
                    )
                )
            )
            return [
                {
                    "subject_type": "lifecycle_operation",
                    "subject_ref": str(item.id),
                    "bad": True,
                    "summary": "Lifecycle rollback failed",
                    "details": {"failure_code": item.failure_code},
                    "source": "lifecycle",
                }
                for item in lifecycle
            ] + [
                {
                    "subject_type": "migration_operation",
                    "subject_ref": str(item.id),
                    "bad": True,
                    "summary": "Migration rollback failed",
                    "details": {"failure_code": item.failure_code},
                    "source": "migration_engine",
                }
                for item in migrations
            ]
        if rule.signal == "artifact_integrity":
            artifact_rows = list(
                self.session.scalars(
                    select(ModelArtifact).where(ModelArtifact.status.in_(["corrupt", "missing"]))
                )
            )
            return [
                {
                    "subject_type": "artifact",
                    "subject_ref": str(item.id),
                    "bad": True,
                    "summary": f"Artifact integrity is {item.status}",
                    "details": {"status": item.status, "security_status": item.security_status},
                    "source": "artifact_registry",
                }
                for item in artifact_rows
            ]
        if rule.signal == "capability_capacity":
            deployments = list(
                self.session.scalars(
                    select(CapabilityDeployment).where(
                        CapabilityDeployment.production.is_(True),
                        CapabilityDeployment.status == "stable",
                    )
                )
            )
            result = []
            for deployment in deployments:
                envelope = self.session.scalar(
                    select(CapabilityResourceEnvelope).where(
                        CapabilityResourceEnvelope.capability_deployment_id == deployment.id
                    )
                )
                snapshot = self.session.scalar(
                    select(CapacitySnapshot)
                    .where(CapacitySnapshot.node_id == deployment.compute_node_id)
                    .order_by(CapacitySnapshot.observed_at.desc())
                    .limit(1)
                )
                if not envelope or not snapshot:
                    continue
                available = int(snapshot.gpu_schedulable_bytes or 0) + int(
                    snapshot.gpu_managed_resident_bytes or 0
                )
                required = int(envelope.required_vram_bytes)
                result.append(
                    {
                        "subject_type": "capability_deployment",
                        "subject_ref": str(deployment.id),
                        "bad": snapshot.availability == "KNOWN" and required > available,
                        "summary": "Production capability envelope exceeds observed headroom",
                        "details": {
                            "required_vram_bytes": required,
                            "available_vram_bytes": available,
                            "capacity_availability": snapshot.availability,
                            "node_id": str(deployment.compute_node_id),
                        },
                        "source": "resource_envelope_capacity",
                    }
                )
            return result
        if rule.signal == "backup_freshness":
            threshold = int(
                rule.condition.get("maximum_age_seconds", self.settings.backup_stale_after_seconds)
            )
            latest = self.session.scalar(
                select(BackupSet)
                .where(BackupSet.state == "VERIFIED")
                .order_by(BackupSet.verified_at.desc())
                .limit(1)
            )
            verified_at = _aware(latest.verified_at) if latest and latest.verified_at else None
            age = (now - verified_at).total_seconds() if verified_at else None
            return [
                {
                    "subject_type": "recovery",
                    "subject_ref": "control-plane.database",
                    "bad": age is None or age > threshold,
                    "summary": "No verified control-plane backup within the recovery policy window",
                    "details": {
                        "latest_verified_backup": latest.backup_id if latest else None,
                        "age_seconds": age,
                        "maximum_age_seconds": threshold,
                    },
                    "source": "recovery_backup_sets",
                }
            ]
        if rule.signal == "backup_failure":
            window = now - timedelta(seconds=int(rule.condition.get("window_seconds", 86_400)))
            failures = list(
                self.session.scalars(
                    select(BackupSet).where(
                        BackupSet.state == "FAILED", BackupSet.created_at >= window
                    )
                )
            )
            verification_failures = [
                item
                for item in failures
                if item.failure_code
                in {"HASH_MISMATCH", "MANIFEST_HASH_MISMATCH", "MANIFEST_INCOMPLETE"}
            ]
            wanted_verification = bool(rule.condition.get("verification_only", False))
            selected = verification_failures if wanted_verification else failures
            return [
                {
                    "subject_type": "recovery",
                    "subject_ref": "control-plane.database",
                    "bad": bool(selected),
                    "summary": "Control-plane backup verification failed"
                    if wanted_verification
                    else "Control-plane backup failed",
                    "details": {
                        "failure_count": len(selected),
                        "failure_codes": sorted(
                            {item.failure_code for item in selected if item.failure_code}
                        ),
                        "window_seconds": int(rule.condition.get("window_seconds", 86_400)),
                    },
                    "source": "recovery_backup_sets",
                }
            ]
        if rule.signal == "restore_failure":
            window = now - timedelta(seconds=int(rule.condition.get("window_seconds", 86_400)))
            failed = list(
                self.session.scalars(
                    select(RestoreOperation).where(
                        RestoreOperation.state.in_(("FAILED", "MANUAL_INTERVENTION_REQUIRED")),
                        RestoreOperation.started_at >= window,
                    )
                )
            )
            return [
                {
                    "subject_type": "recovery",
                    "subject_ref": "restore",
                    "bad": bool(failed),
                    "summary": "A restore operation failed or needs manual intervention",
                    "details": {
                        "failed_operations": len(failed),
                        "states": sorted({item.state for item in failed}),
                        "failure_codes": sorted(
                            {item.failure_code for item in failed if item.failure_code}
                        ),
                    },
                    "source": "recovery_restore_operations",
                }
            ]
        if rule.signal == "recovery_readiness":
            latest = self.session.scalar(
                select(BackupSet)
                .where(BackupSet.state == "VERIFIED")
                .order_by(BackupSet.verified_at.desc())
                .limit(1)
            )
            unprotected = [
                item.key
                for item in self.session.scalars(
                    select(RecoveryAssetRecord).where(
                        RecoveryAssetRecord.readiness == "UNPROTECTED"
                    )
                )
            ]
            authoritative_unprotected = latest is None and bool(
                self.session.scalar(
                    select(func.count())
                    .select_from(RecoveryAssetRecord)
                    .where(RecoveryAssetRecord.asset_class == "AUTHORITATIVE")
                )
            )
            return [
                {
                    "subject_type": "recovery",
                    "subject_ref": "readiness",
                    "bad": bool(unprotected) or authoritative_unprotected,
                    "summary": "Recovery readiness is degraded: authoritative state is unprotected",
                    "details": {
                        "unprotected_assets": unprotected,
                        "verified_backup_available": latest is not None,
                    },
                    "source": "recovery_asset_records",
                }
            ]
        return []

    def evaluate_alerts(self, observed_at: datetime | None = None) -> list[AlertResponse]:
        now = observed_at or _now()
        rules = list(
            self.session.scalars(
                select(AlertRuleRevision).where(AlertRuleRevision.active.is_(True))
            )
        )
        seen: set[tuple[uuid.UUID, str]] = set()
        for rule in rules:
            for signal in self._signals(rule, now):
                fingerprint = _hash(
                    {
                        "rule": rule.key,
                        "subject_type": signal["subject_type"],
                        "subject_ref": signal["subject_ref"],
                    }
                )
                seen.add((rule.id, fingerprint))
                alert = self.session.scalar(
                    select(OperationalAlert).where(OperationalAlert.fingerprint == fingerprint)
                )
                if signal["bad"]:
                    self._activate_alert(rule, alert, fingerprint, signal, now)
                elif alert and alert.state not in {
                    AlertState.RESOLVED.value,
                    AlertState.SUPPRESSED.value,
                }:
                    self._transition(
                        alert,
                        AlertState.RESOLVED,
                        "observability-engine",
                        "Recovery condition satisfied",
                        now,
                        signal["details"],
                    )
            active = list(
                self.session.scalars(
                    select(OperationalAlert).where(
                        OperationalAlert.rule_id == rule.id,
                        OperationalAlert.state.in_(
                            [
                                AlertState.PENDING.value,
                                AlertState.FIRING.value,
                                AlertState.ACKNOWLEDGED.value,
                            ]
                        ),
                    )
                )
            )
            for alert in active:
                if (rule.id, alert.fingerprint) not in seen:
                    self._transition(
                        alert,
                        AlertState.RESOLVED,
                        "observability-engine",
                        "Signal no longer present",
                        now,
                        {},
                    )
        self._resolve_incidents(now)
        self.session.commit()
        return self.alerts()

    def _activate_alert(
        self,
        rule: AlertRuleRevision,
        alert: OperationalAlert | None,
        fingerprint: str,
        signal: dict[str, Any],
        now: datetime,
    ) -> None:
        suppressed_until = self._suppressed_until(rule, signal, now)
        if alert is None:
            initial = (
                AlertState.SUPPRESSED
                if suppressed_until
                else (AlertState.FIRING if rule.pending_seconds == 0 else AlertState.PENDING)
            )
            alert = OperationalAlert(
                rule_id=rule.id,
                fingerprint=fingerprint,
                alert_type=rule.alert_type,
                severity=rule.severity,
                state=initial.value,
                source=signal["source"],
                subject_type=signal["subject_type"],
                subject_ref=signal["subject_ref"],
                summary=signal["summary"],
                details=signal["details"],
                first_seen_at=now,
                last_seen_at=now,
                firing_at=now if initial is AlertState.FIRING else None,
                suppressed_until=suppressed_until,
                occurrence_count=1,
            )
            self.session.add(alert)
            self.session.flush()
            event = AlertHistoryEvent(
                alert_id=alert.id,
                from_state=None,
                to_state=initial.value,
                actor="observability-engine",
                reason="Signal condition detected",
                evidence=signal["details"],
                occurred_at=now,
            )
            self.session.add(event)
            self.session.flush()
            if initial is AlertState.FIRING:
                enqueue_alert_transition(self.session, self.settings, alert, event)
                self._correlate_incident(alert, signal, now)
            return
        alert.last_seen_at = now
        alert.details = signal["details"]
        alert.summary = signal["summary"]
        alert.occurrence_count += 1
        if suppressed_until:
            alert.suppressed_until = suppressed_until
            if alert.state != AlertState.SUPPRESSED.value:
                self._transition(
                    alert,
                    AlertState.SUPPRESSED,
                    "observability-engine",
                    "Matching maintenance window",
                    now,
                    signal["details"],
                )
        elif alert.state == AlertState.SUPPRESSED.value and (
            not alert.suppressed_until or _aware(alert.suppressed_until) <= now
        ):
            self._transition(
                alert,
                AlertState.PENDING,
                "observability-engine",
                "Maintenance window ended while signal remains",
                now,
                signal["details"],
            )
        elif alert.state == AlertState.RESOLVED.value and (
            not alert.cooldown_until or _aware(alert.cooldown_until) <= now
        ):
            alert.first_seen_at = now
            alert.firing_at = None
            alert.resolved_at = None
            self._transition(
                alert,
                AlertState.FIRING if rule.pending_seconds == 0 else AlertState.PENDING,
                "observability-engine",
                "Signal recurred after recovery",
                now,
                signal["details"],
            )
        elif (
            alert.state == AlertState.PENDING.value
            and (now - _aware(alert.first_seen_at)).total_seconds() >= rule.pending_seconds
        ):
            self._transition(
                alert,
                AlertState.FIRING,
                "observability-engine",
                "Pending duration satisfied",
                now,
                signal["details"],
            )
            self._correlate_incident(alert, signal, now)

    def _transition(
        self,
        alert: OperationalAlert,
        state: AlertState,
        actor: str,
        reason: str,
        now: datetime,
        evidence: dict[str, Any],
    ) -> None:
        previous = alert.state
        alert.state = state.value
        if state is AlertState.FIRING:
            alert.firing_at = now
        if state is AlertState.RESOLVED:
            alert.resolved_at = now
            rule = self.session.get(AlertRuleRevision, alert.rule_id)
            alert.cooldown_until = now + timedelta(seconds=rule.cooldown_seconds if rule else 0)
        event = AlertHistoryEvent(
            alert_id=alert.id,
            from_state=previous,
            to_state=state.value,
            actor=actor,
            reason=reason,
            evidence=evidence,
            occurred_at=now,
        )
        self.session.add(event)
        if state in {AlertState.FIRING, AlertState.RESOLVED}:
            self.session.flush()
            enqueue_alert_transition(self.session, self.settings, alert, event)

    def _suppressed_until(
        self, rule: AlertRuleRevision, signal: dict[str, Any], now: datetime
    ) -> datetime | None:
        windows = self.session.scalars(
            select(MaintenanceWindow).where(
                MaintenanceWindow.active.is_(True),
                MaintenanceWindow.starts_at <= now,
                MaintenanceWindow.ends_at > now,
            )
        )
        for window in windows:
            matcher = window.matcher
            if all(
                str(
                    {
                        "alert_type": rule.alert_type,
                        "rule_key": rule.key,
                        "subject_ref": signal["subject_ref"],
                    }.get(key)
                )
                == value
                for key, value in matcher.items()
            ):
                return window.ends_at
        return None

    def _correlate_incident(
        self, alert: OperationalAlert, signal: dict[str, Any], now: datetime
    ) -> None:
        root_type, root_ref, relation = alert.subject_type, alert.subject_ref, "UNKNOWN"
        if alert.alert_type == "NODE_OFFLINE":
            relation = "LIKELY_ROOT"
        elif alert.alert_type == "CAPABILITY_UNAVAILABLE" and signal["details"].get("node_id"):
            root_type, root_ref, relation = "node", str(signal["details"]["node_id"]), "DOWNSTREAM"
        else:
            return
        fingerprint = _hash({"root_type": root_type, "root_ref": root_ref})
        incident = self.session.scalar(
            select(OperationalIncident).where(OperationalIncident.fingerprint == fingerprint)
        )
        if not incident:
            incident = OperationalIncident(
                fingerprint=fingerprint,
                title=f"Operational degradation on {root_type} {root_ref}",
                state="OPEN",
                severity=alert.severity,
                root_subject_type=root_type,
                root_subject_ref=root_ref,
                correlation=relation,
                first_seen_at=now,
                last_seen_at=now,
            )
            self.session.add(incident)
            self.session.flush()
        incident.last_seen_at = now
        alert.incident_id = incident.id
        self.session.add(
            IncidentTimelineEvent(
                incident_id=incident.id,
                alert_id=alert.id,
                event_type="ALERT_FIRING",
                relation=relation,
                summary=alert.summary,
                occurred_at=now,
            )
        )

    def _resolve_incidents(self, now: datetime) -> None:
        for incident in self.session.scalars(
            select(OperationalIncident).where(OperationalIncident.state == "OPEN")
        ):
            active = int(
                self.session.scalar(
                    select(func.count())
                    .select_from(OperationalAlert)
                    .where(
                        OperationalAlert.incident_id == incident.id,
                        OperationalAlert.state.in_(
                            [
                                AlertState.PENDING.value,
                                AlertState.FIRING.value,
                                AlertState.ACKNOWLEDGED.value,
                            ]
                        ),
                    )
                )
                or 0
            )
            if active == 0:
                incident.state = "RESOLVED"
                incident.resolved_at = now
                incident.last_seen_at = now
                self.session.add(
                    IncidentTimelineEvent(
                        incident_id=incident.id,
                        event_type="INCIDENT_RESOLVED",
                        relation="RELATED",
                        summary="All grouped alerts recovered",
                        occurred_at=now,
                    )
                )

    def alerts(self, limit: int = 200) -> list[AlertResponse]:
        return [
            AlertResponse.model_validate(item)
            for item in self.session.scalars(
                select(OperationalAlert).order_by(OperationalAlert.last_seen_at.desc()).limit(limit)
            )
        ]

    def acknowledge(self, alert_id: uuid.UUID, action: AlertAction) -> AlertResponse:
        alert = self.session.get(OperationalAlert, alert_id)
        if not alert:
            raise ObservabilityError(404, "ALERT_NOT_FOUND", "Alert does not exist")
        if alert.state not in {AlertState.FIRING.value, AlertState.PENDING.value}:
            raise ObservabilityError(
                409, "ALERT_NOT_ACTIVE", "Only active alerts can be acknowledged"
            )
        now = _now()
        alert.acknowledged_at = now
        alert.acknowledged_by = action.actor
        alert.acknowledgement_reason = action.reason
        self._transition(alert, AlertState.ACKNOWLEDGED, action.actor, action.reason, now, {})
        self.audit.write(
            "ALERT_ACKNOWLEDGED",
            "operational_alert",
            str(alert.id),
            {"actor": action.actor, "reason": action.reason},
        )
        self.session.commit()
        return AlertResponse.model_validate(alert)

    def overview(self) -> OperationsOverview:
        active = [
            item
            for item in self.alerts()
            if item.state in {AlertState.PENDING, AlertState.FIRING, AlertState.ACKNOWLEDGED}
        ]
        latest_rows = list(
            self.session.scalars(
                select(SLOEvaluation).order_by(SLOEvaluation.observed_at.desc()).limit(100)
            )
        )
        latest_by_policy: dict[uuid.UUID, SLOEvaluation] = {}
        for evaluation_row in latest_rows:
            latest_by_policy.setdefault(evaluation_row.policy_id, evaluation_row)
        evaluations = self.evaluations(100)
        latest_evals = [
            item
            for item in evaluations
            if latest_by_policy.get(item.policy_id)
            and item.id == latest_by_policy[item.policy_id].id
        ]
        latest_capacity_rows = list(
            self.session.scalars(
                select(CapacitySnapshot).order_by(CapacitySnapshot.observed_at.desc()).limit(50)
            )
        )
        latest_capacity: dict[tuple[uuid.UUID, uuid.UUID | None], CapacitySnapshot] = {}
        for capacity_row in latest_capacity_rows:
            latest_capacity.setdefault(
                (capacity_row.node_id, capacity_row.accelerator_id), capacity_row
            )
        capability_health: list[dict[str, Any]] = []
        deployment_rows = self.session.execute(
            select(CapabilityDeployment, Capability)
            .join(
                CapabilityContract,
                CapabilityContract.id == CapabilityDeployment.capability_contract_id,
            )
            .join(Capability, Capability.id == CapabilityContract.capability_id)
        ).all()
        for deployment, capability in deployment_rows:
            requests = list(
                self.session.scalars(
                    select(GatewayRequest).where(
                        GatewayRequest.capability_deployment_id == deployment.id
                    )
                )
            )
            completed = [item for item in requests if item.status == "completed"]
            latencies = [
                float(item.total_latency_ms)
                for item in completed
                if item.total_latency_ms is not None
            ]
            queued = int(
                self.session.scalar(
                    select(func.count())
                    .select_from(ServingJob)
                    .where(
                        ServingJob.capability_deployment_id == deployment.id,
                        ServingJob.status == "queued",
                    )
                )
                or 0
            )
            resident = int(
                self.session.scalar(
                    select(
                        func.coalesce(func.sum(ResidencyAllocation.measured_resident_vram_bytes), 0)
                    ).where(ResidencyAllocation.capability_deployment_id == deployment.id)
                )
                or 0
            )
            capability_health.append(
                {
                    "capability": capability.key,
                    "environment": "PRODUCTION" if deployment.production else "LAB",
                    "health": deployment.health_status,
                    "node_id": str(deployment.compute_node_id),
                    "request_count": len(requests),
                    "error_count": len(requests) - len(completed),
                    "latency_p95_ms": _percentile(latencies, 0.95),
                    "queue_depth": queued,
                    "resident_vram_bytes": resident,
                }
            )
        project_health: list[dict[str, Any]] = []
        integration_rows = self.session.execute(
            select(ServiceClient, ProjectBinding, Project, Capability)
            .join(ProjectBinding, ProjectBinding.id == ServiceClient.project_binding_id)
            .join(Project, Project.id == ProjectBinding.project_id)
            .join(
                CapabilityContract,
                CapabilityContract.id == ProjectBinding.capability_contract_id,
            )
            .join(Capability, Capability.id == CapabilityContract.capability_id)
        ).all()
        for client, binding, project, capability in integration_rows:
            requests = list(
                self.session.scalars(
                    select(GatewayRequest).where(GatewayRequest.service_client_id == client.id)
                )
            )
            successful = sum(item.status == "completed" for item in requests)
            project_health.append(
                {
                    "project": project.key,
                    "capability": capability.key,
                    "environment": client.integration_environment or binding.channel,
                    "state": "ACTIVE" if client.status == "active" else client.status.upper(),
                    "request_count": len(requests),
                    "error_count": len(requests) - successful,
                    "last_used_at": client.last_used_at.isoformat()
                    if client.last_used_at
                    else None,
                }
            )
        recent_failures = [
            {
                "type": "migration",
                "id": str(item.id),
                "state": item.state,
                "code": item.failure_code,
            }
            for item in self.session.scalars(
                select(MigrationPlan)
                .where(MigrationPlan.state.in_(["FAILED", "MANUAL_INTERVENTION_REQUIRED"]))
                .limit(10)
            )
        ]
        persistence_degraded = any(
            value >= 1 for _, value in metrics.samples("modelforge_observability_degraded")
        )
        status: Literal["HEALTHY", "DEGRADED", "OBSERVABILITY_DEGRADED"]
        if persistence_degraded:
            status = "OBSERVABILITY_DEGRADED"
        elif any(item.severity == AlertSeverity.CRITICAL.value for item in active):
            status = "DEGRADED"
        else:
            status = "HEALTHY"
        return OperationsOverview(
            status=status,
            observed_at=_now(),
            active_alerts=active,
            slo_evaluations=latest_evals,
            capacity=[
                CapacitySnapshotResponse.model_validate(item) for item in latest_capacity.values()
            ],
            capability_health=capability_health,
            project_health=project_health,
            recent_failures=recent_failures,
            history_available=bool(latest_capacity_rows or latest_rows),
        )

    def apply_retention(self, observed_at: datetime | None = None) -> dict[str, int]:
        now = observed_at or _now()
        raw_cutoff = now - timedelta(days=self.RAW_RETENTION_DAYS)
        old = list(
            self.session.scalars(
                select(CapacitySnapshot)
                .where(CapacitySnapshot.observed_at < raw_cutoff)
                .order_by(CapacitySnapshot.observed_at)
            )
        )
        grouped: dict[tuple[uuid.UUID, uuid.UUID | None, datetime], list[CapacitySnapshot]] = (
            defaultdict(list)
        )
        for item in old:
            observed = _aware(item.observed_at)
            bucket = observed.replace(minute=0, second=0, microsecond=0)
            grouped[(item.node_id, item.accelerator_id, bucket)].append(item)
        aggregates = 0
        for (node_id, accelerator_id, bucket), rows in grouped.items():
            if self.session.scalar(
                select(CapacityAggregate.id).where(
                    CapacityAggregate.node_id == node_id,
                    CapacityAggregate.accelerator_id == accelerator_id,
                    CapacityAggregate.bucket_start == bucket,
                )
            ):
                continue
            values = [
                item.gpu_schedulable_bytes
                for item in rows
                if item.gpu_schedulable_bytes is not None
            ]
            self.session.add(
                CapacityAggregate(
                    node_id=node_id,
                    accelerator_id=accelerator_id,
                    bucket_start=bucket,
                    bucket_seconds=3600,
                    sample_count=len(rows),
                    metrics={
                        "gpu_schedulable_min": min(values) if values else None,
                        "gpu_schedulable_max": max(values) if values else None,
                        "gpu_schedulable_average": mean(values) if values else None,
                        "storage_free_min": min(
                            (
                                item.storage_free_bytes
                                for item in rows
                                if item.storage_free_bytes is not None
                            ),
                            default=None,
                        ),
                    },
                )
            )
            aggregates += 1
        deleted_raw = (
            rows_affected(
                self.session.execute(
                    delete(CapacitySnapshot)
                    .where(CapacitySnapshot.observed_at < raw_cutoff)
                    .execution_options(synchronize_session=False)
                )
            )
            or 0
        )
        deleted_aggregates = (
            rows_affected(
                self.session.execute(
                    delete(CapacityAggregate)
                    .where(
                        CapacityAggregate.bucket_start
                        < now - timedelta(days=self.AGGREGATE_RETENTION_DAYS)
                    )
                    .execution_options(synchronize_session=False)
                )
            )
            or 0
        )
        self.session.commit()
        return {
            "aggregates_created": aggregates,
            "raw_deleted": deleted_raw,
            "aggregates_deleted": deleted_aggregates,
        }

    def prometheus(self) -> str:
        lines = [metrics.render().rstrip()]
        lines.extend(
            (
                "# HELP modelforge_gateway_requests_total Persisted capability request outcomes",
                "# TYPE modelforge_gateway_requests_total counter",
            )
        )
        gateway_rows = list(self.session.scalars(select(GatewayRequest)))
        gateway_counts: dict[tuple[str, str, str], int] = defaultdict(int)
        gateway_latencies: dict[str, list[float]] = defaultdict(list)
        gateway_queue: dict[str, list[float]] = defaultdict(list)
        for request in gateway_rows:
            gateway_counts[(request.capability_key, request.status, request.priority)] += 1
            if request.total_latency_ms is not None:
                gateway_latencies[request.capability_key].append(
                    float(request.total_latency_ms) / 1000
                )
            if request.queue_time_ms is not None:
                gateway_queue[request.capability_key].append(float(request.queue_time_ms) / 1000)
        for (capability, request_status, priority), count in sorted(gateway_counts.items()):
            lines.append(
                _metric_line(
                    "modelforge_gateway_requests_total",
                    count,
                    capability=capability,
                    status=request_status,
                    priority=priority,
                )
            )
        latency_buckets = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
        for family, help_text, values_by_capability in (
            (
                "modelforge_gateway_request_duration_seconds",
                "Persisted end-to-end gateway request latency",
                gateway_latencies,
            ),
            (
                "modelforge_gateway_queue_duration_seconds",
                "Persisted gateway queue latency",
                gateway_queue,
            ),
        ):
            lines.extend((f"# HELP {family} {help_text}", f"# TYPE {family} histogram"))
            for capability, values in sorted(values_by_capability.items()):
                for upper in latency_buckets:
                    lines.append(
                        _metric_line(
                            f"{family}_bucket",
                            sum(value <= upper for value in values),
                            capability=capability,
                            le=upper,
                        )
                    )
                lines.append(
                    _metric_line(
                        f"{family}_bucket",
                        len(values),
                        capability=capability,
                        le="+Inf",
                    )
                )
                lines.append(_metric_line(f"{family}_count", len(values), capability=capability))
                lines.append(_metric_line(f"{family}_sum", sum(values), capability=capability))

        lines.extend(
            (
                "# HELP modelforge_scheduler_decisions_total Persisted scheduler verdicts",
                "# TYPE modelforge_scheduler_decisions_total counter",
            )
        )
        decision_counts: dict[str, int] = defaultdict(int)
        for placement in self.session.scalars(select(PlacementPlanRecord)):
            decision_counts[placement.verdict] += 1
        for verdict, count in sorted(decision_counts.items()):
            lines.append(
                _metric_line("modelforge_scheduler_decisions_total", count, verdict=verdict)
            )
        queue_depth = int(
            self.session.scalar(
                select(func.count()).select_from(ServingJob).where(ServingJob.status == "queued")
            )
            or 0
        )
        lines.extend(
            (
                "# HELP modelforge_scheduler_queue_depth Current persisted serving queue depth",
                "# TYPE modelforge_scheduler_queue_depth gauge",
                _metric_line("modelforge_scheduler_queue_depth", queue_depth),
                "# HELP modelforge_runtime_operations_total Persisted runtime operation outcomes",
                "# TYPE modelforge_runtime_operations_total counter",
            )
        )
        runtime_counts: dict[tuple[str, str], int] = defaultdict(int)
        for job in self.session.scalars(select(ServingJob)):
            runtime_counts[(job.operation, job.status)] += 1
        for (operation, job_status), count in sorted(runtime_counts.items()):
            lines.append(
                _metric_line(
                    "modelforge_runtime_operations_total",
                    count,
                    operation=operation,
                    status=job_status,
                )
            )

        lines.extend(
            (
                "# HELP modelforge_node_freshness_seconds Age of server-received node telemetry",
                "# TYPE modelforge_node_freshness_seconds gauge",
            )
        )
        scrape_time = _now()
        nodes = {item.id: item for item in self.session.scalars(select(ComputeNode))}
        for node in nodes.values():
            source_at = node.last_telemetry_received_at or node.last_heartbeat_at
            if source_at:
                lines.append(
                    _metric_line(
                        "modelforge_node_freshness_seconds",
                        max(0.0, (scrape_time - _aware(source_at)).total_seconds()),
                        node=node.display_name or node.hostname,
                        availability=node.liveness_state,
                    )
                )
        lines.extend(
            (
                "# HELP modelforge_node_ram_available_bytes Current host RAM availability",
                "# TYPE modelforge_node_ram_available_bytes gauge",
            )
        )
        for host in self.session.scalars(select(HostTelemetryLatest)):
            host_node = nodes.get(host.compute_node_id)
            if host_node and host.available_ram_bytes is not None:
                lines.append(
                    _metric_line(
                        "modelforge_node_ram_available_bytes",
                        host.available_ram_bytes,
                        node=host_node.display_name or host_node.hostname,
                    )
                )
        lines.extend(
            (
                "# HELP modelforge_gpu_utilization_percent Current NVML GPU utilization",
                "# TYPE modelforge_gpu_utilization_percent gauge",
                "# HELP modelforge_gpu_temperature_celsius Current NVML GPU temperature",
                "# TYPE modelforge_gpu_temperature_celsius gauge",
                "# HELP modelforge_gpu_power_draw_watts Current NVML GPU power draw",
                "# TYPE modelforge_gpu_power_draw_watts gauge",
            )
        )
        accelerators = {item.id: item for item in self.session.scalars(select(Accelerator))}
        for telemetry in self.session.scalars(select(AcceleratorTelemetryLatest)):
            accelerator = accelerators.get(telemetry.accelerator_id)
            gpu_node = nodes.get(accelerator.compute_node_id) if accelerator else None
            labels = {
                "node": gpu_node.display_name or gpu_node.hostname if gpu_node else "unknown",
                "device": str(accelerator.device_index) if accelerator else "unknown",
            }
            if telemetry.gpu_utilization_percent is not None:
                lines.append(
                    _metric_line(
                        "modelforge_gpu_utilization_percent",
                        telemetry.gpu_utilization_percent,
                        **labels,
                    )
                )
            if telemetry.temperature_c is not None:
                lines.append(
                    _metric_line(
                        "modelforge_gpu_temperature_celsius",
                        telemetry.temperature_c,
                        **labels,
                    )
                )
            if telemetry.power_draw_w is not None:
                lines.append(
                    _metric_line(
                        "modelforge_gpu_power_draw_watts",
                        telemetry.power_draw_w,
                        **labels,
                    )
                )

        lines.extend(
            (
                "# HELP modelforge_storage_free_bytes Current registered storage free bytes",
                "# TYPE modelforge_storage_free_bytes gauge",
            )
        )
        for storage in self.session.scalars(
            select(StorageRoot).where(StorageRoot.deprecated_at.is_(None))
        ):
            storage_node = nodes.get(storage.compute_node_id)
            if storage_node and storage.free_bytes is not None:
                lines.append(
                    _metric_line(
                        "modelforge_storage_free_bytes",
                        storage.free_bytes,
                        node=storage_node.display_name or storage_node.hostname,
                        purpose=storage.purpose,
                    )
                )

        for family, help_text, records in (
            (
                "modelforge_artifact_jobs_total",
                "Artifact acquisition job states",
                ((item.status,) for item in self.session.scalars(select(ArtifactJob))),
            ),
            (
                "modelforge_evaluation_runs_total",
                "Evaluation run states",
                ((item.status,) for item in self.session.scalars(select(EvaluationRun))),
            ),
            (
                "modelforge_lifecycle_operations_total",
                "Lifecycle operation stages",
                ((item.stage,) for item in self.session.scalars(select(LifecycleOperation))),
            ),
            (
                "modelforge_migration_plans_total",
                "Migration plan states",
                ((item.state,) for item in self.session.scalars(select(MigrationPlan))),
            ),
        ):
            state_counts: dict[str, int] = defaultdict(int)
            for (record_state,) in records:
                state_counts[record_state] += 1
            lines.extend((f"# HELP {family} {help_text}", f"# TYPE {family} gauge"))
            for record_state, count in sorted(state_counts.items()):
                lines.append(_metric_line(family, count, state=record_state))

        latest = self.overview()
        for capacity_item in latest.capacity:
            node_label = capacity_item.node_name.replace('"', "")[:128]
            if capacity_item.gpu_schedulable_bytes is not None:
                lines.append(
                    f'modelforge_gpu_schedulable_bytes{{node="{node_label}"}} {capacity_item.gpu_schedulable_bytes}'
                )
            if capacity_item.gpu_external_bytes is not None:
                lines.append(
                    f'modelforge_gpu_external_bytes{{node="{node_label}"}} {capacity_item.gpu_external_bytes}'
                )
            lines.append(
                f'modelforge_telemetry_freshness_seconds{{node="{node_label}"}} {capacity_item.freshness_seconds}'
            )
        for evaluation_item in latest.slo_evaluations:
            value = {
                SLOState.HEALTHY: 1,
                SLOState.AT_RISK: 0.5,
                SLOState.BREACHED: 0,
                SLOState.INSUFFICIENT_DATA: -1,
                SLOState.STALE: -2,
                SLOState.DISABLED: -3,
            }[evaluation_item.state]
            lines.append(f'modelforge_slo_state{{policy="{evaluation_item.policy_key}"}} {value}')
        alert_counts: dict[tuple[str, str], int] = defaultdict(int)
        for alert in latest.active_alerts:
            alert_counts[(alert.severity, alert.state.value)] += 1
        for (severity, state), count in sorted(alert_counts.items()):
            lines.append(f'modelforge_alerts{{severity="{severity}",state="{state}"}} {count}')
        return "\n".join(lines) + "\n"
