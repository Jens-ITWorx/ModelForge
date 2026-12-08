"""Durable, single-pair consumer coordination; never runs retrieval or promotes models."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from modelforge_api.domain.evaluation import (
    EvaluationCaseDefinitionResponse,
    EvaluationComparisonCreate,
    EvaluationRunComplete,
    EvaluationRunCreate,
)
from modelforge_api.domain.selected_model_comparison import (
    ComparisonCancel,
    ComparisonClaim,
    ComparisonCreate,
    ComparisonEvaluationSummary,
    ComparisonFinish,
    ComparisonList,
    ComparisonProgress,
    ComparisonResponse,
    ComparisonResult,
)
from modelforge_api.persistence.models import (
    ArtifactSet,
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    CapabilityExperimentRoute,
    DeploymentCandidate,
    EmbeddingSpace,
    EvaluationCase,
    EvaluationComparison,
    EvaluationSuite,
    EvaluationSuiteRevision,
    GatewayRequest,
    ModelRevision,
    Project,
    ProjectBinding,
    RuntimeProfile,
    SelectedModelComparison,
    ServiceClient,
)
from modelforge_api.services.audit import AuditContext, AuditWriter
from modelforge_api.services.evaluation import EvaluationError, EvaluationService

ACTIVE = ("pending", "running", "cancel_requested")


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), default=str, allow_nan=False
        ).encode()
    ).hexdigest()


def _error(code: str, status: int = 409) -> EvaluationError:
    return EvaluationError(code, code.replace("_", " "), status_code=status)


class SelectedModelComparisonService:
    def __init__(self, session: Session, audit_context: AuditContext) -> None:
        self.session = session
        self.audit_context = audit_context

    def _audit(self, row: SelectedModelComparison, action: str) -> None:
        AuditWriter(self.session, context=self.audit_context).write(
            action,
            "selected_model_comparison",
            str(row.id),
            {
                "status": row.status,
                "version": row.version,
                "project_binding_id": str(row.project_binding_id),
            },
        )

    def _response(self, row: SelectedModelComparison) -> ComparisonResponse:
        values = {
            name: getattr(row, name)
            for name in ComparisonResponse.model_fields
            if name not in {"pins_digest", "production_promotion_performed", "evaluation_summary"}
        }
        summary = None
        if row.evaluation_comparison_id is not None:
            comparison = self.session.get(EvaluationComparison, row.evaluation_comparison_id)
            if (
                comparison is None
                or comparison.baseline_run_id != row.baseline_run_id
                or comparison.candidate_run_id != row.candidate_run_id
            ):
                raise _error("comparison_evidence_missing")
            summary = ComparisonEvaluationSummary(
                comparability=comparison.comparability,
                eligibility=comparison.promotion_eligibility,
                metric_deltas=comparison.metric_deltas,
                critical_regressions=comparison.critical_regressions,
            )
        elif row.status == "completed":
            raise _error("comparison_evidence_missing")
        return ComparisonResponse(
            **values, pins_digest=_digest(row.pins), evaluation_summary=summary
        )

    def _row(self, identifier: UUID) -> SelectedModelComparison:
        row = self.session.scalar(
            select(SelectedModelComparison)
            .where(SelectedModelComparison.id == identifier)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            raise _error("comparison_not_found", 404)
        return row

    def _consumer(self, row: SelectedModelComparison, client: ServiceClient) -> None:
        fresh = self.session.get(ServiceClient, client.id, populate_existing=True)
        binding = self.session.get(ProjectBinding, row.project_binding_id, populate_existing=True)
        project = self.session.get(Project, binding.project_id) if binding else None
        if (
            fresh is None
            or fresh.id != row.consumer_client_id
            or fresh.project_binding_id != row.project_binding_id
            or fresh.status != "active"
            or fresh.disabled_at is not None
            or "rag.embedding@1" not in fresh.allowed_capabilities
            or binding is None
            or binding.deprecated_at is not None
            or project is None
            or not project.active
        ):
            raise _error("comparison_consumer_not_authorized", 403)

    def _target(self, identifier: UUID, contract_id: UUID) -> dict[str, Any]:
        deployment = self.session.get(CapabilityDeployment, identifier, populate_existing=True)
        if (
            deployment is None
            or deployment.capability_contract_id != contract_id
            or deployment.deprecated_at is not None
            or deployment.draining_at is not None
            or deployment.status not in {"stable", "candidate"}
        ):
            raise _error("comparison_target_unavailable")
        candidate = self.session.get(DeploymentCandidate, deployment.deployment_candidate_id)
        artifact = self.session.get(ArtifactSet, deployment.artifact_set_id)
        profile = self.session.get(RuntimeProfile, deployment.runtime_profile_id)
        space = (
            self.session.get(EmbeddingSpace, deployment.embedding_space_id)
            if deployment.embedding_space_id
            else None
        )
        revision = self.session.get(ModelRevision, artifact.revision_id) if artifact else None
        if (
            candidate is None
            or artifact is None
            or profile is None
            or space is None
            or revision is None
            or artifact.immutable_at is None
            or profile.immutable_at is None
            or profile.artifact_set_id != artifact.id
            or not revision.resolved_commit_sha
            or (candidate.artifact_set_id, candidate.runtime_profile_id, candidate.compute_node_id)
            != (
                deployment.artifact_set_id,
                deployment.runtime_profile_id,
                deployment.compute_node_id,
            )
            or (space.capability_contract_id, space.artifact_set_id, space.runtime_profile_id)
            != (contract_id, deployment.artifact_set_id, deployment.runtime_profile_id)
        ):
            raise _error("comparison_target_identity_mismatch")
        return {
            "deployment_id": str(identifier),
            "config_fingerprint": deployment.config_fingerprint,
            "artifact_set_id": str(artifact.id),
            "revision_id": str(revision.id),
            "upstream_commit_sha": revision.resolved_commit_sha,
            "runtime_profile_id": str(profile.id),
            "runtime_fingerprint": profile.fingerprint,
            "artifact_sha256": profile.artifact_sha256,
            "embedding_space_id": str(space.id),
            "embedding_space_digest": space.identity_digest,
            "dimension": space.dimension,
            "compute_node_id": str(deployment.compute_node_id),
            "accelerator_id": str(deployment.accelerator_id),
        }

    def _pins(self, request: ComparisonCreate) -> tuple[dict[str, Any], int]:
        binding = self.session.get(ProjectBinding, request.project_binding_id)
        client = self.session.get(ServiceClient, request.consumer_client_id)
        project = self.session.get(Project, binding.project_id) if binding else None
        contract = (
            self.session.get(CapabilityContract, binding.capability_contract_id)
            if binding
            else None
        )
        capability = self.session.get(Capability, contract.capability_id) if contract else None
        revision = self.session.get(EvaluationSuiteRevision, request.suite_revision_id)
        suite = self.session.get(EvaluationSuite, revision.suite_id) if revision else None
        if (
            binding is None
            or binding.deprecated_at is not None
            or binding.channel != "stable"
            or project is None
            or not project.active
            or contract is None
            or contract.deprecated_at is not None
            or capability is None
            or capability.key != "rag.embedding"
            or contract.version != 1
            or client is None
            or client.project_binding_id != binding.id
            or client.status != "active"
            or client.disabled_at is not None
            or "rag.embedding@1" not in client.allowed_capabilities
            or revision is None
            or suite is None
            or suite.project_id != binding.project_id
        ):
            raise _error("comparison_binding_invalid", 422)
        cases = list(
            self.session.scalars(
                select(EvaluationCase).where(EvaluationCase.suite_revision_id == revision.id)
            )
        )
        if not 1 <= len(cases) <= 100 or any(
            case.review_status not in {"reviewed", "approved"} for case in cases
        ):
            raise _error("comparison_suite_not_bounded_or_reviewed", 422)
        if any(
            case.label_provenance.get("corpus_revision") != request.corpus_sha256 for case in cases
        ):
            raise _error("comparison_corpus_provenance_mismatch", 422)
        if request.retrieval_config_sha256 != _digest(revision.retrieval_settings):
            raise _error("comparison_retrieval_configuration_mismatch", 422)
        current = self._target(request.current_deployment_id, contract.id)
        candidate = self._target(request.candidate_deployment_id, contract.id)
        current_row = self.session.get(CapabilityDeployment, request.current_deployment_id)
        candidate_row = self.session.get(CapabilityDeployment, request.candidate_deployment_id)
        route = self.session.get(
            CapabilityExperimentRoute, request.candidate_route_id, populate_existing=True
        )
        if route is None:
            raise _error("comparison_selection_invalid", 422)
        common_invalid = (
            request.current_deployment_id == request.candidate_deployment_id
            or candidate_row is None
            or candidate_row.production
            or candidate_row.channel != "experiment"
            or candidate_row.status != "candidate"
            or route.status != "active"
            or route.capability_contract_id != contract.id
            or route.capability_deployment_id != candidate_row.id
            or request.current_index_ref == request.candidate_index_ref
        )
        current_route: CapabilityExperimentRoute | None = None
        if request.current_route_id is None:
            # Keep the original stable-production comparison contract unchanged.
            if (
                common_invalid
                or current_row is None
                or not current_row.production
                or current_row.channel != "stable"
                or current_row.status != "stable"
            ):
                raise _error("comparison_selection_invalid", 422)
        else:
            current_route = self.session.get(
                CapabilityExperimentRoute, request.current_route_id, populate_existing=True
            )
            if (
                common_invalid
                or current_row is None
                or current_row.production
                or current_row.channel != "experiment"
                or current_row.status != "candidate"
                or current_route is None
                or current_route.status != "active"
                or current_route.capability_contract_id != contract.id
                or current_route.capability_deployment_id != current_row.id
                or current_route.id == route.id
            ):
                raise _error("comparison_selection_invalid", 422)
        pins = {
            "project_id": str(project.id),
            "current": current,
            "candidate": candidate,
            "candidate_route_key": route.route_key,
            "suite_definition_digest": revision.definition_digest,
            "dataset_revision": revision.dataset_revision,
            "corpus_sha256": request.corpus_sha256,
            "retrieval_config_sha256": request.retrieval_config_sha256,
            "current_index_ref": request.current_index_ref,
            "candidate_index_ref": request.candidate_index_ref,
        }
        if current_route is not None:
            pins["current_route_id"] = str(current_route.id)
            pins["current_route_key"] = current_route.route_key
            pins["candidate_route_id"] = str(route.id)
        return pins, len(cases)

    def _revalidate(self, row: SelectedModelComparison) -> None:
        request = ComparisonCreate(
            **{
                name: getattr(row, name)
                for name in (
                    "project_binding_id",
                    "consumer_client_id",
                    "suite_revision_id",
                    "current_deployment_id",
                    "candidate_deployment_id",
                    "candidate_route_id",
                    "idempotency_key",
                )
            },
            current_route_id=row.pins.get("current_route_id"),
            **{
                name: row.pins[name]
                for name in (
                    "corpus_sha256",
                    "retrieval_config_sha256",
                    "current_index_ref",
                    "candidate_index_ref",
                )
            },
        )
        pins, count = self._pins(request)
        if pins != row.pins or count != row.expected_cases:
            raise _error("comparison_pins_changed")

    def create(self, request: ComparisonCreate) -> ComparisonResponse:
        # Excluding the optional null route preserves legacy stable-path retry digests.
        digest = _digest(request.model_dump(mode="json", exclude_none=True))
        previous = self.session.scalar(
            select(SelectedModelComparison).where(
                SelectedModelComparison.project_binding_id == request.project_binding_id,
                SelectedModelComparison.idempotency_key == request.idempotency_key,
            )
        )
        if previous is not None:
            if previous.request_digest != digest:
                raise _error("comparison_idempotency_conflict")
            return self._response(previous)
        self.session.scalar(
            select(ProjectBinding)
            .where(ProjectBinding.id == request.project_binding_id)
            .with_for_update()
        )
        # The binding lock serializes both idempotency and the one-active-intent decision.
        previous = self.session.scalar(
            select(SelectedModelComparison).where(
                SelectedModelComparison.project_binding_id == request.project_binding_id,
                SelectedModelComparison.idempotency_key == request.idempotency_key,
            )
        )
        if previous is not None:
            if previous.request_digest != digest:
                raise _error("comparison_idempotency_conflict")
            return self._response(previous)
        active = self.session.scalar(
            select(SelectedModelComparison)
            .where(
                SelectedModelComparison.project_binding_id == request.project_binding_id,
                SelectedModelComparison.status.in_(ACTIVE),
            )
            .with_for_update()
        )
        if active is not None and not self._expire(active):
            raise _error("comparison_already_active")
        self.session.flush()
        pins, count = self._pins(request)
        row = SelectedModelComparison(
            **{
                name: getattr(request, name)
                for name in (
                    "project_binding_id",
                    "consumer_client_id",
                    "suite_revision_id",
                    "current_deployment_id",
                    "candidate_deployment_id",
                    "candidate_route_id",
                    "idempotency_key",
                )
            },
            request_digest=digest,
            actor_id=self.audit_context.actor_id,
            pins=pins,
            status="pending",
            version=1,
            expected_cases=count,
            current_completed_cases=0,
            candidate_completed_cases=0,
        )
        self.session.add(row)
        try:
            self.session.flush()
            self._audit(row, "SELECTED_MODEL_COMPARISON_CREATED")
            self.session.commit()
        except IntegrityError as exc:
            self.session.rollback()
            raise _error("comparison_concurrent_create") from exc
        self.session.refresh(row)
        return self._response(row)

    def _expire(self, row: SelectedModelComparison) -> bool:
        if row.status in {"running", "cancel_requested"} and (
            row.claim_expires_at is None
            or _aware(row.claim_expires_at) <= _now()
            or row.deadline_at is None
            or _aware(row.deadline_at) <= _now()
        ):
            row.status, row.error_code, row.finished_at = "interrupted", "CLAIM_EXPIRED", _now()
            row.claim_token_hash = row.claim_expires_at = None
            row.version += 1
            self._audit(row, "SELECTED_MODEL_COMPARISON_INTERRUPTED")
            return True
        return False

    def get(self, identifier: UUID) -> ComparisonResponse:
        row = self._row(identifier)
        self._expire(row)
        self.session.commit()
        return self._response(row)

    def list(
        self, project_binding_id: UUID | None = None, limit: int = 50, offset: int = 0
    ) -> ComparisonList:
        if not 1 <= limit <= 100 or offset < 0:
            raise _error("comparison_page_invalid", 422)
        query = select(SelectedModelComparison)
        if project_binding_id is not None:
            query = query.where(SelectedModelComparison.project_binding_id == project_binding_id)
        total = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        rows = self.session.scalars(
            query.order_by(SelectedModelComparison.created_at.desc(), SelectedModelComparison.id)
            .limit(limit)
            .offset(offset)
        ).all()
        locked = {
            identifier: self._row(identifier)
            for identifier in sorted((item.id for item in rows), key=str)
        }
        items = []
        for item in rows:
            row = locked[item.id]
            self._expire(row)
            items.append(self._response(row))
        self.session.commit()
        return ComparisonList(items=items, total=total)

    def cancel(self, identifier: UUID, request: ComparisonCancel) -> ComparisonResponse:
        row = self._row(identifier)
        if self._expire(row):
            self.session.commit()
            raise _error("comparison_claim_expired")
        if row.version != request.expected_version:
            raise _error("comparison_version_conflict")
        if row.status == "pending":
            row.status, row.finished_at = "cancelled", _now()
        elif row.status == "running":
            row.status = "cancel_requested"
        elif row.status in {"cancelled", "cancel_requested"}:
            return self._response(row)
        else:
            raise _error("comparison_not_cancellable")
        row.cancel_requested_at = _now()
        row.version += 1
        self._audit(row, "SELECTED_MODEL_COMPARISON_CANCEL_REQUESTED")
        self.session.commit()
        return self._response(row)

    def assigned(self, client: ServiceClient, limit: int = 50) -> ComparisonList:
        if not 1 <= limit <= 100:
            raise _error("comparison_page_invalid", 422)
        query = select(SelectedModelComparison).where(
            SelectedModelComparison.consumer_client_id == client.id,
            SelectedModelComparison.project_binding_id == client.project_binding_id,
            SelectedModelComparison.status.in_((*ACTIVE, "interrupted")),
        )
        rows = self.session.scalars(
            query.order_by(SelectedModelComparison.created_at.desc()).limit(limit)
        ).all()
        locked = {
            identifier: self._row(identifier)
            for identifier in sorted((item.id for item in rows), key=str)
        }
        items = []
        for item in rows:
            row = locked[item.id]
            self._consumer(row, client)
            self._expire(row)
            items.append(self._response(row))
        total = self.session.scalar(select(func.count()).select_from(query.subquery())) or 0
        self.session.commit()
        return ComparisonList(items=items, total=total)

    def claim(self, identifier: UUID, client: ServiceClient) -> ComparisonClaim:
        row = self._row(identifier)
        self._consumer(row, client)
        if self._expire(row):
            self.session.commit()
            raise _error("comparison_claim_expired")
        if row.status != "pending":
            raise _error("comparison_not_claimable")
        self._revalidate(row)
        token, now = secrets.token_urlsafe(32), _now()
        result = self.session.execute(
            update(SelectedModelComparison)
            .where(
                SelectedModelComparison.id == row.id,
                SelectedModelComparison.status == "pending",
                SelectedModelComparison.version == row.version,
            )
            .values(
                status="running",
                version=row.version + 1,
                claim_token_hash=hashlib.sha256(token.encode()).hexdigest(),
                claimed_at=now,
                claim_expires_at=now + timedelta(seconds=120),
                deadline_at=now + timedelta(seconds=3600),
            )
            .returning(SelectedModelComparison.id)
        )
        if result.scalar_one_or_none() != row.id:
            self.session.rollback()
            raise _error("comparison_claim_conflict")
        self.session.refresh(row)
        cases = [
            EvaluationCaseDefinitionResponse.model_validate(case)
            for case in self.session.scalars(
                select(EvaluationCase)
                .where(EvaluationCase.suite_revision_id == row.suite_revision_id)
                .order_by(EvaluationCase.case_key)
            )
        ]
        self._audit(row, "SELECTED_MODEL_COMPARISON_CLAIMED")
        self.session.commit()
        if row.claim_expires_at is None:
            raise _error("comparison_claim_invalid")
        return ComparisonClaim(
            comparison=self._response(row),
            claim_token=token,
            claim_expires_at=row.claim_expires_at,
            cases=cases,
        )

    def _claim(self, row: SelectedModelComparison, token: str, client: ServiceClient) -> None:
        self._consumer(row, client)
        if self._expire(row):
            self.session.commit()
            raise _error("comparison_claim_expired")
        if (
            row.status not in {"running", "cancel_requested"}
            or row.claim_token_hash is None
            or not hmac.compare_digest(
                row.claim_token_hash, hashlib.sha256(token.encode()).hexdigest()
            )
        ):
            raise _error("comparison_claim_invalid")

    def progress(
        self, identifier: UUID, request: ComparisonProgress, client: ServiceClient
    ) -> ComparisonResponse:
        row = self._row(identifier)
        self._claim(row, request.claim_token.get_secret_value(), client)
        if not (
            row.current_completed_cases <= request.current_completed_cases <= row.expected_cases
            and row.candidate_completed_cases
            <= request.candidate_completed_cases
            <= row.expected_cases
        ):
            raise _error("comparison_progress_invalid", 422)
        row.current_completed_cases, row.candidate_completed_cases = (
            request.current_completed_cases,
            request.candidate_completed_cases,
        )
        if row.deadline_at is None:
            raise _error("comparison_claim_invalid")
        row.claim_expires_at = min(_now() + timedelta(seconds=120), _aware(row.deadline_at))
        row.version += 1
        self.session.commit()
        return self._response(row)

    def finish(
        self, identifier: UUID, request: ComparisonFinish, client: ServiceClient
    ) -> ComparisonResponse:
        row = self._row(identifier)
        self._claim(row, request.claim_token.get_secret_value(), client)
        if request.outcome == "cancelled" and row.status != "cancel_requested":
            raise _error("comparison_cancellation_not_requested")
        row.status, row.error_code, row.finished_at = request.outcome, request.error_code, _now()
        row.claim_token_hash = row.claim_expires_at = None
        row.version += 1
        self._audit(row, "SELECTED_MODEL_COMPARISON_FINISHED")
        self.session.commit()
        return self._response(row)

    def _gateway_evidence(
        self,
        row: SelectedModelComparison,
        leg: EvaluationRunComplete,
        mapping: dict[UUID, UUID],
        deployment_id: UUID,
        seen: set[UUID],
    ) -> None:
        successful = {case.case_id for case in leg.results if case.error_code is None}
        case_ids = {case.case_id for case in leg.results}
        if not successful <= set(mapping) or not set(mapping) <= case_ids:
            raise _error("comparison_gateway_evidence_missing", 422)
        for case_id, identifier in mapping.items():
            case = self.session.get(EvaluationCase, case_id)
            gateway = self.session.scalar(
                select(GatewayRequest).where(GatewayRequest.request_id == identifier)
            )
            if (
                identifier in seen
                or case is None
                or case.suite_revision_id != row.suite_revision_id
                or gateway is None
                or gateway.service_client_id != row.consumer_client_id
                or gateway.capability_deployment_id != deployment_id
                or gateway.capability_key != "rag.embedding"
                or gateway.input_count != 1
                or gateway.input_sha256 != _digest([case.query])
                or gateway.capability_version != 1
                or gateway.status != "completed"
                or gateway.finished_at is None
                or row.claimed_at is None
                or row.deadline_at is None
                or not (
                    _aware(row.claimed_at)
                    <= _aware(gateway.created_at)
                    <= _aware(gateway.finished_at)
                    <= min(_now(), _aware(row.deadline_at))
                )
            ):
                raise _error("comparison_gateway_evidence_invalid", 422)
            seen.add(identifier)

    def result(
        self, identifier: UUID, request: ComparisonResult, client: ServiceClient
    ) -> ComparisonResponse:
        row = self._row(identifier)
        self._consumer(row, client)
        digest = _digest(request.model_dump(mode="json", exclude={"claim_token"}))
        if row.status == "completed":
            if row.result_digest != digest:
                raise _error("comparison_result_conflict")
            return self._response(row)
        self._claim(row, request.claim_token.get_secret_value(), client)
        if row.status != "running":
            raise _error("comparison_cancel_pending")
        self._revalidate(row)
        if request.pins_digest != _digest(row.pins):
            raise _error("comparison_pins_mismatch", 422)
        seen: set[UUID] = set()
        self._gateway_evidence(
            row, request.current, request.current_gateway_requests, row.current_deployment_id, seen
        )
        self._gateway_evidence(
            row,
            request.candidate,
            request.candidate_gateway_requests,
            row.candidate_deployment_id,
            seen,
        )
        evaluation = EvaluationService(self.session, commit=False)
        try:
            run_ids = []
            for name, leg, mapping, target in (
                ("current", request.current, request.current_gateway_requests, "current"),
                ("candidate", request.candidate, request.candidate_gateway_requests, "shadow"),
            ):
                run = evaluation.create_run(
                    EvaluationRunCreate(
                        project_id=UUID(row.pins["project_id"]),
                        suite_revision_id=row.suite_revision_id,
                        target_kind="current" if target == "current" else "shadow",
                        target_index_ref=row.pins[f"{name}_index_ref"],
                        embedding_space_ref=row.pins[name]["embedding_space_id"],
                        capability_deployment_id=UUID(row.pins[name]["deployment_id"]),
                        corpus_revision=row.pins["corpus_sha256"],
                        retrieval_config_digest=row.pins["retrieval_config_sha256"],
                        environment_fingerprint={
                            "source": "designated_consumer",
                            "comparison_id": str(row.id),
                            "consumer_revision_sha256": request.consumer_revision_sha256,
                            "pins_digest": request.pins_digest,
                            "gateway_request_ids": {
                                str(key): str(value) for key, value in mapping.items()
                            },
                        },
                    )
                )
                evaluation.complete_run(run.id, leg)
                run_ids.append(run.id)
            comparison = evaluation.compare(
                EvaluationComparisonCreate(baseline_run_id=run_ids[0], candidate_run_id=run_ids[1])
            )
            if (
                row.claim_expires_at is None
                or row.deadline_at is None
                or min(_aware(row.claim_expires_at), _aware(row.deadline_at)) <= _now()
            ):
                raise _error("comparison_claim_expired")
            row.baseline_run_id, row.candidate_run_id = run_ids
            row.evaluation_comparison_id, row.result_digest = comparison.id, digest
            row.status, row.finished_at = "completed", _now()
            row.current_completed_cases = row.candidate_completed_cases = row.expected_cases
            row.claim_token_hash = row.claim_expires_at = None
            row.version += 1
            self._audit(row, "SELECTED_MODEL_COMPARISON_COMPLETED")
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        return self._response(row)
