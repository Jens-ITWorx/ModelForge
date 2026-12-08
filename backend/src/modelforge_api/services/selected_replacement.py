"""Advisory replacement preview; never approves, executes, reconciles or commits."""
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.lifecycle_contracts import ServingTransitionSelection
from modelforge_api.domain.selected_replacement import (
    ReplacementApproval,
    ReplacementBinding,
    ReplacementBlocker,
    ReplacementPreview,
)
from modelforge_api.persistence.models import (
    CapabilityContract,
    CapabilityDeployment,
    EvaluationComparison,
    ProductionExecutionApproval,
    Project,
    ProjectBinding,
    SelectedModelComparison,
)
from modelforge_api.services.evaluation import EvaluationError
from modelforge_api.services.lifecycle import LifecycleError
from modelforge_api.services.lifecycle_serving import LifecycleServing
from modelforge_api.services.serving import ServingError


class SelectedReplacementService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def preview(self, comparison_id: UUID) -> ReplacementPreview:
        with self.session.no_autoflush:
            return self._preview(comparison_id)

    def _preview(self, comparison_id: UUID) -> ReplacementPreview:
        chosen = self.session.get(SelectedModelComparison, comparison_id)
        if chosen is None:
            raise LifecycleError(404, "COMPARISON_NOT_FOUND", "Selected comparison was not found")
        current = self.session.get(CapabilityDeployment, chosen.current_deployment_id)
        candidate = self.session.get(CapabilityDeployment, chosen.candidate_deployment_id)
        contract = self.session.get(CapabilityContract, current.capability_contract_id) if current else None
        blockers = [ReplacementBlocker(code="PRODUCTION_VALIDATION_REVIEW_REQUIRED",
            message="Review actual project production validation and explicitly approve the lifecycle plan; this preview grants no production authority.")]

        def block(code: str, message: str, binding_id: UUID | None = None) -> None:
            if not any(item.code == code and item.project_binding_id == binding_id for item in blockers):
                blockers.append(ReplacementBlocker(code=code, message=message, project_binding_id=binding_id))

        if chosen.status != "completed":
            block("COMPARISON_NOT_COMPLETED", "Complete the designated consumer comparison before preparing replacement.")
        same_space = bool(current and candidate and current.embedding_space_id is not None
                          and current.embedding_space_id == candidate.embedding_space_id)
        if not same_space:
            block("SERVING_REINDEX_REQUIRED", "Changed embedding identity requires a separate validated consumer index and trusted cutover; equal dimensions do not suffice.")
        if (current is None or candidate is None or contract is None or contract.deprecated_at is not None
                or candidate.capability_contract_id != contract.id or current.id == candidate.id
                or not current.production or current.channel != "stable" or current.status != "stable"
                or candidate.production or candidate.channel != "experiment" or candidate.status != "candidate"):
            block("SERVING_SELECTION_INVALID", "Refresh the comparison: its exact current stable or nonproduction candidate is no longer available.")
        bindings = []
        comparison_ids = {}
        if contract is not None:
            rows = list(self.session.scalars(select(ProjectBinding).where(
                ProjectBinding.capability_contract_id == contract.id, ProjectBinding.channel == "stable",
                ProjectBinding.deprecated_at.is_(None)).order_by(ProjectBinding.id).limit(1001)))
            if not rows or len(rows) > 1000:
                block("SERVING_BINDINGS_UNBOUNDED", "One to 1000 affected stable bindings are required.")
            for binding in rows[:1000]:
                latest = self.session.scalar(select(SelectedModelComparison).where(
                    SelectedModelComparison.project_binding_id == binding.id
                ).order_by(SelectedModelComparison.created_at.desc(), SelectedModelComparison.id.desc()).limit(1))
                exact = bool(latest and latest.current_deployment_id == chosen.current_deployment_id
                             and latest.candidate_deployment_id == chosen.candidate_deployment_id)
                evaluated = self.session.get(EvaluationComparison, latest.evaluation_comparison_id) if latest and latest.evaluation_comparison_id else None
                eligible = bool(exact and latest and latest.status == "completed" and evaluated
                                and evaluated.comparability == "comparable" and evaluated.promotion_eligibility == "eligible"
                                and not evaluated.critical_regressions)
                project = self.session.get(Project, binding.project_id)
                bindings.append(ReplacementBinding(project_binding_id=binding.id, project_id=binding.project_id,
                    project_name=project.name if project else "Unavailable project",
                    comparison_id=latest.id if exact and latest else None,
                    comparison_status=latest.status if exact and latest else None, eligible=eligible))
                if eligible and latest:
                    comparison_ids[binding.id] = latest.id
                else:
                    block("BINDING_COMPARISON_REQUIRED", "This affected project needs its latest eligible comparison of the exact same pair.", binding.id)
                if binding.id == chosen.project_binding_id and (latest is None or latest.id != chosen.id):
                    block("SELECTED_COMPARISON_SUPERSEDED", "A newer comparison supersedes this selection; review that evidence first.", binding.id)
        approvals = []
        selection = None
        if candidate is not None and contract is not None:
            choices = list(self.session.scalars(select(ProductionExecutionApproval).where(
                ProductionExecutionApproval.deployment_candidate_id == candidate.deployment_candidate_id,
                ProductionExecutionApproval.capability_contract_id == contract.id,
                ProductionExecutionApproval.status == "approved", ProductionExecutionApproval.revoked_at.is_(None)
            ).order_by(ProductionExecutionApproval.approved_at.desc(), ProductionExecutionApproval.id.desc()).limit(101)))
            if len(choices) > 100:
                block("APPROVAL_CHOICES_UNBOUNDED", "Narrow the production approval history before continuing.")
            adapter = LifecycleServing(self.session)
            if choices:
                # Qualification helpers lock their facts. Follow the writer's lock
                # order rather than retaining an approval lock before a route lock.
                adapter.repo.lock_contract_route(contract.id)
                lock_selection = ServingTransitionSelection(current_deployment_id=chosen.current_deployment_id,
                    candidate_deployment_id=chosen.candidate_deployment_id, production_approval_id=choices[0].id,
                    expected_route_generation=contract.serving_generation,
                    comparison_ids={chosen.project_binding_id: chosen.id})
                adapter._lock_accelerators(lock_selection)
                if current is not None:
                    adapter._deployment(current.id)
                adapter._deployment(candidate.id)
            rejected = []
            for approval in choices[:100]:
                try:
                    # Reuse current production-fact validation, without invoking any write path.
                    LifecycleServing(self.session)._production_evidence(candidate, contract, approval.id)
                except (LifecycleError, ServingError, EvaluationError) as error:
                    rejected.append(error)
                    continue
                approvals.append(ReplacementApproval(id=approval.id, approved_by=approval.approved_by,
                    approved_at=approval.approved_at, evidence_fingerprint=approval.evidence_fingerprint))
            if not approvals:
                for rejection in rejected:
                    block(rejection.code, str(rejection))
                block("PRODUCTION_APPROVAL_REQUIRED", "Create or refresh the exact candidate's production execution approval.")
            if len(blockers) == 1 and approvals and comparison_ids:
                proposed = ServingTransitionSelection(current_deployment_id=chosen.current_deployment_id,
                    candidate_deployment_id=chosen.candidate_deployment_id, production_approval_id=approvals[0].id,
                    expected_route_generation=contract.serving_generation, comparison_ids=comparison_ids)
                try:
                    LifecycleServing(self.session).prepare(proposed)
                except (LifecycleError, ServingError, EvaluationError) as error:
                    block(error.code, str(error))
                else:
                    selection = proposed
        return ReplacementPreview(comparison_id=chosen.id,
            capability_contract_id=contract.id if contract else None,
            current_deployment_id=chosen.current_deployment_id, candidate_deployment_id=chosen.candidate_deployment_id,
            route_generation=contract.serving_generation if contract else None, same_embedding_space=same_space,
            affected_bindings=bindings, production_approvals=approvals, blockers=blockers, selection=selection)
