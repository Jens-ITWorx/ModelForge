from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.db import rows_affected
from modelforge_api.domain.migration_contracts import (
    BatchReport,
    BatchState,
    CutoverOperationResponse,
    CutoverPrepare,
    CutoverReport,
    CutoverStage,
    MigrationBatchResponse,
    MigrationClass,
    MigrationEventResponse,
    MigrationPlanCreate,
    MigrationPlanResponse,
    MigrationState,
    MigrationValidationPolicyCreate,
    MigrationValidationPolicyResponse,
    PreflightReport,
    ReconciliationReport,
    RollbackReport,
    ShadowReport,
    StateAction,
    ValidationReport,
    ValidationSnapshotResponse,
    assert_migration_transition,
)
from modelforge_api.persistence.models import (
    CapabilityContract,
    CapabilityDeployment,
    EmbeddingSpace,
    LifecycleApprovalRequest,
    LifecyclePromotionPlan,
    MigrationBatchCheckpoint,
    MigrationCutoverOperation,
    MigrationEvent,
    MigrationPlan,
    MigrationRollbackSnapshot,
    MigrationShadowSession,
    MigrationValidationPolicyRevision,
    MigrationValidationSnapshot,
    Project,
    ProjectBinding,
)
from modelforge_api.services.migration_adapters import assert_reindex_adapter


class MigrationEngineError(RuntimeError):
    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


DEFAULT_VALIDATION_POLICIES: tuple[MigrationValidationPolicyCreate, ...] = (
    MigrationValidationPolicyCreate(
        key="migration-production",
        revision=1,
        required_completeness=1.0,
        allowed_failures=0,
        required_evaluation=True,
        critical_regressions_allowed=0,
        maximum_latency_regression_ratio=1.0,
        require_project_fit=True,
        require_external_validation=True,
        require_security_approved=True,
        allow_isolated_lab_cutover=False,
        created_by="m13-bootstrap",
    ),
    MigrationValidationPolicyCreate(
        key="isolated-lab-rehearsal",
        revision=1,
        required_completeness=1.0,
        allowed_failures=0,
        required_evaluation=True,
        critical_regressions_allowed=1000,
        maximum_latency_regression_ratio=None,
        require_project_fit=False,
        require_external_validation=False,
        require_security_approved=True,
        allow_isolated_lab_cutover=True,
        created_by="m13-bootstrap",
    ),
)

_BATCH_AUDIT_INTERVAL = 25


class MigrationEngineService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def ensure_defaults(self) -> None:
        for request in DEFAULT_VALIDATION_POLICIES:
            exists = self.session.scalar(
                select(MigrationValidationPolicyRevision).where(
                    MigrationValidationPolicyRevision.key == request.key,
                    MigrationValidationPolicyRevision.revision == request.revision,
                )
            )
            if exists is None:
                self._create_policy(request, commit=False)
        self.session.commit()

    def pending_reconciliation_count(self) -> int:
        """Return cutovers whose durable intent needs external-truth reconciliation."""
        return int(
            self.session.execute(
                select(func.count())
                .select_from(MigrationCutoverOperation)
                .where(
                    MigrationCutoverOperation.stage.in_(
                        (
                            CutoverStage.PREPARING.value,
                            CutoverStage.LOCKING.value,
                            CutoverStage.SWITCHING.value,
                            CutoverStage.VERIFYING.value,
                            CutoverStage.COMMITTING.value,
                            CutoverStage.ROLLING_BACK.value,
                        )
                    )
                )
            ).scalar_one()
        )

    def create_validation_policy(
        self, request: MigrationValidationPolicyCreate
    ) -> MigrationValidationPolicyResponse:
        item = self._create_policy(request, commit=True)
        return MigrationValidationPolicyResponse.model_validate(item)

    def _create_policy(
        self, request: MigrationValidationPolicyCreate, *, commit: bool
    ) -> MigrationValidationPolicyRevision:
        payload = request.model_dump(mode="json")
        fingerprint = _hash(payload)
        existing = self.session.scalar(
            select(MigrationValidationPolicyRevision).where(
                MigrationValidationPolicyRevision.fingerprint == fingerprint
            )
        )
        if existing is not None:
            return existing
        item = MigrationValidationPolicyRevision(**payload, fingerprint=fingerprint, active=True)
        self.session.add(item)
        if commit:
            self.session.commit()
            self.session.refresh(item)
        return item

    def validation_policies(self) -> list[MigrationValidationPolicyResponse]:
        return [
            MigrationValidationPolicyResponse.model_validate(item)
            for item in self.session.scalars(
                select(MigrationValidationPolicyRevision).order_by(
                    MigrationValidationPolicyRevision.key,
                    MigrationValidationPolicyRevision.revision.desc(),
                )
            )
        ]

    def create_plan(self, request: MigrationPlanCreate) -> MigrationPlanResponse:
        existing = self.session.scalar(
            select(MigrationPlan).where(MigrationPlan.idempotency_key == request.idempotency_key)
        )
        payload = request.model_dump(mode="json")
        fingerprint = _hash(payload)
        if existing is not None:
            if existing.plan_fingerprint != fingerprint:
                raise MigrationEngineError(
                    409, "IDEMPOTENCY_CONFLICT", "idempotency key has different migration intent"
                )
            return self._plan_response(existing)

        project = self.session.get(Project, request.project_id)
        binding = self.session.get(ProjectBinding, request.project_binding_id)
        contract = self.session.get(CapabilityContract, request.capability_contract_id)
        target_space = self.session.get(EmbeddingSpace, request.target_space_id)
        policy = self.session.get(
            MigrationValidationPolicyRevision, request.validation_policy_revision_id
        )
        approval = self.session.get(LifecycleApprovalRequest, request.lifecycle_approval_id)
        if (
            project is None
            or binding is None
            or contract is None
            or target_space is None
            or policy is None
            or approval is None
        ):
            raise MigrationEngineError(
                404, "MIGRATION_REFERENCE_NOT_FOUND", "plan reference missing"
            )
        if binding.project_id != request.project_id:
            raise MigrationEngineError(409, "PROJECT_BINDING_MISMATCH", "binding project differs")
        if binding.capability_contract_id != request.capability_contract_id:
            raise MigrationEngineError(
                409, "CAPABILITY_BINDING_MISMATCH", "binding capability differs"
            )
        if target_space.capability_contract_id != request.capability_contract_id:
            raise MigrationEngineError(
                409, "TARGET_SPACE_MISMATCH", "target space belongs to another capability"
            )
        if approval.environment != request.environment:
            raise MigrationEngineError(
                409,
                "LIFECYCLE_APPROVAL_SCOPE_MISMATCH",
                "approval environment differs from migration environment",
            )
        source_space = request.source_identity.get("embedding_space_id")
        target_space_identity = request.target_identity.get("embedding_space_id")
        if (
            request.migration_class in {MigrationClass.TRANSPARENT, MigrationClass.BEHAVIORAL}
            and source_space is not None
            and target_space_identity is not None
            and source_space != target_space_identity
        ):
            raise MigrationEngineError(
                409,
                "REINDEX_REQUIRED",
                "embedding-space changes cannot use a direct transparent or behavioral swap",
            )
        self._assert_reindex_identities(request, target_space)
        self._assert_approval_target(request, approval)
        self._assert_current_approval(approval)
        if request.migration_class is MigrationClass.REQUIRES_REINDEX:
            assert_reindex_adapter(request.adapter)
        if request.migration_class is MigrationClass.SCHEMA_BREAKING:
            if request.environment == "PRODUCTION" and not request.irreversible:
                raise MigrationEngineError(
                    409,
                    "SCHEMA_BREAKING_MANUAL_BOUNDARY",
                    "schema-breaking production plans require explicit irreversible/rollback facts",
                )
            if any(step.operation in {"sql", "shell", "python"} for step in request.schema_steps):
                raise MigrationEngineError(
                    422,
                    "ARBITRARY_EXECUTION_DENIED",
                    "only registered adapter step names are allowed",
                )
            allowed_phases = {
                "expand",
                "dual_compatible",
                "migrate",
                "verify",
                "cutover",
                "contract",
            }
            if not request.adapter.schema_operations:
                raise MigrationEngineError(
                    422,
                    "SCHEMA_ADAPTER_REQUIRED",
                    "schema-breaking plans require registered typed adapter steps",
                )
            if any(step.operation not in allowed_phases for step in request.schema_steps):
                raise MigrationEngineError(
                    422, "UNKNOWN_SCHEMA_PHASE", "schema phase is not recognized"
                )
            if any(
                step.adapter_step not in request.adapter.schema_operations
                for step in request.schema_steps
            ):
                raise MigrationEngineError(
                    422,
                    "SCHEMA_ADAPTER_STEP_UNREGISTERED",
                    "schema step is not registered by the immutable adapter contract",
                )
            if any(
                not step.preconditions
                or not step.required_application_versions
                or step.compatibility_window == "unspecified"
                for step in request.schema_steps
            ):
                raise MigrationEngineError(
                    422,
                    "SCHEMA_ORCHESTRATION_INCOMPLETE",
                    "schema steps require preconditions, application versions and a window",
                )
            has_irreversible_step = any(step.irreversible for step in request.schema_steps)
            if has_irreversible_step != request.irreversible:
                raise MigrationEngineError(
                    422,
                    "IRREVERSIBLE_MARKER_MISMATCH",
                    "plan and schema-step irreversible markers must agree",
                )
            if any(step.irreversible and step.rollback_feasible for step in request.schema_steps):
                raise MigrationEngineError(
                    422,
                    "IRREVERSIBLE_ROLLBACK_CONFLICT",
                    "an irreversible schema step cannot claim rollback feasibility",
                )
        if request.environment == "PRODUCTION":
            self._assert_production_lifecycle_plan(request, approval)

        stored_payload = request.model_dump(mode="python")
        stored_payload["migration_class"] = request.migration_class.value
        stored_payload["adapter"] = request.adapter.model_dump(mode="json")
        stored_payload["schema_steps"] = [
            step.model_dump(mode="json") for step in request.schema_steps
        ]
        item = MigrationPlan(
            **stored_payload,
            state=MigrationState.PLANNED.value,
            version=1,
            generation=1,
            plan_fingerprint=fingerprint,
            approval_fingerprint=approval.evidence_fingerprint,
            completed_items=0,
            failed_items=0,
            retryable_items=0,
            permanent_failed_items=0,
            cancel_requested=False,
            failure_details={},
        )
        self.session.add(item)
        try:
            self.session.flush()
        except IntegrityError as error:
            self.session.rollback()
            raise MigrationEngineError(
                409,
                "MIGRATION_CONFLICT",
                "target or production-affecting project/capability migration conflicts",
            ) from error
        self._event(
            item,
            "MIGRATION_PLANNED",
            None,
            item.state,
            request.created_by,
            "immutable migration plan created",
            [str(request.lifecycle_approval_id), str(request.validation_policy_revision_id)],
            {"plan_fingerprint": fingerprint, "adapter": request.adapter.key},
        )
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def _assert_reindex_identities(
        self, request: MigrationPlanCreate, target_space: EmbeddingSpace
    ) -> None:
        if request.migration_class is not MigrationClass.REQUIRES_REINDEX:
            return
        required_source = {"fingerprint", "collection", "embedding_space_id"}
        required_target = {
            "fingerprint",
            "collection",
            "embedding_space_id",
            "capability_deployment_id",
            "artifact_set_id",
            "runtime_profile_id",
            "model_revision_id",
            "dimension",
            "distance_metric",
            "document_semantics",
            "query_semantics",
        }
        if (
            required_source - request.source_identity.keys()
            or required_target - request.target_identity.keys()
        ):
            raise MigrationEngineError(
                422,
                "MIGRATION_IDENTITY_INCOMPLETE",
                "reindex plan lacks frozen source or target semantic identity",
            )
        if request.source_identity.get("collection") != request.source_data_target:
            raise MigrationEngineError(409, "PLAN_SOURCE_MISMATCH", "source identity differs")
        if request.target_identity.get("collection") != request.target_shadow_target:
            raise MigrationEngineError(409, "TARGET_CONFLICT", "target identity differs")
        if request.target_identity.get("embedding_space_id") != str(target_space.id):
            raise MigrationEngineError(
                409, "TARGET_SPACE_MISMATCH", "target identity space differs"
            )
        deployment_value = request.target_identity.get("capability_deployment_id")
        try:
            deployment_id = uuid.UUID(str(deployment_value))
        except (TypeError, ValueError) as error:
            raise MigrationEngineError(
                422, "MIGRATION_IDENTITY_INCOMPLETE", "target deployment identity invalid"
            ) from error
        deployment = self.session.get(CapabilityDeployment, deployment_id)
        if (
            deployment is None
            or deployment.capability_contract_id != request.capability_contract_id
            or deployment.embedding_space_id != target_space.id
            or str(deployment.artifact_set_id) != request.target_identity.get("artifact_set_id")
            or str(deployment.runtime_profile_id)
            != request.target_identity.get("runtime_profile_id")
            or target_space.dimension != request.target_identity.get("dimension")
        ):
            raise MigrationEngineError(
                409, "TARGET_IDENTITY_MISMATCH", "target deployment facts are not exact"
            )
        if (
            request.target_storage.get("backend") != "qdrant"
            or request.target_storage.get("collection") != request.target_shadow_target
        ):
            raise MigrationEngineError(
                422,
                "TARGET_STORAGE_NOT_ALLOWED",
                "ExampleRAG adapter accepts only its exact typed Qdrant shadow target",
            )
        forbidden = {"secret", "password", "token", "credential", "api_key"}
        if any(key.lower() in forbidden for key in self._nested_keys(request.model_dump())):
            raise MigrationEngineError(
                422, "SECRET_IN_PLAN", "migration plans cannot contain secrets"
            )

    def _assert_approval_target(
        self, request: MigrationPlanCreate, approval: LifecycleApprovalRequest
    ) -> None:
        declared = approval.evidence_snapshot.get("declared", {})
        for evidence_key, identity_key in (
            ("artifact_set_id", "artifact_set_id"),
            ("model_revision_id", "model_revision_id"),
            ("runtime_profile_id", "runtime_profile_id"),
            ("capability_deployment_id", "capability_deployment_id"),
        ):
            expected = declared.get(evidence_key)
            if expected and expected != request.target_identity.get(identity_key):
                raise MigrationEngineError(
                    409,
                    "LIFECYCLE_APPROVAL_SCOPE_MISMATCH",
                    f"approval {evidence_key} differs from migration target",
                )

    @staticmethod
    def _nested_keys(value: Any) -> set[str]:
        if isinstance(value, dict):
            return set(value) | {
                nested
                for child in value.values()
                for nested in MigrationEngineService._nested_keys(child)
            }
        if isinstance(value, list):
            return {
                nested for child in value for nested in MigrationEngineService._nested_keys(child)
            }
        return set()

    def plans(self, limit: int = 200) -> list[MigrationPlanResponse]:
        return [
            self._plan_response(item)
            for item in self.session.scalars(
                select(MigrationPlan)
                .order_by(MigrationPlan.created_at.desc(), MigrationPlan.id.desc())
                .limit(limit)
            )
        ]

    def plan(self, plan_id: uuid.UUID) -> MigrationPlanResponse:
        return self._plan_response(self._get_plan(plan_id))

    def preflight(self, plan_id: uuid.UUID, report: PreflightReport) -> MigrationPlanResponse:
        item = self._get_plan(plan_id)
        self._expect(item, report.expected_version, MigrationState.PLANNED)
        if report.adapter_fingerprint != str(item.adapter["fingerprint"]):
            raise MigrationEngineError(409, "ADAPTER_CHANGED", "adapter fingerprint changed")
        expected_source = str(item.source_identity.get("fingerprint", ""))
        if expected_source and report.source_fingerprint != expected_source:
            self._fail(
                item,
                "SOURCE_CHANGED",
                "source snapshot differs from immutable plan",
                report.expected_version,
                event_type="MIGRATION_PREFLIGHT_FAILED",
            )
            return self._plan_response(item)
        self._transition(
            item,
            MigrationState.PREFLIGHT,
            report.expected_version,
            "migration-adapter",
            "typed preflight started",
            "MIGRATION_PREFLIGHT_STARTED",
        )
        count_matches = report.source_count == item.total_expected_items
        if not report.passed or not count_matches:
            blockers = [
                name
                for name, passed in {
                    "source_exists": report.source_exists,
                    "source_healthy": report.source_healthy,
                    "source_count": count_matches,
                    "target_conflict_free": report.target_conflict_free,
                    "target_space_valid": report.target_space_valid,
                    "capability_healthy": report.capability_healthy,
                    "project_credential_valid": report.project_credential_valid,
                    "storage_sufficient": report.storage_sufficient,
                    "scheduler_capacity": report.scheduler_capacity,
                    "adapter_available": report.adapter_available,
                    "rollback_source_retained": report.rollback_source_retained,
                    "evaluation_suite_available": report.evaluation_suite_available,
                    "lifecycle_approval_current": report.lifecycle_approval_current,
                }.items()
                if not passed
            ]
            item.failure_code = "PREFLIGHT_FAILED"
            item.failure_details = {"blockers": blockers, "evidence": report.evidence}
            self._transition(
                item,
                MigrationState.FAILED,
                item.version,
                "migration-adapter",
                "preflight gates failed",
                "MIGRATION_PREFLIGHT_FAILED",
                details=item.failure_details,
            )
        else:
            self._transition(
                item,
                MigrationState.READY,
                item.version,
                "migration-adapter",
                "preflight gates passed",
                "MIGRATION_PREFLIGHT_PASSED",
                details={"source_count": report.source_count, "evidence": report.evidence},
            )
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def start_backfill(self, plan_id: uuid.UUID, action: StateAction) -> MigrationPlanResponse:
        item = self._get_plan(plan_id)
        allowed = {MigrationState.READY, MigrationState.BACKFILL_PAUSED}
        if MigrationState(item.state) not in allowed:
            raise MigrationEngineError(
                409, "INVALID_MIGRATION_TRANSITION", "backfill not startable"
            )
        event_type = "BACKFILL_RESUMED" if item.state == "BACKFILL_PAUSED" else "BACKFILL_STARTED"
        self._transition(
            item,
            MigrationState.BACKFILLING,
            action.expected_version,
            action.actor,
            action.reason,
            event_type,
        )
        if item.started_at is None:
            item.started_at = _now()
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def pause_backfill(self, plan_id: uuid.UUID, action: StateAction) -> MigrationPlanResponse:
        item = self._get_plan(plan_id)
        self._transition(
            item,
            MigrationState.BACKFILL_PAUSED,
            action.expected_version,
            action.actor,
            action.reason,
            "BACKFILL_PAUSED",
        )
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def record_batch(self, plan_id: uuid.UUID, report: BatchReport) -> MigrationBatchResponse:
        item = self._get_plan(plan_id)
        if item.state != MigrationState.BACKFILLING.value:
            raise MigrationEngineError(409, "BACKFILL_NOT_RUNNING", "batch report not accepted")
        if report.generation != item.generation:
            raise MigrationEngineError(409, "STALE_GENERATION", "old worker generation rejected")

        checkpoint = self.session.scalar(
            select(MigrationBatchCheckpoint).where(
                MigrationBatchCheckpoint.migration_plan_id == item.id,
                MigrationBatchCheckpoint.batch_number == report.batch_number,
                MigrationBatchCheckpoint.generation == report.generation,
            )
        )
        if checkpoint is not None and checkpoint.status == BatchState.COMPLETED.value:
            if (
                checkpoint.item_fingerprint == report.item_fingerprint
                and checkpoint.result_fingerprint == report.result_fingerprint
            ):
                return MigrationBatchResponse.model_validate(checkpoint)
            raise MigrationEngineError(409, "BATCH_IDEMPOTENCY_CONFLICT", "batch result differs")
        if report.expected_version != item.version:
            raise MigrationEngineError(409, "VERSION_CONFLICT", "migration version changed")
        if checkpoint is not None and checkpoint.item_fingerprint != report.item_fingerprint:
            raise MigrationEngineError(409, "SOURCE_CHANGED", "batch source fingerprint changed")

        integrity_ok = all(
            (
                report.output_shape_valid,
                report.finite,
                report.target_space_matches,
                report.destination_committed,
                report.content_hashes_match,
            )
        )
        if report.completed_items and not integrity_ok:
            raise MigrationEngineError(
                409, "BATCH_INTEGRITY_INCOMPLETE", "partial success cannot be checkpointed complete"
            )

        if checkpoint is None:
            checkpoint = MigrationBatchCheckpoint(
                migration_plan_id=item.id,
                batch_number=report.batch_number,
                generation=report.generation,
                cursor_start=report.cursor_start,
                cursor_end=report.cursor_end,
                item_count=report.item_count,
                item_fingerprint=report.item_fingerprint,
                status=BatchState.RUNNING.value,
                attempts=0,
                completed_items=0,
                failed_items=0,
                retryable_items=0,
                permanent_failed_items=0,
                bounded_errors=[],
                started_at=_now(),
            )
            self.session.add(checkpoint)
        old_completed = checkpoint.completed_items
        old_retryable = checkpoint.retryable_items
        old_permanent = checkpoint.permanent_failed_items
        checkpoint.cursor_end = report.cursor_end
        checkpoint.completed_items = report.completed_items
        checkpoint.failed_items = report.failed_items
        checkpoint.retryable_items = report.retryable_items
        checkpoint.permanent_failed_items = report.permanent_failed_items
        checkpoint.result_fingerprint = report.result_fingerprint
        checkpoint.attempts += 1 + report.retries
        checkpoint.duration_ms = report.duration_ms
        checkpoint.error_code = report.error_code.value if report.error_code else None
        checkpoint.bounded_errors = report.bounded_errors
        checkpoint.completed_at = _now()

        completed_items = max(0, item.completed_items - old_completed) + report.completed_items
        retryable_items = max(0, item.retryable_items - old_retryable) + report.retryable_items
        permanent_failed_items = (
            max(0, item.permanent_failed_items - old_permanent) + report.permanent_failed_items
        )
        failed_items = permanent_failed_items
        claimed = self.session.execute(
            update(MigrationPlan)
            .where(
                MigrationPlan.id == item.id,
                MigrationPlan.version == report.expected_version,
                MigrationPlan.state == MigrationState.BACKFILLING.value,
            )
            .values(
                completed_items=completed_items,
                retryable_items=retryable_items,
                failed_items=failed_items,
                permanent_failed_items=permanent_failed_items,
                last_cursor=report.cursor_end,
                version=report.expected_version + 1,
            )
        )
        if rows_affected(claimed) != 1:
            raise MigrationEngineError(409, "VERSION_CONFLICT", "batch CAS claim lost")
        item.completed_items = completed_items
        item.retryable_items = retryable_items
        item.failed_items = failed_items
        item.permanent_failed_items = permanent_failed_items
        item.last_cursor = report.cursor_end
        item.version = report.expected_version + 1
        if report.permanent_failed_items:
            checkpoint.status = BatchState.PERMANENTLY_FAILED.value
            item.failure_code = report.error_code.value if report.error_code else "BATCH_FAILED"
            item.failure_details = {
                "batch_number": report.batch_number,
                "errors": report.bounded_errors,
            }
            self._transition(
                item,
                MigrationState.FAILED,
                item.version,
                "migration-adapter",
                "required source items permanently failed",
                "BATCH_FAILED",
                details=item.failure_details,
            )
        elif report.retryable_items:
            checkpoint.status = BatchState.RETRYABLE_FAILED.value
        else:
            checkpoint.status = BatchState.COMPLETED.value
            if report.batch_number == 0 or report.batch_number % _BATCH_AUDIT_INTERVAL == 0:
                self._event(
                    item,
                    "BATCH_COMPLETED",
                    item.state,
                    item.state,
                    "migration-adapter",
                    "bounded batch committed and checkpointed",
                    [str(checkpoint.id)],
                    {
                        "batch_number": report.batch_number,
                        "item_count": report.item_count,
                        "completed_items": item.completed_items,
                        "duration_ms": report.duration_ms,
                    },
                )
            if item.completed_items == item.total_expected_items and item.retryable_items == 0:
                self._transition(
                    item,
                    MigrationState.BACKFILL_COMPLETE,
                    item.version,
                    "migration-adapter",
                    "all required items durably checkpointed",
                    "BACKFILL_COMPLETED",
                    details={"completed_items": item.completed_items},
                )
        self.session.commit()
        self.session.refresh(checkpoint)
        return MigrationBatchResponse.model_validate(checkpoint)

    def batches(self, plan_id: uuid.UUID) -> list[MigrationBatchResponse]:
        self._get_plan(plan_id)
        return [
            MigrationBatchResponse.model_validate(item)
            for item in self.session.scalars(
                select(MigrationBatchCheckpoint)
                .where(MigrationBatchCheckpoint.migration_plan_id == plan_id)
                .order_by(MigrationBatchCheckpoint.batch_number)
            )
        ]

    def validate(self, plan_id: uuid.UUID, report: ValidationReport) -> ValidationSnapshotResponse:
        item = self._get_plan(plan_id)
        self._expect(item, report.expected_version, MigrationState.BACKFILL_COMPLETE)
        if report.generation != item.generation:
            raise MigrationEngineError(409, "STALE_GENERATION", "validation generation rejected")
        self._transition(
            item,
            MigrationState.VALIDATING,
            report.expected_version,
            "migration-adapter",
            "target validation started",
            "VALIDATION_STARTED",
        )
        policy = self.session.get(
            MigrationValidationPolicyRevision, item.validation_policy_revision_id
        )
        if policy is None:
            raise MigrationEngineError(409, "VALIDATION_POLICY_MISSING", "policy missing")
        blockers = self._validation_blockers(item, policy, report)
        technical = not any(
            blocker
            for blocker in blockers
            if blocker
            not in {
                "PROJECT_FIT_NOT_ELIGIBLE",
                "EXTERNAL_VALIDATION_NOT_SATISFIED",
                "CRITICAL_REGRESSION",
                "LATENCY_POLICY_FAILED",
            }
        ) and (not blockers or (item.environment == "LAB" and policy.allow_isolated_lab_cutover))
        project_eligible = not blockers
        passed = technical if item.environment == "LAB" else project_eligible
        snapshot_payload = report.model_dump(mode="json") | {
            "migration_plan_id": str(item.id),
            "validation_policy_revision_id": str(policy.id),
            "plan_fingerprint": item.plan_fingerprint,
            "technical_cutover_eligible": technical,
            "project_promotion_eligible": project_eligible,
            "blockers": blockers,
        }
        fingerprint = _hash(snapshot_payload)
        snapshot = MigrationValidationSnapshot(
            migration_plan_id=item.id,
            validation_policy_revision_id=policy.id,
            generation=report.generation,
            expected_count=report.expected_count,
            actual_count=report.actual_count,
            missing_count=report.missing_count,
            duplicate_count=report.duplicate_count,
            malformed_count=report.malformed_count,
            non_finite_count=report.non_finite_count,
            wrong_dimension_count=report.wrong_dimension_count,
            content_hash_mismatch_count=report.content_hash_mismatch_count,
            wrong_space_count=report.wrong_space_count,
            index_schema_matches=report.index_schema_matches,
            distance_metric_matches=report.distance_metric_matches,
            payload_integrity=report.payload_integrity,
            target_fingerprint=report.target_fingerprint,
            evaluation_run_ids=[str(value) for value in report.evaluation_run_ids],
            comparable=report.comparable,
            critical_regressions=report.critical_regressions,
            latency_regression_ratio=report.latency_regression_ratio,
            project_fit_eligible=report.project_fit_eligible,
            external_validation_satisfied=report.external_validation_satisfied,
            security_approved=report.security_approved,
            evidence=report.evidence
            | {
                "plan_fingerprint": item.plan_fingerprint,
                "target_identity_fingerprint": _hash(item.target_identity),
            },
            snapshot_fingerprint=fingerprint,
            passed=passed,
            technical_cutover_eligible=technical,
            project_promotion_eligible=project_eligible,
            blockers=blockers,
        )
        self.session.add(snapshot)
        target_state = (
            MigrationState.READY_FOR_SHADOW if technical else MigrationState.VALIDATION_FAILED
        )
        self._transition(
            item,
            target_state,
            item.version,
            "migration-adapter",
            "target validation passed" if technical else "target validation failed",
            "VALIDATION_PASSED" if technical else "VALIDATION_FAILED",
            evidence_refs=[str(snapshot.id)],
            details={"blockers": blockers, "snapshot_fingerprint": fingerprint},
        )
        self.session.commit()
        self.session.refresh(snapshot)
        return self._validation_response(snapshot)

    def validation_snapshots(self, plan_id: uuid.UUID) -> list[ValidationSnapshotResponse]:
        self._get_plan(plan_id)
        return [
            self._validation_response(item)
            for item in self.session.scalars(
                select(MigrationValidationSnapshot)
                .where(MigrationValidationSnapshot.migration_plan_id == plan_id)
                .order_by(MigrationValidationSnapshot.created_at.desc())
            )
        ]

    def start_shadow(self, plan_id: uuid.UUID, action: StateAction) -> MigrationPlanResponse:
        item = self._get_plan(plan_id)
        snapshot = self._current_validation(item)
        if not snapshot.technical_cutover_eligible:
            raise MigrationEngineError(409, "VALIDATION_BLOCKED", "shadow target is not ready")
        self._transition(
            item,
            MigrationState.SHADOWING,
            action.expected_version,
            action.actor,
            action.reason,
            "SHADOW_STARTED",
            evidence_refs=[str(snapshot.id)],
        )
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def complete_shadow(self, plan_id: uuid.UUID, report: ShadowReport) -> MigrationPlanResponse:
        item = self._get_plan(plan_id)
        self._expect(item, report.expected_version, MigrationState.SHADOWING)
        if report.generation != item.generation:
            raise MigrationEngineError(409, "STALE_GENERATION", "shadow generation rejected")
        existing = self.session.scalar(
            select(MigrationShadowSession).where(
                MigrationShadowSession.result_fingerprint == report.result_fingerprint
            )
        )
        if existing is not None:
            return self._plan_response(item)
        policy = self.session.get(
            MigrationValidationPolicyRevision, item.validation_policy_revision_id
        )
        if policy is None:
            raise MigrationEngineError(409, "VALIDATION_POLICY_MISSING", "policy missing")
        clean = report.source_error_count == 0 and report.target_error_count == 0
        regression_ok = report.critical_regressions <= policy.critical_regressions_allowed
        session = MigrationShadowSession(
            migration_plan_id=item.id,
            generation=item.generation,
            status="PASSED" if clean and regression_ok else "FAILED",
            request_count=report.request_count,
            source_error_count=report.source_error_count,
            target_error_count=report.target_error_count,
            source_latency_p95_ms=report.source_latency_p95_ms,
            target_latency_p95_ms=report.target_latency_p95_ms,
            critical_regressions=report.critical_regressions,
            metrics=report.metrics,
            evidence_refs=report.evidence_refs,
            result_fingerprint=report.result_fingerprint,
            completed_at=_now(),
        )
        self.session.add(session)
        target = (
            MigrationState.READY_FOR_CUTOVER if clean and regression_ok else MigrationState.FAILED
        )
        self._transition(
            item,
            target,
            report.expected_version,
            "migration-adapter",
            "shadow comparison completed",
            "SHADOW_COMPLETED" if target is MigrationState.READY_FOR_CUTOVER else "SHADOW_FAILED",
            evidence_refs=report.evidence_refs,
            details={
                "request_count": report.request_count,
                "critical_regressions": report.critical_regressions,
            },
        )
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def prepare_cutover(
        self, plan_id: uuid.UUID, request: CutoverPrepare
    ) -> CutoverOperationResponse:
        item = self._get_plan(plan_id)
        existing = self.session.scalar(
            select(MigrationCutoverOperation).where(
                MigrationCutoverOperation.idempotency_key == request.idempotency_key
            )
        )
        if existing is not None:
            if existing.migration_plan_id != item.id:
                raise MigrationEngineError(409, "IDEMPOTENCY_CONFLICT", "cutover key reused")
            return CutoverOperationResponse.model_validate(existing)
        if item.migration_class == MigrationClass.SCHEMA_BREAKING.value:
            raise MigrationEngineError(
                409,
                "SCHEMA_BREAKING_AUTO_EXECUTION_DENIED",
                "schema-breaking plans stop at the typed manual orchestration boundary",
            )
        self._expect(item, request.expected_version, MigrationState.READY_FOR_CUTOVER)
        if request.expected_external_source != item.source_data_target:
            raise MigrationEngineError(409, "PLAN_SOURCE_MISMATCH", "cutover source differs")
        if request.observed_external_source != item.source_data_target:
            raise MigrationEngineError(409, "STALE_SOURCE", "external source changed before lock")
        self._assert_approval_still_current(item)
        snapshot = self._current_validation(item)
        if item.environment == "PRODUCTION" and not snapshot.project_promotion_eligible:
            raise MigrationEngineError(409, "PRODUCTION_VALIDATION_BLOCKED", "project gate blocked")
        rollback_payload = {
            "external_target": request.observed_external_source,
            "source_data_target": item.source_data_target,
            "source_space_ref": item.source_space_ref,
            "capability_contract_id": str(item.capability_contract_id),
            "project_binding_id": str(item.project_binding_id),
            "configuration_version": request.configuration_version,
            "environment_fingerprint": item.environment_fingerprint,
            "generation": item.generation,
        }
        rollback = MigrationRollbackSnapshot(
            migration_plan_id=item.id,
            snapshot=rollback_payload,
            snapshot_fingerprint=_hash(rollback_payload),
            retain_until=_now() + timedelta(days=item.rollback_retention_days),
        )
        operation = MigrationCutoverOperation(
            migration_plan_id=item.id,
            stage=CutoverStage.PREPARING.value,
            idempotency_key=request.idempotency_key,
            generation=item.generation,
            expected_plan_version=item.version,
            source_before=item.source_data_target,
            target_after=item.target_shadow_target,
            external_state_fingerprint=request.external_state_fingerprint,
            health_evidence={},
            failure_details={},
        )
        self.session.add_all((rollback, operation))
        self.session.flush()
        self._transition(
            item,
            MigrationState.CUTOVER_PREPARING,
            request.expected_version,
            request.actor,
            "source locked and rollback snapshot captured",
            "CUTOVER_STARTED",
            operation_id=operation.id,
            evidence_refs=[str(snapshot.id), str(rollback.id)],
        )
        operation.expected_plan_version = item.version
        operation.stage = CutoverStage.LOCKING.value
        self.session.commit()
        self.session.refresh(operation)
        return CutoverOperationResponse.model_validate(operation)

    def report_cutover(self, plan_id: uuid.UUID, report: CutoverReport) -> CutoverOperationResponse:
        item = self._get_plan(plan_id)
        operation = self._get_operation(report.operation_id, item.id)
        self._expect(item, report.expected_version, MigrationState.CUTOVER_PREPARING)
        if report.generation != item.generation or operation.generation != item.generation:
            raise MigrationEngineError(409, "STALE_GENERATION", "cutover generation rejected")
        if report.external_source_before != item.source_data_target:
            raise MigrationEngineError(409, "STALE_SOURCE", "adapter switched from wrong source")
        if report.external_target_after != item.target_shadow_target:
            raise MigrationEngineError(409, "TARGET_CONFLICT", "adapter reported wrong target")
        self._transition(
            item,
            MigrationState.CUTTING_OVER,
            report.expected_version,
            "migration-adapter",
            "external atomic switch reported",
            "CUTOVER_EXTERNAL_SWITCHED",
            operation_id=operation.id,
            details={"external_state_fingerprint": report.external_state_fingerprint},
        )
        operation.stage = CutoverStage.SWITCHING.value
        operation.external_state_fingerprint = report.external_state_fingerprint
        operation.switch_duration_ms = report.switch_duration_ms
        self._transition(
            item,
            MigrationState.VERIFYING_CUTOVER,
            item.version,
            "migration-adapter",
            "post-switch health verification started",
            "CUTOVER_VERIFYING",
            operation_id=operation.id,
        )
        operation.stage = CutoverStage.VERIFYING.value
        health = {
            "target_reachable": report.target_reachable,
            "expected_identity": report.expected_identity,
            "capability_healthy": report.capability_healthy,
            "project_read_path_healthy": report.project_read_path_healthy,
            "error_rate": report.error_rate,
            "smoke_query_count": report.smoke_query_count,
            "smoke_error_count": report.smoke_error_count,
            "evidence": report.evidence,
        }
        operation.health_evidence = health
        healthy = all(
            (
                report.target_reachable,
                report.expected_identity,
                report.capability_healthy,
                report.project_read_path_healthy,
                report.smoke_error_count == 0,
                report.error_rate <= float(item.cutover_policy.get("maximum_error_rate", 0.0)),
            )
        )
        if healthy:
            operation.stage = CutoverStage.COMMITTING.value
            self._transition(
                item,
                MigrationState.CUTOVER_COMMITTED,
                item.version,
                "migration-adapter",
                "external truth and health verified",
                "CUTOVER_COMMITTED",
                operation_id=operation.id,
                details=health,
            )
            operation.stage = CutoverStage.COMMITTED.value
            operation.finished_at = _now()
            item.completed_at = _now()
        else:
            operation.stage = CutoverStage.ROLLING_BACK.value
            operation.failure_code = "HEALTH_CHECK_FAILED"
            operation.failure_details = health
            self._transition(
                item,
                MigrationState.ROLLING_BACK,
                item.version,
                "migration-adapter",
                "post-switch health failed; rollback required",
                "CUTOVER_HEALTH_FAILED",
                operation_id=operation.id,
                details=health,
            )
        self.session.commit()
        self.session.refresh(operation)
        return CutoverOperationResponse.model_validate(operation)

    def rollback(self, plan_id: uuid.UUID, report: RollbackReport) -> CutoverOperationResponse:
        item = self._get_plan(plan_id)
        operation = self._get_operation(report.operation_id, item.id)
        if report.generation != item.generation:
            raise MigrationEngineError(409, "STALE_GENERATION", "rollback generation rejected")
        if item.state == MigrationState.CUTOVER_COMMITTED.value:
            self._transition(
                item,
                MigrationState.ROLLING_BACK,
                report.expected_version,
                "migration-adapter",
                "explicit rollback started",
                "ROLLBACK_STARTED",
                operation_id=operation.id,
            )
        else:
            self._expect(item, report.expected_version, MigrationState.ROLLING_BACK)
        snapshot = self.session.scalar(
            select(MigrationRollbackSnapshot).where(
                MigrationRollbackSnapshot.migration_plan_id == item.id
            )
        )
        if snapshot is None:
            raise MigrationEngineError(
                409, "ROLLBACK_SNAPSHOT_MISSING", "rollback snapshot missing"
            )
        expected = str(snapshot.snapshot["external_target"])
        restored = all(
            (
                report.restored_external_target == expected,
                report.source_reachable,
                report.exact_identity_restored,
                report.capability_healthy,
                report.project_read_path_healthy,
            )
        )
        operation.rollback_duration_ms = report.elapsed_ms
        operation.external_state_fingerprint = report.external_state_fingerprint
        operation.health_evidence = report.evidence
        if restored:
            operation.stage = CutoverStage.ROLLED_BACK.value
            operation.finished_at = _now()
            self._transition(
                item,
                MigrationState.ROLLED_BACK,
                item.version,
                "migration-adapter",
                "exact prior external identity restored and healthy",
                "ROLLBACK_COMPLETED",
                operation_id=operation.id,
                evidence_refs=[str(snapshot.id)],
                details={"elapsed_ms": report.elapsed_ms, "restored_target": expected},
            )
            item.completed_at = _now()
        else:
            operation.stage = CutoverStage.FAILED.value
            operation.failure_code = "ROLLBACK_FAILED"
            operation.failure_details = report.evidence
            self._transition(
                item,
                MigrationState.MANUAL_INTERVENTION_REQUIRED,
                item.version,
                "migration-adapter",
                "rollback external truth or health not proven",
                "ROLLBACK_FAILED",
                operation_id=operation.id,
                details=report.evidence,
            )
        self.session.commit()
        self.session.refresh(operation)
        return CutoverOperationResponse.model_validate(operation)

    def reconcile(self, report: ReconciliationReport) -> CutoverOperationResponse:
        operation = self.session.get(MigrationCutoverOperation, report.operation_id)
        if operation is None:
            raise MigrationEngineError(404, "CUTOVER_NOT_FOUND", "cutover operation not found")
        item = self._get_plan(operation.migration_plan_id)
        if report.generation != item.generation or report.generation != operation.generation:
            raise MigrationEngineError(
                409, "STALE_GENERATION", "reconciliation generation rejected"
            )
        if operation.stage in {CutoverStage.COMMITTED.value, CutoverStage.ROLLED_BACK.value}:
            return CutoverOperationResponse.model_validate(operation)
        operation.external_state_fingerprint = report.external_state_fingerprint
        if report.switch_duration_ms is not None:
            operation.switch_duration_ms = report.switch_duration_ms
        operation.health_evidence = {
            "observed_external_target": report.observed_external_target,
            "target_healthy": report.target_healthy,
            "source_healthy": report.source_healthy,
            "smoke_query_count": report.smoke_query_count,
            "smoke_error_count": report.smoke_error_count,
            "evidence": report.evidence,
        }
        if (
            report.observed_external_target == item.target_shadow_target
            and report.target_healthy
            and report.source_healthy
            and report.smoke_error_count == 0
        ):
            if item.state in {
                MigrationState.CUTOVER_PREPARING.value,
                MigrationState.CUTTING_OVER.value,
                MigrationState.VERIFYING_CUTOVER.value,
            }:
                before = self._claim_reconciled_state(
                    item, MigrationState.CUTOVER_COMMITTED
                )
                operation.stage = CutoverStage.COMMITTED.value
                operation.finished_at = _now()
                self._event(
                    item,
                    "CUTOVER_RECONCILED",
                    before,
                    item.state,
                    report.actor,
                    "external target and health prove committed cutover",
                    [str(operation.id)],
                    {
                        "decision": "COMMIT",
                        "external_target": report.observed_external_target,
                        "smoke_query_count": report.smoke_query_count,
                        "smoke_error_count": report.smoke_error_count,
                    },
                    operation_id=operation.id,
                )
        elif report.observed_external_target == item.source_data_target and report.source_healthy:
            before = self._claim_reconciled_state(item, MigrationState.ROLLED_BACK)
            operation.stage = CutoverStage.ROLLED_BACK.value
            operation.finished_at = _now()
            self._event(
                item,
                "CUTOVER_RECONCILED",
                before,
                item.state,
                report.actor,
                "external source proves rollback state",
                [str(operation.id)],
                {"decision": "ROLLBACK", "external_target": report.observed_external_target},
                operation_id=operation.id,
            )
        else:
            before = self._claim_reconciled_state(
                item, MigrationState.MANUAL_INTERVENTION_REQUIRED
            )
            operation.stage = CutoverStage.FAILED.value
            operation.failure_code = "EXTERNAL_TRUTH_AMBIGUOUS"
            self._event(
                item,
                "CUTOVER_RECONCILIATION_FAILED",
                before,
                item.state,
                report.actor,
                "external truth cannot be safely committed or rolled back",
                [str(operation.id)],
                {"external_target": report.observed_external_target},
                operation_id=operation.id,
            )
        self.session.commit()
        self.session.refresh(operation)
        return CutoverOperationResponse.model_validate(operation)

    def _claim_reconciled_state(
        self, item: MigrationPlan, target: MigrationState
    ) -> str:
        """CAS a recovery decision whose observed-truth jump bypasses normal transitions."""

        before = item.state
        expected_version = item.version
        completed_at = _now()
        claimed = self.session.execute(
            update(MigrationPlan)
            .where(
                MigrationPlan.id == item.id,
                MigrationPlan.version == expected_version,
                MigrationPlan.state == before,
            )
            .values(
                state=target.value,
                version=expected_version + 1,
                completed_at=completed_at,
            )
        )
        if rows_affected(claimed) != 1:
            raise MigrationEngineError(409, "VERSION_CONFLICT", "reconciliation CAS claim lost")
        item.state = target.value
        item.version = expected_version + 1
        item.completed_at = completed_at
        return before

    def cancel(self, plan_id: uuid.UUID, action: StateAction) -> MigrationPlanResponse:
        item = self._get_plan(plan_id)
        state = MigrationState(item.state)
        cancellable = {
            MigrationState.PLANNED,
            MigrationState.PREFLIGHT,
            MigrationState.READY,
            MigrationState.BACKFILLING,
            MigrationState.BACKFILL_PAUSED,
            MigrationState.BACKFILL_COMPLETE,
            MigrationState.VALIDATING,
            MigrationState.VALIDATION_FAILED,
            MigrationState.READY_FOR_SHADOW,
            MigrationState.SHADOWING,
            MigrationState.READY_FOR_CUTOVER,
            MigrationState.CUTOVER_PREPARING,
        }
        if state not in cancellable:
            raise MigrationEngineError(
                409,
                "CANCEL_REQUIRES_ROLLBACK",
                "after external switching begins cancellation requires rollback",
            )
        item.cancel_requested = True
        self._transition(
            item,
            MigrationState.CANCELLED,
            action.expected_version,
            action.actor,
            action.reason,
            "MIGRATION_CANCELLED",
        )
        item.completed_at = _now()
        self.session.commit()
        self.session.refresh(item)
        return self._plan_response(item)

    def operations(self, plan_id: uuid.UUID | None = None) -> list[CutoverOperationResponse]:
        query = select(MigrationCutoverOperation).order_by(
            MigrationCutoverOperation.started_at.desc()
        )
        if plan_id is not None:
            query = query.where(MigrationCutoverOperation.migration_plan_id == plan_id)
        return [
            CutoverOperationResponse.model_validate(item) for item in self.session.scalars(query)
        ]

    def events(self, plan_id: uuid.UUID | None, limit: int) -> list[MigrationEventResponse]:
        query = select(MigrationEvent).order_by(MigrationEvent.occurred_at.desc()).limit(limit)
        if plan_id is not None:
            query = query.where(MigrationEvent.migration_plan_id == plan_id)
        return [MigrationEventResponse.model_validate(item) for item in self.session.scalars(query)]

    def _validation_blockers(
        self,
        item: MigrationPlan,
        policy: MigrationValidationPolicyRevision,
        report: ValidationReport,
    ) -> list[str]:
        blockers: list[str] = []
        completeness = report.actual_count / report.expected_count if report.expected_count else 0.0
        if (
            report.expected_count != item.total_expected_items
            or completeness < policy.required_completeness
        ):
            blockers.append("COMPLETENESS_FAILED")
        if report.missing_count > policy.allowed_failures:
            blockers.append("MISSING_ITEMS")
        if report.duplicate_count:
            blockers.append("DUPLICATE_ITEMS")
        if any(
            (
                report.malformed_count,
                report.non_finite_count,
                report.wrong_dimension_count,
                report.content_hash_mismatch_count,
                report.wrong_space_count,
            )
        ):
            blockers.append("TARGET_INTEGRITY_FAILED")
        if not report.index_schema_matches or not report.distance_metric_matches:
            blockers.append("TARGET_SCHEMA_MISMATCH")
        if not report.payload_integrity:
            blockers.append("PAYLOAD_INTEGRITY_FAILED")
        if policy.required_evaluation and (not report.evaluation_run_ids or not report.comparable):
            blockers.append("EVALUATION_REQUIRED")
        if report.critical_regressions > policy.critical_regressions_allowed:
            blockers.append("CRITICAL_REGRESSION")
        if (
            policy.maximum_latency_regression_ratio is not None
            and report.latency_regression_ratio is not None
            and report.latency_regression_ratio > policy.maximum_latency_regression_ratio
        ):
            blockers.append("LATENCY_POLICY_FAILED")
        # A relaxed LAB policy may permit an isolated technical cutover, but it must
        # never manufacture project-production eligibility.
        if not report.project_fit_eligible:
            blockers.append("PROJECT_FIT_NOT_ELIGIBLE")
        if not report.external_validation_satisfied:
            blockers.append("EXTERNAL_VALIDATION_NOT_SATISFIED")
        if policy.require_security_approved and not report.security_approved:
            blockers.append("SECURITY_NOT_APPROVED")
        return blockers

    def _assert_current_approval(self, approval: LifecycleApprovalRequest) -> None:
        now = _now()
        if approval.status != "APPROVED":
            raise MigrationEngineError(409, "LIFECYCLE_APPROVAL_REQUIRED", "approval is not valid")
        if approval.stale_at is not None or (
            approval.expires_at is not None and approval.expires_at <= now
        ):
            raise MigrationEngineError(409, "STALE_APPROVAL", "approval is stale or expired")

    def _assert_approval_still_current(self, item: MigrationPlan) -> None:
        approval = self.session.get(LifecycleApprovalRequest, item.lifecycle_approval_id)
        if approval is None or approval.evidence_fingerprint != item.approval_fingerprint:
            raise MigrationEngineError(409, "STALE_APPROVAL", "approval fingerprint changed")
        self._assert_current_approval(approval)

    def _assert_production_lifecycle_plan(
        self, request: MigrationPlanCreate, approval: LifecycleApprovalRequest
    ) -> None:
        if request.promotion_plan_id is None:
            raise MigrationEngineError(
                409, "PROMOTION_PLAN_REQUIRED", "production migration requires M12 plan"
            )
        plan = self.session.get(LifecyclePromotionPlan, request.promotion_plan_id)
        if (
            plan is None
            or plan.approval_request_id != approval.id
            or plan.status != "APPROVED"
            or plan.migration_class != "requires_reindex"
        ):
            raise MigrationEngineError(
                409, "PROMOTION_PLAN_MISMATCH", "M12 production plan is not eligible"
            )

    def _current_validation(self, item: MigrationPlan) -> MigrationValidationSnapshot:
        snapshot = self.session.scalar(
            select(MigrationValidationSnapshot)
            .where(
                MigrationValidationSnapshot.migration_plan_id == item.id,
                MigrationValidationSnapshot.generation == item.generation,
            )
            .order_by(MigrationValidationSnapshot.created_at.desc())
        )
        if snapshot is None:
            raise MigrationEngineError(409, "VALIDATION_REQUIRED", "validation snapshot missing")
        if snapshot.evidence.get(
            "plan_fingerprint"
        ) != item.plan_fingerprint or snapshot.evidence.get("target_identity_fingerprint") != _hash(
            item.target_identity
        ):
            raise MigrationEngineError(409, "VALIDATION_STALE", "validation target changed")
        return snapshot

    def _expect(
        self, item: MigrationPlan, expected_version: int, expected_state: MigrationState
    ) -> None:
        if item.version != expected_version:
            raise MigrationEngineError(409, "VERSION_CONFLICT", "migration version changed")
        if item.state != expected_state.value:
            raise MigrationEngineError(
                409,
                "INVALID_MIGRATION_TRANSITION",
                f"expected {expected_state.value}, found {item.state}",
            )

    def _transition(
        self,
        item: MigrationPlan,
        target: MigrationState,
        expected_version: int,
        actor: str,
        reason: str,
        event_type: str,
        *,
        operation_id: uuid.UUID | None = None,
        evidence_refs: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        if item.version != expected_version:
            raise MigrationEngineError(409, "VERSION_CONFLICT", "migration version changed")
        try:
            assert_migration_transition(item.state, target.value)
        except ValueError as error:
            raise MigrationEngineError(409, "INVALID_MIGRATION_TRANSITION", str(error)) from error
        before = item.state
        claimed = self.session.execute(
            update(MigrationPlan)
            .where(
                MigrationPlan.id == item.id,
                MigrationPlan.version == expected_version,
                MigrationPlan.state == before,
            )
            .values(state=target.value, version=expected_version + 1)
        )
        if rows_affected(claimed) != 1:
            raise MigrationEngineError(409, "VERSION_CONFLICT", "migration CAS claim lost")
        item.state = target.value
        item.version = expected_version + 1
        self._event(
            item,
            event_type,
            before,
            target.value,
            actor,
            reason,
            evidence_refs or [],
            details or {},
            operation_id=operation_id,
        )

    def _fail(
        self,
        item: MigrationPlan,
        code: str,
        message: str,
        expected_version: int,
        *,
        event_type: str,
    ) -> None:
        item.failure_code = code
        item.failure_details = {"message": message}
        self._transition(
            item,
            MigrationState.FAILED,
            expected_version,
            "migration-adapter",
            message,
            event_type,
            details=item.failure_details,
        )
        item.completed_at = _now()
        self.session.commit()
        self.session.refresh(item)

    def _event(
        self,
        item: MigrationPlan,
        event_type: str,
        before: str | None,
        after: str | None,
        actor: str,
        reason: str,
        evidence_refs: list[str],
        details: dict[str, Any],
        *,
        operation_id: uuid.UUID | None = None,
    ) -> None:
        bounded = json.loads(json.dumps(details, default=str))
        if len(json.dumps(bounded)) > 16_384:
            raise MigrationEngineError(
                422, "AUDIT_DETAILS_TOO_LARGE", "event details are unbounded"
            )
        self.session.add(
            MigrationEvent(
                migration_plan_id=item.id,
                operation_id=operation_id,
                event_type=event_type,
                before_state=before,
                after_state=after,
                actor=actor,
                policy_revision=item.migration_policy_revision,
                evidence_refs=evidence_refs[:64],
                reason=reason,
                source_identity=item.source_identity,
                target_identity=item.target_identity,
                generation=item.generation,
                change_id=str(uuid.uuid4()),
                details=bounded,
            )
        )

    def _get_plan(self, plan_id: uuid.UUID) -> MigrationPlan:
        item = self.session.get(MigrationPlan, plan_id)
        if item is None:
            raise MigrationEngineError(404, "MIGRATION_NOT_FOUND", "migration plan not found")
        return item

    def _get_operation(
        self, operation_id: uuid.UUID, plan_id: uuid.UUID
    ) -> MigrationCutoverOperation:
        item = self.session.get(MigrationCutoverOperation, operation_id)
        if item is None or item.migration_plan_id != plan_id:
            raise MigrationEngineError(404, "CUTOVER_NOT_FOUND", "cutover operation not found")
        return item

    def _plan_response(self, item: MigrationPlan) -> MigrationPlanResponse:
        return MigrationPlanResponse.model_validate(item)

    def _validation_response(self, item: MigrationValidationSnapshot) -> ValidationSnapshotResponse:
        payload = {
            key: getattr(item, key)
            for key in ValidationSnapshotResponse.model_fields
            if hasattr(item, key)
        }
        payload["evaluation_run_ids"] = [uuid.UUID(value) for value in item.evaluation_run_ids]
        payload["expected_version"] = self._get_plan(item.migration_plan_id).version
        return ValidationSnapshotResponse.model_validate(payload)
