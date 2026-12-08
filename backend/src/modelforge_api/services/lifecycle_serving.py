"""Transaction-only serving adapter for approved lifecycle plans.

This adapter never commits, invokes inference, or changes a consumer index.
The lifecycle engine owns the approval, journal, transaction and rollback.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, NoReturn
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from modelforge_api.domain.lifecycle_contracts import (
    ServingTransitionContract,
    ServingTransitionSelection,
)
from modelforge_api.domain.serving import ProductionApprovalCreate, SupplyChainReview
from modelforge_api.persistence.models import (
    Accelerator,
    ArtifactSet,
    CapabilityContract,
    CapabilityDeployment,
    CapabilityExperimentRoute,
    CapabilityResourceEnvelope,
    ComputeNode,
    DeploymentCandidate,
    EvaluationComparison,
    EvaluationRun,
    ProductionExecutionApproval,
    Project,
    ProjectBinding,
    ProjectFitEvidence,
    ResidencyAllocation,
    RuntimeCompatibilityAssessment,
    RuntimeProbe,
    SelectedModelComparison,
    ServiceClient,
)
from modelforge_api.persistence.serving_repository import ServingRepository
from modelforge_api.services.audit import AuditContext
from modelforge_api.services.manifest_registry import ManifestRegistry
from modelforge_api.services.selected_model_comparison import SelectedModelComparisonService
from modelforge_api.services.serving import ServingService
from modelforge_api.settings import get_settings


def _fail(code: str, message: str) -> NoReturn:
    # The parent service imports this adapter; defer its public boundary error.
    from modelforge_api.services.lifecycle import LifecycleError

    raise LifecycleError(409, code, message)


def _json(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC).isoformat() if value.tzinfo is None else value.astimezone(UTC).isoformat()
    return str(value) if isinstance(value, UUID) else value


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    default=_json, allow_nan=False).encode()).hexdigest()


ROUTE_FIELDS = (
    "id", "capability_contract_id", "deployment_candidate_id", "production_approval_id",
    "execution_approval_id", "embedding_space_id", "artifact_set_id", "runtime_profile_id",
    "compute_node_id", "accelerator_id", "channel", "status", "production", "routing_weight",
    "fallback_policy", "residency_policy", "keep_warm_seconds", "max_concurrency", "max_queue_depth",
    "config_fingerprint", "provenance", "rollback_policy", "promoted_at", "draining_at", "deprecated_at",
)


class LifecycleServing:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.repo = ServingRepository(session)

    @staticmethod
    def route_snapshot(row: CapabilityDeployment) -> dict[str, Any]:
        return {field: _json(getattr(row, field)) for field in ROUTE_FIELDS}

    def _deployment(self, identifier: UUID) -> CapabilityDeployment:
        row = self.session.get(CapabilityDeployment, identifier, with_for_update=True, populate_existing=True)
        if row is None:
            _fail("SERVING_TARGET_MISSING", "exact serving deployment is unavailable")
        return row

    def _lock_accelerators(self, selection: ServingTransitionSelection) -> None:
        node_ids = list(self.session.scalars(select(CapabilityDeployment.compute_node_id).where(
            CapabilityDeployment.id.in_((selection.current_deployment_id, selection.candidate_deployment_id)))))
        # Hardware inventory flushes compute_nodes before updating accelerators.
        # Native admission does not acquire a node lock while holding its accelerator.
        self.session.scalars(select(ComputeNode).where(ComputeNode.id.in_(node_ids)).order_by(
            ComputeNode.id).with_for_update().execution_options(populate_existing=True)).all()
        identifiers = list(self.session.scalars(select(CapabilityDeployment.accelerator_id).where(
            CapabilityDeployment.id.in_((selection.current_deployment_id, selection.candidate_deployment_id)))))
        self.session.scalars(select(Accelerator).where(Accelerator.id.in_(identifiers)).order_by(
            Accelerator.id).with_for_update()).all()

    def _bindings(self, contract_id: UUID) -> dict[str, dict[str, Any]]:
        # Lock even deprecated bindings: a concurrent reactivation changes the blast radius.
        bindings = list(self.session.scalars(select(ProjectBinding).where(
            ProjectBinding.capability_contract_id == contract_id
        ).order_by(ProjectBinding.id).with_for_update().execution_options(populate_existing=True)))
        result = {}
        for binding in bindings:
            project = self.session.get(Project, binding.project_id, with_for_update=True, populate_existing=True)
            clients = list(self.session.scalars(select(ServiceClient).where(
                ServiceClient.project_binding_id == binding.id
            ).order_by(ServiceClient.id).with_for_update().execution_options(populate_existing=True)))
            if binding.channel != "stable" or binding.deprecated_at is not None:
                continue
            if project is None:
                _fail("SERVING_BINDING_MISSING", "binding project disappeared")
            result[str(binding.id)] = {
                "project_id": str(binding.project_id), "project_active": project.active,
                "priority": binding.priority, "optional": binding.optional,
                "fallback_policy": binding.fallback_policy, "migration_support": binding.migration_support,
                "slo": binding.slo, "benchmark_requirements": binding.benchmark_requirements,
                "clients": [{"id": str(client.id), "status": client.status,
                             "disabled_at": _json(client.disabled_at),
                             "capabilities": client.allowed_capabilities} for client in clients],
            }
        if not result or len(result) > 1000:
            _fail("SERVING_BINDINGS_UNBOUNDED", "transition requires one to 1000 exact stable bindings")
        return result

    def _experiment_routes(self, candidate_id: UUID) -> dict[str, dict[str, Any]]:
        return {str(row.id): {"route_key": row.route_key, "status": row.status,
                             "capability_contract_id": str(row.capability_contract_id)}
                for row in self.session.scalars(select(CapabilityExperimentRoute).where(
                    CapabilityExperimentRoute.capability_deployment_id == candidate_id
                ).order_by(CapabilityExperimentRoute.id).with_for_update().execution_options(populate_existing=True))}

    def prepare(self, selection: ServingTransitionSelection) -> ServingTransitionContract:
        # Obtain the contract before any deployment locks to match other route writers.
        candidate_ref = self.session.get(CapabilityDeployment, selection.candidate_deployment_id)
        if candidate_ref is None:
            _fail("SERVING_TARGET_MISSING", "candidate deployment is unavailable")
        contract = self.repo.lock_contract_route(candidate_ref.capability_contract_id)
        if contract is None or contract.deprecated_at is not None:
            _fail("SERVING_CONTRACT_UNAVAILABLE", "capability contract is unavailable")
        if contract.serving_generation != selection.expected_route_generation:
            _fail("SERVING_ROUTE_CHANGED", "stable route generation changed after selection")
        # Match inventory node->accelerator and admission accelerator->residency/binding.
        self._lock_accelerators(selection)
        current = self._deployment(selection.current_deployment_id)
        candidate = self._deployment(selection.candidate_deployment_id)
        if (current.id == candidate.id or current.capability_contract_id != contract.id
                or not current.production or current.status != "stable" or current.channel != "stable"
                or candidate.production or candidate.status != "candidate" or candidate.channel != "experiment"):
            _fail("SERVING_SELECTION_INVALID", "exact stable current and nonproduction candidate are required")
        if current.embedding_space_id is None or current.embedding_space_id != candidate.embedding_space_id:
            _fail("SERVING_REINDEX_REQUIRED", "changed embedding identity requires trusted consumer reindex and cutover")
        experiment_routes = self._experiment_routes(candidate.id)
        bindings = self._bindings(contract.id)
        if set(bindings) != {str(identifier) for identifier in selection.comparison_ids}:
            _fail("SERVING_BINDING_EVIDENCE_REQUIRED", "every affected stable binding requires its own comparison")
        if len(set(selection.comparison_ids.values())) != len(bindings):
            _fail("SERVING_COMPARISON_REUSED", "one project comparison cannot authorize another binding")
        comparison_service = SelectedModelComparisonService(self.session, AuditContext("system", "lifecycle-serving"))
        evidence = {}
        for binding_id, comparison_id in sorted(selection.comparison_ids.items(), key=lambda item: str(item[0])):
            comparison = self.session.get(SelectedModelComparison, comparison_id, with_for_update=True, populate_existing=True)
            latest = self.session.scalar(select(SelectedModelComparison.id).where(
                SelectedModelComparison.project_binding_id == binding_id
            ).order_by(SelectedModelComparison.created_at.desc(), SelectedModelComparison.id.desc()).limit(1))
            if (comparison is None or comparison.status != "completed" or comparison.id != latest
                    or comparison.project_binding_id != binding_id
                    or comparison.current_deployment_id != current.id or comparison.candidate_deployment_id != candidate.id
                    or comparison.finished_at is None or comparison.result_digest is None):
                _fail("SERVING_COMPARISON_STALE", "latest completed exact current/candidate comparison is required")
            comparison_service._revalidate(comparison)
            evaluated = self.session.get(EvaluationComparison, comparison.evaluation_comparison_id)
            if (evaluated is None or evaluated.comparability != "comparable"
                    or evaluated.promotion_eligibility != "eligible" or evaluated.critical_regressions
                    or evaluated.baseline_run_id != comparison.baseline_run_id
                    or evaluated.candidate_run_id != comparison.candidate_run_id):
                _fail("SERVING_COMPARISON_NOT_ELIGIBLE", "project comparison does not qualify replacement")
            for run_id in (comparison.baseline_run_id, comparison.candidate_run_id):
                run = self.session.get(EvaluationRun, run_id)
                if run is None or run.status != "completed" or run.error_count or run.completed_cases != run.expected_cases:
                    _fail("SERVING_RUN_NOT_COMPLETE", "both comparison legs must be complete and error-free")
            fit = self.session.scalar(select(ProjectFitEvidence).where(
                ProjectFitEvidence.project_binding_id == binding_id,
                ProjectFitEvidence.capability_deployment_id == candidate.id,
            ).order_by(ProjectFitEvidence.created_at.desc(), ProjectFitEvidence.id.desc()).limit(1)
                .with_for_update().execution_options(populate_existing=True))
            if fit is not None and (fit.recommendation != "PROMOTION_ELIGIBLE"
                    or fit.production_validation != "SATISFIED" or fit.engineering_integration != "PASS"
                    or fit.critical_errors or fit.blockers or fit.case_count < 1):
                _fail("SERVING_PROJECT_FIT_BLOCKED", "latest exact binding/candidate project-fit evidence blocks production")
            evidence[str(binding_id)] = {"id": str(comparison.id), "pins": comparison.pins,
                "result_digest": comparison.result_digest, "evaluation_comparison_id": str(evaluated.id),
                "baseline_run_id": str(evaluated.baseline_run_id), "candidate_run_id": str(evaluated.candidate_run_id),
                "project_fit": ({"id": str(fit.id), "evidence_digest": fit.evidence_digest,
                    "record_digest": digest({column.name: _json(getattr(fit, column.name))
                                             for column in fit.__table__.columns})} if fit is not None else None),
                "evaluation_digest": digest({column.name: _json(getattr(evaluated, column.name))
                                             for column in evaluated.__table__.columns})}
        approval = self._production_evidence(candidate, contract, selection.production_approval_id)
        return ServingTransitionContract(selection=selection, capability_contract_id=contract.id,
            current=self.route_snapshot(current), candidate=self.route_snapshot(candidate),
            experiment_routes=experiment_routes,
            bindings=bindings, comparisons=evidence, production_approval_fingerprint=approval.evidence_fingerprint)

    def _production_evidence(self, candidate: CapabilityDeployment, contract: CapabilityContract,
                             approval_id: UUID) -> ProductionExecutionApproval:
        approval = self.session.get(ProductionExecutionApproval, approval_id,
                                    with_for_update=True, populate_existing=True)
        if (approval is None or approval.status != "approved" or approval.revoked_at is not None
                or approval.deployment_candidate_id != candidate.deployment_candidate_id
                or approval.capability_contract_id != contract.id
                or approval.artifact_set_id != candidate.artifact_set_id
                or approval.runtime_profile_id != candidate.runtime_profile_id
                or approval.compute_node_id != candidate.compute_node_id):
            _fail("SERVING_PRODUCTION_APPROVAL_INVALID", "exact current production execution approval is required")
        # Immutable identity fields are already sealed. Mutable qualification/revocation
        # fields must remain locked until the containing lifecycle transaction commits.
        source = self.session.get(DeploymentCandidate, candidate.deployment_candidate_id,
                                  with_for_update=True, populate_existing=True)
        if source is None:
            _fail("SERVING_TARGET_MISSING", "candidate provenance disappeared")
        self.session.get(RuntimeProbe, source.runtime_probe_id, with_for_update=True, populate_existing=True)
        self.session.get(RuntimeCompatibilityAssessment, source.compatibility_assessment_id,
                         with_for_update=True, populate_existing=True)
        self.session.get(ArtifactSet, candidate.artifact_set_id, with_for_update=True, populate_existing=True)
        self.session.get(ComputeNode, candidate.compute_node_id, with_for_update=True, populate_existing=True)
        for artifact in self.repo.set_artifacts(candidate.artifact_set_id):
            self.session.refresh(artifact, with_for_update=True)
        # Reuse the existing production validation engine, without its create/promote commits.
        settings = get_settings()
        serving = ServingService(self.session, settings, ManifestRegistry(settings.config_root), None)
        facts, _, probe, _, _ = serving._approval_facts(candidate.deployment_candidate_id, contract,
            ProductionApprovalCreate(capability="rag.embedding", contract_version=1,
                approved_by=approval.approved_by, reason=approval.reason,
                supply_chain_review=SupplyChainReview.model_validate(approval.supply_chain_evidence),
                deployment_config=approval.deployment_config))
        if digest(facts) != approval.evidence_fingerprint:
            _fail("SERVING_PRODUCTION_APPROVAL_STALE", "production probe or supply-chain evidence changed")
        envelope = self.session.scalar(select(CapabilityResourceEnvelope).where(
            CapabilityResourceEnvelope.capability_deployment_id == candidate.id
        ).with_for_update().execution_options(populate_existing=True))
        if envelope is None or envelope.stale or envelope.runtime_probe_id != probe.id:
            _fail("SERVING_ENVELOPE_STALE", "candidate requires its exact current measured envelope")
        residency = self.session.scalar(select(ResidencyAllocation).where(
            ResidencyAllocation.capability_deployment_id == candidate.id
        ).with_for_update().execution_options(populate_existing=True))
        if (residency is None or residency.compute_node_id != candidate.compute_node_id
                or residency.accelerator_id != candidate.accelerator_id
                or residency.state not in {"cold", "ready", "warm"}):
            _fail("SERVING_RESIDENCY_UNAVAILABLE", "candidate has no settled schedulable runtime residency")
        return approval

    def validate(self, payload: dict[str, Any]) -> ServingTransitionContract:
        expected = ServingTransitionContract.model_validate(payload)
        actual = self.prepare(expected.selection)
        if actual != expected:
            _fail("SERVING_PLAN_STALE", "approved serving identities or affected bindings changed")
        return expected

    def _generation(self, contract_id: UUID, expected: int) -> None:
        changed = self.session.execute(update(CapabilityContract).where(
            CapabilityContract.id == contract_id, CapabilityContract.serving_generation == expected
        ).values(serving_generation=expected + 1).returning(CapabilityContract.id)).scalar_one_or_none()
        if changed is None:
            _fail("SERVING_ROUTE_CHANGED", "stable route generation changed concurrently")

    @staticmethod
    def after(contract: ServingTransitionContract, changed_at: str) -> tuple[dict[str, Any], dict[str, Any]]:
        old = {**contract.current, "status": "draining", "draining_at": changed_at, "routing_weight": 0}
        new = {**contract.candidate, "status": "stable", "channel": "stable", "production": True,
               "production_approval_id": str(contract.selection.production_approval_id),
               "promoted_at": changed_at, "routing_weight": 100}
        return old, new

    def switch(self, payload: dict[str, Any], changed_at: str) -> None:
        contract = self.validate(payload)
        self._generation(contract.capability_contract_id, contract.selection.expected_route_generation)
        current = self._deployment(contract.selection.current_deployment_id)
        candidate = self._deployment(contract.selection.candidate_deployment_id)
        current.status, current.draining_at = "draining", datetime.fromisoformat(changed_at)
        current.routing_weight = 0
        self.session.flush()  # Release the one-stable partial unique index before activating the next.
        candidate.status, candidate.channel, candidate.production = "stable", "stable", True
        candidate.production_approval_id = contract.selection.production_approval_id
        candidate.routing_weight = 100
        candidate.promoted_at = datetime.fromisoformat(changed_at)
        self.session.flush()

    def installed(self, payload: dict[str, Any], changed_at: str, *, committed: bool = True) -> tuple[ServingTransitionContract, CapabilityDeployment, CapabilityDeployment]:
        """Verify exact persisted result for retry/rollback, without switching anything."""
        contract = ServingTransitionContract.model_validate(payload)
        route = self.repo.lock_contract_route(contract.capability_contract_id)
        expected_generation = contract.selection.expected_route_generation + int(committed)
        if route is None or route.serving_generation != expected_generation:
            _fail("SERVING_ROLLBACK_CONFLICT", "later stable route generation must be preserved")
        self._lock_accelerators(contract.selection)
        current = self._deployment(contract.selection.current_deployment_id)
        candidate = self._deployment(contract.selection.candidate_deployment_id)
        expected = self.after(contract, changed_at) if committed else (contract.current, contract.candidate)
        if ((self.route_snapshot(current), self.route_snapshot(candidate)) != expected
                or self._bindings(contract.capability_contract_id) != contract.bindings
                or self._experiment_routes(candidate.id) != contract.experiment_routes):
            _fail("SERVING_ROLLBACK_CONFLICT", "serving state or affected bindings changed after the snapshot")
        return contract, current, candidate

    def restore(self, payload: dict[str, Any], changed_at: str, *, committed: bool) -> None:
        contract, current, candidate = self.installed(payload, changed_at, committed=committed)
        if not committed:
            return
        route = self.session.get(CapabilityContract, contract.capability_contract_id)
        if route is None or current.production_approval_id is None:
            _fail("SERVING_ROLLBACK_APPROVAL_MISSING", "prior serving authority is unavailable")
        self._production_evidence(current, route, current.production_approval_id)
        expected_generation = contract.selection.expected_route_generation + 1
        self._generation(contract.capability_contract_id, expected_generation)
        candidate.status = str(contract.candidate["status"])
        candidate.channel = str(contract.candidate["channel"])
        candidate.production = bool(contract.candidate["production"])
        candidate.routing_weight = int(contract.candidate["routing_weight"])
        candidate.production_approval_id = (UUID(contract.candidate["production_approval_id"])
                                             if contract.candidate["production_approval_id"] else None)
        candidate.promoted_at = (datetime.fromisoformat(contract.candidate["promoted_at"])
                                 if contract.candidate["promoted_at"] else None)
        self.session.flush()
        current.status = str(contract.current["status"])
        current.routing_weight = int(contract.current["routing_weight"])
        current.draining_at = (datetime.fromisoformat(contract.current["draining_at"])
                              if contract.current["draining_at"] else None)
        self.session.flush()
