from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, cast
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.model_changes import (
    ChangeAcquisition,
    ChangeImpact,
    ChangeModelIdentity,
    ChangeProgressStep,
    ModelChangeCandidateLink,
    ModelChangeCreate,
    ModelChangeEvidenceLink,
    ModelChangeList,
    ModelChangeReject,
    ModelChangeResponse,
    ModelChangeStatus,
)
from modelforge_api.domain.selected_replacement import ReplacementPreview
from modelforge_api.persistence.model_change import ModelChangeCase
from modelforge_api.persistence.models import (
    ArtifactJob,
    ArtifactSet,
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    DiscoveryCandidateAssessment,
    DownloadPlan,
    GatewayRequest,
    LifecyclePromotionPlan,
    MigrationPlan,
    Model,
    ModelRevision,
    Project,
    ProjectBinding,
    SelectedModelComparison,
    ServiceClient,
)
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.services.evaluation import EvaluationError
from modelforge_api.services.lifecycle import LifecycleError
from modelforge_api.services.selected_replacement import SelectedReplacementService
from modelforge_api.services.serving import ServingError

ProgressState = Literal["done", "current", "upcoming", "blocked"]


class ModelChangeError(ValueError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(UTC)


def _gate(value: object) -> str:
    if not isinstance(value, dict):
        return "unknown"
    text = " ".join(
        str(value.get(key, "")) for key in ("status", "state", "verdict", "result")
    ).lower()
    if any(word in text for word in ("block", "reject", "deny", "fail", "incompat")):
        return "blocked"
    if any(
        word in text for word in ("approved", "clear", "verified", "compatible", "pass", "safe")
    ):
        return "clear"
    return "review"


class ModelChangeService:
    """User workflow over authoritative ModelForge evidence; never executes lifecycle work itself."""

    def __init__(self, session: Session, audit_context: AuditContext) -> None:
        self.session = session
        self.audit_context = audit_context

    def _error(self, code: str, message: str, status: int = 409) -> ModelChangeError:
        return ModelChangeError(code, message, status)

    def _audit(
        self,
        row: ModelChangeCase,
        action: str,
        details: dict[str, object] | None = None,
    ) -> None:
        AuditWriter(self.session, context=self.audit_context).write(
            action,
            "model_change_case",
            str(row.id),
            {
                "project_binding_id": str(row.project_binding_id),
                "current_deployment_id": str(row.current_deployment_id),
                "candidate_deployment_id": (
                    str(row.candidate_deployment_id) if row.candidate_deployment_id else None
                ),
                "status": row.status,
                "version": row.version,
                **(details or {}),
            },
        )

    def _row(self, identifier: UUID, *, lock: bool = False) -> ModelChangeCase:
        query = select(ModelChangeCase).where(ModelChangeCase.id == identifier)
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = self.session.scalar(query)
        if row is None:
            raise self._error("MODEL_CHANGE_NOT_FOUND", "Model change case was not found", 404)
        return row

    def _binding_context(
        self, binding_id: UUID
    ) -> tuple[ProjectBinding, Project, CapabilityContract, Capability]:
        binding = self.session.get(ProjectBinding, binding_id)
        project = self.session.get(Project, binding.project_id) if binding else None
        contract = (
            self.session.get(CapabilityContract, binding.capability_contract_id) if binding else None
        )
        capability = self.session.get(Capability, contract.capability_id) if contract else None
        if (
            binding is None
            or binding.deprecated_at is not None
            or binding.channel != "stable"
            or project is None
            or not project.active
            or contract is None
            or contract.deprecated_at is not None
            or capability is None
        ):
            raise self._error(
                "MODEL_CHANGE_BINDING_INVALID",
                "The selected project task is not an active stable binding",
                422,
            )
        return binding, project, contract, capability

    def _stable_deployment(self, contract_id: UUID) -> CapabilityDeployment | None:
        return self.session.scalar(
            select(CapabilityDeployment)
            .where(
                CapabilityDeployment.capability_contract_id == contract_id,
                CapabilityDeployment.production.is_(True),
                CapabilityDeployment.status == "stable",
                CapabilityDeployment.deprecated_at.is_(None),
            )
            .order_by(
                CapabilityDeployment.promoted_at.desc(),
                CapabilityDeployment.created_at.desc(),
            )
            .limit(1)
        )

    def _identity(
        self,
        *,
        model_id: UUID | None = None,
        revision_id: UUID | None = None,
        artifact_set_id: UUID | None = None,
        deployment_id: UUID | None = None,
    ) -> ChangeModelIdentity | None:
        deployment = self.session.get(CapabilityDeployment, deployment_id) if deployment_id else None
        if deployment is not None:
            artifact_set_id = deployment.artifact_set_id
        artifact = self.session.get(ArtifactSet, artifact_set_id) if artifact_set_id else None
        if artifact is not None:
            revision_id = artifact.revision_id
        revision = self.session.get(ModelRevision, revision_id) if revision_id else None
        if revision is not None:
            model_id = revision.model_id
        model = self.session.get(Model, model_id) if model_id else None
        if not any((deployment, artifact, revision, model)):
            return None
        return ChangeModelIdentity(
            model_id=model.id if model else model_id,
            display_name=model.display_name if model else None,
            revision_id=revision.id if revision else revision_id,
            resolved_commit_sha=revision.resolved_commit_sha if revision else None,
            artifact_set_id=artifact.id if artifact else artifact_set_id,
            deployment_id=deployment.id if deployment else deployment_id,
        )

    def _current_identity(self, row: ModelChangeCase) -> ChangeModelIdentity:
        identity = self._identity(deployment_id=row.current_deployment_id)
        if identity is None:
            raise self._error(
                "MODEL_CHANGE_CURRENT_IDENTITY_MISSING",
                "The exact model identity behind the current deployment is incomplete",
            )
        return identity

    def _candidate_identity(self, row: ModelChangeCase) -> ChangeModelIdentity | None:
        return self._identity(
            model_id=row.candidate_model_id,
            revision_id=row.candidate_revision_id,
            artifact_set_id=row.candidate_artifact_set_id,
            deployment_id=row.candidate_deployment_id,
        )

    def _acquisition(self, row: ModelChangeCase) -> ChangeAcquisition:
        assessment = (
            self.session.get(DiscoveryCandidateAssessment, row.discovery_assessment_id)
            if row.discovery_assessment_id
            else None
        )
        plan = self.session.get(DownloadPlan, row.download_plan_id) if row.download_plan_id else None
        job = self.session.get(ArtifactJob, row.artifact_job_id) if row.artifact_job_id else None
        storage_bytes = plan.total_size_bytes if plan else None
        if storage_bytes is None and row.candidate_artifact_set_id:
            artifact = self.session.get(ArtifactSet, row.candidate_artifact_set_id)
            storage_bytes = artifact.total_size_bytes if artifact else None
        fit = "unknown"
        if assessment is not None and isinstance(assessment.gpu_fit, dict):
            fit = str(
                assessment.gpu_fit.get("fit")
                or assessment.gpu_fit.get("status")
                or assessment.gpu_fit.get("verdict")
                or "unknown"
            )
        return ChangeAcquisition(
            discovery_assessment_id=assessment.id if assessment else None,
            security_gate=_gate(assessment.security_state) if assessment else "unknown",
            license_gate=_gate(assessment.license_state) if assessment else "unknown",
            hardware_fit=fit,
            storage_bytes=storage_bytes,
            download_plan_id=plan.id if plan else None,
            artifact_job_id=job.id if job else None,
            download_status=job.status if job else (plan.status if plan else None),
        )

    def _successful_project_request_after(
        self, binding_id: UUID, deployment_id: UUID, since: datetime | None
    ) -> bool:
        clients = list(
            self.session.scalars(
                select(ServiceClient.id).where(
                    ServiceClient.project_binding_id == binding_id,
                    ServiceClient.status == "active",
                    ServiceClient.disabled_at.is_(None),
                )
            )
        )
        if not clients:
            return False
        query = select(GatewayRequest.id).where(
            GatewayRequest.service_client_id.in_(clients),
            GatewayRequest.capability_deployment_id == deployment_id,
            GatewayRequest.status == "completed",
            GatewayRequest.finished_at.is_not(None),
        )
        if since is not None:
            query = query.where(GatewayRequest.finished_at >= since)
        return (
            self.session.scalar(query.order_by(GatewayRequest.finished_at.desc()).limit(1))
            is not None
        )

    def _preview(self, row: ModelChangeCase) -> ReplacementPreview | None:
        if row.selected_comparison_id is None:
            return None
        try:
            return SelectedReplacementService(self.session).preview(row.selected_comparison_id)
        except (EvaluationError, LifecycleError, ServingError):
            # The detailed subsystem remains authoritative. A stale preview simply keeps this
            # user projection from claiming readiness until the linked evidence is refreshed.
            return None

    def _derived_status(self, row: ModelChangeCase) -> ModelChangeStatus:
        if row.closed_at is not None and row.status in {"rolled_back", "rejected"}:
            return cast(ModelChangeStatus, row.status)
        binding, _project, contract, _capability = self._binding_context(row.project_binding_id)
        lifecycle = (
            self.session.get(LifecyclePromotionPlan, row.lifecycle_plan_id)
            if row.lifecycle_plan_id
            else None
        )
        if lifecycle is not None and lifecycle.status == "ROLLED_BACK":
            return "rolled_back"
        stable = self._stable_deployment(contract.id)
        if row.candidate_deployment_id and stable and stable.id == row.candidate_deployment_id:
            since = stable.promoted_at or row.activated_at or row.updated_at
            if self._successful_project_request_after(binding.id, stable.id, since):
                return "checked"
            return "active"
        if lifecycle is not None and lifecycle.status == "COMMITTED":
            return "active"
        if lifecycle is not None and lifecycle.status == "APPROVED":
            return "ready_to_activate"
        comparison = (
            self.session.get(SelectedModelComparison, row.selected_comparison_id)
            if row.selected_comparison_id
            else None
        )
        if comparison is not None:
            if comparison.status == "completed":
                preview = self._preview(row)
                if preview is not None and not preview.same_embedding_space:
                    return "migration_required"
                if preview is not None and preview.selection is not None:
                    return "ready_to_activate"
                return "comparison_available"
            if comparison.status in {"pending", "running", "cancel_requested"}:
                return "tested"
        if row.candidate_deployment_id:
            return "ready_to_test"
        job = self.session.get(ArtifactJob, row.artifact_job_id) if row.artifact_job_id else None
        if job is not None and job.status == "completed":
            return "downloaded"
        plan = self.session.get(DownloadPlan, row.download_plan_id) if row.download_plan_id else None
        if plan is not None and plan.status == "completed":
            return "downloaded"
        assessment = (
            self.session.get(DiscoveryCandidateAssessment, row.discovery_assessment_id)
            if row.discovery_assessment_id
            else None
        )
        if assessment is not None and assessment.status.lower() not in {
            "blocked",
            "rejected",
            "failed",
        }:
            return "source_checked"
        if any((row.candidate_model_id, row.candidate_revision_id, row.candidate_artifact_set_id)):
            return "found"
        return "searching"

    def _impact(self, row: ModelChangeCase) -> ChangeImpact:
        _binding, project, _contract, _capability = self._binding_context(row.project_binding_id)
        affected = [project.name]
        blockers: list[str] = []
        migration_required = False
        migration_kind = "none"
        rollback_available = bool(row.candidate_deployment_id)
        preview = self._preview(row)
        if preview is not None:
            affected = list(dict.fromkeys(item.project_name for item in preview.affected_bindings)) or affected
            blockers = list(dict.fromkeys(item.message for item in preview.blockers))
            migration_required = not preview.same_embedding_space
            migration_kind = "reindex" if migration_required else "none"
            rollback_available = preview.current_deployment_id is not None
        migration = (
            self.session.get(MigrationPlan, row.migration_plan_id) if row.migration_plan_id else None
        )
        if migration is not None:
            migration_kind = str(migration.migration_class).lower()
            migration_required = migration_kind not in {"transparent", "none"}
        lifecycle = (
            self.session.get(LifecyclePromotionPlan, row.lifecycle_plan_id)
            if row.lifecycle_plan_id
            else None
        )
        downtime = False
        application_change = False
        if lifecycle is not None:
            details = lifecycle.impact_analysis if isinstance(lifecycle.impact_analysis, dict) else {}
            downtime = bool(details.get("downtime_expected", details.get("downtime", False)))
            application_change = str(lifecycle.migration_class).lower() == "schema_breaking"
            rollback_available = bool(lifecycle.rollback_target_ref)
            if lifecycle.project_consumers:
                affected = list(dict.fromkeys([*affected, *lifecycle.project_consumers]))
        return ChangeImpact(
            affected_projects=affected,
            affected_project_count=len(affected),
            application_change_required=application_change,
            migration_required=migration_required,
            migration_kind=migration_kind,
            downtime_expected=downtime,
            rollback_available=rollback_available,
            blockers=blockers,
        )

    def _next_action(self, status: ModelChangeStatus) -> str:
        return {
            "searching": "Kandidaat zoeken",
            "found": "Bron controleren",
            "source_checked": "Downloaden voor test",
            "downloaded": "Klaarzetten om te testen",
            "ready_to_test": "Test uitvoeren",
            "tested": "Vergelijk met huidig model",
            "comparison_available": "Voorbereiden om te wisselen",
            "migration_required": "Herindexering of migratie voorbereiden",
            "ready_to_activate": "Veilig activeren",
            "active": "Gezondheid controleren",
            "checked": "Geen actie nodig",
            "rolled_back": "Afgerond — teruggerold",
            "rejected": "Afgerond — afgewezen",
        }[status]

    def _progress(self, status: ModelChangeStatus) -> list[ChangeProgressStep]:
        labels = [
            ("candidate", "Kandidaat"),
            ("source", "Broncontrole"),
            ("download", "Download"),
            ("test", "Test"),
            ("compare", "Vergelijking"),
            ("impact", "Impact & migratie"),
            ("activate", "Activeren"),
            ("verify", "Controle"),
        ]
        rank = {
            "searching": 0,
            "found": 0,
            "source_checked": 1,
            "downloaded": 2,
            "ready_to_test": 3,
            "tested": 4,
            "comparison_available": 5,
            "migration_required": 5,
            "ready_to_activate": 6,
            "active": 7,
            "checked": 8,
            "rolled_back": 8,
            "rejected": 8,
        }[status]
        steps: list[ChangeProgressStep] = []
        for index, (key, label) in enumerate(labels):
            state: ProgressState = (
                "done"
                if index < rank
                else "current"
                if index == rank and rank < len(labels)
                else "upcoming"
            )
            if status == "migration_required" and key == "impact":
                state = "blocked"
            steps.append(ChangeProgressStep(key=key, label=label, state=state))
        return steps

    def _response(self, row: ModelChangeCase) -> ModelChangeResponse:
        binding, project, contract, capability = self._binding_context(row.project_binding_id)
        status = self._derived_status(row)
        return ModelChangeResponse(
            id=row.id,
            project_binding_id=binding.id,
            project_id=project.id,
            project_key=project.key,
            project_name=project.name,
            capability=f"{capability.key}@{contract.version}",
            status=status,
            stored_status=cast(ModelChangeStatus, row.status),
            status_reason=row.status_reason,
            version=row.version,
            current=self._current_identity(row),
            candidate=self._candidate_identity(row),
            acquisition=self._acquisition(row),
            selected_comparison_id=row.selected_comparison_id,
            migration_plan_id=row.migration_plan_id,
            lifecycle_plan_id=row.lifecycle_plan_id,
            impact=self._impact(row),
            next_action=self._next_action(status),
            progress=self._progress(status),
            created_by=row.created_by,
            updated_by=row.updated_by,
            activated_at=row.activated_at,
            checked_at=row.checked_at,
            closed_at=row.closed_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
        )

    def _remember_derived_status(self, row: ModelChangeCase) -> None:
        status = self._derived_status(row)
        if status != row.status:
            row.status = status
            row.status_reason = self._next_action(status)

    def create(self, request: ModelChangeCreate) -> ModelChangeResponse:
        binding, project, contract, capability = self._binding_context(request.project_binding_id)
        self.session.scalar(
            select(ProjectBinding).where(ProjectBinding.id == binding.id).with_for_update()
        )
        existing = self.session.scalar(
            select(ModelChangeCase).where(
                ModelChangeCase.project_binding_id == binding.id,
                ModelChangeCase.closed_at.is_(None),
            )
        )
        if existing is not None:
            return self._response(existing)
        current = self._stable_deployment(contract.id)
        if current is None:
            raise self._error(
                "MODEL_CHANGE_CURRENT_UNAVAILABLE",
                "No healthy stable model deployment is available for this project task",
                422,
            )
        row = ModelChangeCase(
            project_binding_id=binding.id,
            current_deployment_id=current.id,
            status="searching",
            status_reason=request.reason,
            version=1,
            created_by=self.audit_context.actor_id,
            updated_by=self.audit_context.actor_id,
            context={
                "project_id": str(project.id),
                "project_key": project.key,
                "capability": f"{capability.key}@{contract.version}",
                "reason": request.reason,
            },
        )
        self.session.add(row)
        try:
            self.session.flush()
            self._audit(row, "MODEL_CHANGE_CASE_CREATED")
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise self._error(
                "MODEL_CHANGE_ALREADY_OPEN",
                "Another model change is already open for this project task",
            ) from exc
        self.session.refresh(row)
        return self._response(row)

    def get(self, identifier: UUID) -> ModelChangeResponse:
        return self._response(self._row(identifier))

    def list(
        self,
        *,
        project_key: str | None = None,
        status: str | None = None,
        project_binding_id: UUID | None = None,
        open_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> ModelChangeList:
        if not 1 <= limit <= 200:
            raise self._error("MODEL_CHANGE_PAGE_INVALID", "Limit must be between 1 and 200", 422)
        if offset < 0:
            raise self._error("MODEL_CHANGE_OFFSET_INVALID", "Offset must be zero or greater", 422)
        query = select(ModelChangeCase)
        if project_key:
            query = (
                query.join(ProjectBinding, ProjectBinding.id == ModelChangeCase.project_binding_id)
                .join(Project, Project.id == ProjectBinding.project_id)
                .where(Project.key == project_key)
            )
        if status:
            query = query.where(ModelChangeCase.status == status)
        if project_binding_id is not None:
            query = query.where(ModelChangeCase.project_binding_id == project_binding_id)
        if open_only:
            query = query.where(ModelChangeCase.closed_at.is_(None))
        total = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = self.session.scalars(
            query.order_by(ModelChangeCase.updated_at.desc(), ModelChangeCase.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
        return ModelChangeList(items=[self._response(row) for row in rows], total=total)

    def link_candidate(
        self, identifier: UUID, request: ModelChangeCandidateLink
    ) -> ModelChangeResponse:
        row = self._row(identifier, lock=True)
        if row.closed_at is not None:
            raise self._error("MODEL_CHANGE_CLOSED", "This model change is already closed")
        if row.version != request.expected_version:
            raise self._error("MODEL_CHANGE_VERSION_CONFLICT", "Refresh the change before editing it")
        _binding, _project, contract, _capability = self._binding_context(row.project_binding_id)
        deployment = (
            self.session.get(CapabilityDeployment, request.candidate_deployment_id)
            if request.candidate_deployment_id
            else None
        )
        if deployment is not None and (
            deployment.capability_contract_id != contract.id
            or deployment.id == row.current_deployment_id
            or deployment.production
            or deployment.channel not in {"experiment", "lab", "candidate"}
            or deployment.status not in {"candidate", "approved", "lab_ready"}
            or deployment.deprecated_at is not None
        ):
            raise self._error(
                "MODEL_CHANGE_CANDIDATE_DEPLOYMENT_INVALID",
                "The candidate deployment is not a safe non-production target for this project task",
                422,
            )

        artifact_set_id = request.candidate_artifact_set_id or (
            deployment.artifact_set_id if deployment else None
        )
        plan = self.session.get(DownloadPlan, request.download_plan_id) if request.download_plan_id else None
        if plan is not None:
            if artifact_set_id is not None and plan.artifact_set_id != artifact_set_id:
                raise self._error(
                    "MODEL_CHANGE_DOWNLOAD_MISMATCH", "Download plan belongs to another candidate", 422
                )
            artifact_set_id = plan.artifact_set_id
        job = self.session.get(ArtifactJob, request.artifact_job_id) if request.artifact_job_id else None
        if job is not None:
            if plan is None:
                plan = self.session.get(DownloadPlan, job.plan_id)
            if plan is None or job.plan_id != plan.id or (
                artifact_set_id is not None and plan.artifact_set_id != artifact_set_id
            ):
                raise self._error(
                    "MODEL_CHANGE_JOB_MISMATCH", "Download job belongs to another candidate", 422
                )
            artifact_set_id = plan.artifact_set_id

        artifact = self.session.get(ArtifactSet, artifact_set_id) if artifact_set_id else None
        if artifact_set_id and artifact is None:
            raise self._error("MODEL_CHANGE_ARTIFACT_NOT_FOUND", "Candidate artifact set was not found", 404)
        revision_id = request.candidate_revision_id or (artifact.revision_id if artifact else None)
        revision = self.session.get(ModelRevision, revision_id) if revision_id else None
        if revision_id and revision is None:
            raise self._error("MODEL_CHANGE_REVISION_NOT_FOUND", "Candidate version was not found", 404)
        model_id = request.candidate_model_id or (revision.model_id if revision else None)
        model = self.session.get(Model, model_id) if model_id else None
        if model_id and model is None:
            raise self._error("MODEL_CHANGE_MODEL_NOT_FOUND", "Candidate model was not found", 404)
        if revision and model_id and revision.model_id != model_id:
            raise self._error(
                "MODEL_CHANGE_IDENTITY_MISMATCH", "Candidate version belongs to another model", 422
            )
        if artifact and revision_id and artifact.revision_id != revision_id:
            raise self._error(
                "MODEL_CHANGE_IDENTITY_MISMATCH", "Candidate files belong to another version", 422
            )

        assessment = (
            self.session.get(DiscoveryCandidateAssessment, request.discovery_assessment_id)
            if request.discovery_assessment_id
            else None
        )
        if request.discovery_assessment_id and assessment is None:
            raise self._error(
                "MODEL_CHANGE_ASSESSMENT_NOT_FOUND", "Candidate source review was not found", 404
            )
        if assessment is not None:
            if assessment.model_id is not None and model_id is not None and assessment.model_id != model_id:
                raise self._error(
                    "MODEL_CHANGE_ASSESSMENT_MISMATCH", "Source review belongs to another model", 422
                )
            if revision is not None and assessment.resolved_commit_sha != revision.resolved_commit_sha:
                raise self._error(
                    "MODEL_CHANGE_ASSESSMENT_MISMATCH",
                    "Source review belongs to another exact version",
                    422,
                )

        row.candidate_model_id = model_id
        row.candidate_revision_id = revision_id
        row.candidate_artifact_set_id = artifact_set_id
        row.candidate_deployment_id = (
            deployment.id if deployment else request.candidate_deployment_id or row.candidate_deployment_id
        )
        row.discovery_assessment_id = (
            assessment.id if assessment else request.discovery_assessment_id or row.discovery_assessment_id
        )
        row.download_plan_id = plan.id if plan else request.download_plan_id or row.download_plan_id
        row.artifact_job_id = job.id if job else request.artifact_job_id or row.artifact_job_id
        row.version += 1
        row.updated_by = self.audit_context.actor_id
        self._remember_derived_status(row)
        self._audit(row, "MODEL_CHANGE_CANDIDATE_LINKED")
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)

    def link_evidence(
        self, identifier: UUID, request: ModelChangeEvidenceLink
    ) -> ModelChangeResponse:
        row = self._row(identifier, lock=True)
        if row.closed_at is not None:
            raise self._error("MODEL_CHANGE_CLOSED", "This model change is already closed")
        if row.version != request.expected_version:
            raise self._error("MODEL_CHANGE_VERSION_CONFLICT", "Refresh the change before editing it")
        binding, project, _contract, _capability = self._binding_context(row.project_binding_id)
        comparison = (
            self.session.get(SelectedModelComparison, request.selected_comparison_id)
            if request.selected_comparison_id
            else None
        )
        if request.selected_comparison_id:
            if comparison is None:
                raise self._error("MODEL_CHANGE_COMPARISON_NOT_FOUND", "Comparison was not found", 404)
            if (
                comparison.project_binding_id != binding.id
                or comparison.current_deployment_id != row.current_deployment_id
                or row.candidate_deployment_id is None
                or comparison.candidate_deployment_id != row.candidate_deployment_id
            ):
                raise self._error(
                    "MODEL_CHANGE_COMPARISON_MISMATCH",
                    "Comparison does not belong to this project and exact current/candidate pair",
                    422,
                )

        migration = (
            self.session.get(MigrationPlan, request.migration_plan_id)
            if request.migration_plan_id
            else None
        )
        if request.migration_plan_id:
            if migration is None:
                raise self._error("MODEL_CHANGE_MIGRATION_NOT_FOUND", "Migration plan was not found", 404)
            if migration.project_binding_id != binding.id or migration.project_id != project.id:
                raise self._error(
                    "MODEL_CHANGE_MIGRATION_MISMATCH", "Migration plan belongs to another project task", 422
                )
            if row.candidate_deployment_id:
                candidate = self.session.get(CapabilityDeployment, row.candidate_deployment_id)
                if (
                    candidate
                    and candidate.embedding_space_id
                    and migration.target_space_id != candidate.embedding_space_id
                ):
                    raise self._error(
                        "MODEL_CHANGE_MIGRATION_MISMATCH",
                        "Migration target does not match the candidate embedding space",
                        422,
                    )

        lifecycle = (
            self.session.get(LifecyclePromotionPlan, request.lifecycle_plan_id)
            if request.lifecycle_plan_id
            else None
        )
        if request.lifecycle_plan_id:
            if lifecycle is None:
                raise self._error("MODEL_CHANGE_LIFECYCLE_NOT_FOUND", "Activation plan was not found", 404)
            if (
                row.candidate_deployment_id is None
                or lifecycle.candidate_deployment_id != row.candidate_deployment_id
            ):
                raise self._error(
                    "MODEL_CHANGE_LIFECYCLE_MISMATCH", "Activation plan belongs to another candidate", 422
                )
            if (
                str(project.id) not in {str(value) for value in lifecycle.project_consumers}
                and project.name not in lifecycle.project_consumers
            ):
                impacted = lifecycle.impact_analysis if isinstance(lifecycle.impact_analysis, dict) else {}
                project_ids = impacted.get("project_ids", [])
                project_refs = (
                    {str(value) for value in project_ids} if isinstance(project_ids, list) else set()
                )
                if project_refs and str(project.id) not in project_refs:
                    raise self._error(
                        "MODEL_CHANGE_LIFECYCLE_MISMATCH",
                        "Activation plan does not affect this project",
                        422,
                    )

        if comparison is not None:
            row.selected_comparison_id = comparison.id
        if migration is not None:
            row.migration_plan_id = migration.id
        if lifecycle is not None:
            row.lifecycle_plan_id = lifecycle.id
        row.version += 1
        row.updated_by = self.audit_context.actor_id
        self._remember_derived_status(row)
        self._audit(row, "MODEL_CHANGE_EVIDENCE_LINKED")
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)

    def refresh(self, identifier: UUID, expected_version: int) -> ModelChangeResponse:
        row = self._row(identifier, lock=True)
        if row.version != expected_version:
            raise self._error("MODEL_CHANGE_VERSION_CONFLICT", "Refresh the change before updating status")
        before = row.status
        derived = self._derived_status(row)
        if derived != row.status:
            row.status = derived
            row.status_reason = self._next_action(derived)
            row.version += 1
            row.updated_by = self.audit_context.actor_id
            if derived in {"active", "checked"} and row.activated_at is None:
                row.activated_at = _now()
            if derived == "checked" and row.checked_at is None:
                row.checked_at = _now()
            if derived == "rolled_back":
                row.closed_at = _now()
            self._audit(row, "MODEL_CHANGE_STATUS_REFRESHED", {"from": before, "to": derived})
            self.session.commit()
            self.session.refresh(row)
        return self._response(row)

    def reject(self, identifier: UUID, request: ModelChangeReject) -> ModelChangeResponse:
        row = self._row(identifier, lock=True)
        if row.version != request.expected_version:
            raise self._error("MODEL_CHANGE_VERSION_CONFLICT", "Refresh the change before rejecting it")
        if row.closed_at is not None:
            return self._response(row)
        if self._derived_status(row) in {"active", "checked"}:
            raise self._error(
                "MODEL_CHANGE_ALREADY_ACTIVE",
                "An active change must be rolled back through the controlled lifecycle flow",
            )
        row.status = "rejected"
        row.status_reason = request.reason
        row.closed_at = _now()
        row.updated_by = self.audit_context.actor_id
        row.version += 1
        self._audit(row, "MODEL_CHANGE_CASE_REJECTED", {"reason": request.reason})
        self.session.commit()
        self.session.refresh(row)
        return self._response(row)
