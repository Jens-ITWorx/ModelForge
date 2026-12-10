from __future__ import annotations

import hashlib
import json
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from modelforge_api.domain.capability_evaluation import (
    ALLOWED_METRICS,
    CapabilityAdvisorResponse,
    CapabilityCaseResult,
    CapabilityEvaluationCase,
    CapabilityEvaluationRunCreate,
    CapabilityEvaluationRunResponse,
    CapabilityEvaluationSuiteCreate,
    CapabilityEvaluationSuiteResponse,
    CapabilityRecommendationState,
    EvaluationType,
    MetricDefinition,
)
from modelforge_api.persistence.models import (
    Capability,
    CapabilityContract,
    CapabilityDeployment,
    CapabilityEvaluationRun,
    CapabilityEvaluationSuite,
)
from modelforge_api.services.serving import ServingError


def _digest(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


class CapabilityEvaluationService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _contract(self, key: str, version: int) -> CapabilityContract | None:
        return self.session.scalar(
            select(CapabilityContract)
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .where(Capability.key == key, CapabilityContract.version == version)
        )

    def create_suite(
        self, request: CapabilityEvaluationSuiteCreate
    ) -> CapabilityEvaluationSuiteResponse:
        contract = self._contract(request.capability, request.contract_version)
        if not contract:
            raise ServingError(404, "CAPABILITY_NOT_FOUND", "capability contract was not found")
        contract_type = str(contract.contract.get("estate", {}).get("evaluation_type", ""))
        if contract_type != request.evaluation_type:
            raise ServingError(409, "EVALUATION_TYPE_MISMATCH", "suite type differs from capability contract")
        definition = request.model_dump(mode="json")
        digest = _digest(definition)
        existing = self.session.scalar(
            select(CapabilityEvaluationSuite).where(
                CapabilityEvaluationSuite.definition_digest == digest
            )
        )
        if existing:
            return self.suite_response(existing)
        suite = CapabilityEvaluationSuite(
            capability_contract_id=contract.id,
            key=request.key,
            evaluation_type=request.evaluation_type,
            revision=request.revision,
            dataset_revision=request.dataset_revision,
            definition_digest=digest,
            metric_definitions={item.name: item.model_dump(mode="json") for item in request.metrics},
            case_definitions=[item.model_dump(mode="json") for item in request.cases],
            thresholds=request.thresholds,
        )
        self.session.add(suite)
        self.session.commit()
        self.session.refresh(suite)
        return self.suite_response(suite)

    def suite_response(self, suite: CapabilityEvaluationSuite) -> CapabilityEvaluationSuiteResponse:
        contract = self.session.get(CapabilityContract, suite.capability_contract_id)
        capability = self.session.get(Capability, contract.capability_id) if contract else None
        if not contract or not capability:
            raise ServingError(409, "EVALUATION_PROVENANCE_INCOMPLETE", "suite contract is missing")
        return CapabilityEvaluationSuiteResponse(
            id=suite.id,
            capability=capability.key,
            contract_version=contract.version,
            key=suite.key,
            evaluation_type=cast(EvaluationType, suite.evaluation_type),
            revision=suite.revision,
            dataset_revision=suite.dataset_revision,
            definition_digest=suite.definition_digest,
            metrics=[
                MetricDefinition.model_validate(item)
                for item in suite.metric_definitions.values()
            ],
            cases=[
                CapabilityEvaluationCase.model_validate(item)
                for item in suite.case_definitions
            ],
            thresholds={key: float(value) for key, value in suite.thresholds.items()},
            created_at=suite.created_at,
        )

    def suites(self) -> list[CapabilityEvaluationSuiteResponse]:
        rows = self.session.scalars(
            select(CapabilityEvaluationSuite).order_by(CapabilityEvaluationSuite.created_at)
        ).all()
        return [self.suite_response(item) for item in rows]

    def create_run(self, request: CapabilityEvaluationRunCreate) -> CapabilityEvaluationRunResponse:
        suite = self.session.get(CapabilityEvaluationSuite, request.suite_id)
        deployment = self.session.get(CapabilityDeployment, request.capability_deployment_id)
        if not suite or not deployment:
            raise ServingError(404, "EVALUATION_TARGET_NOT_FOUND", "suite or deployment was not found")
        if suite.capability_contract_id != deployment.capability_contract_id:
            raise ServingError(409, "EVALUATION_TARGET_MISMATCH", "suite and deployment capabilities differ")
        declared = set(suite.metric_definitions)
        if set(request.metrics) != declared or declared - ALLOWED_METRICS[suite.evaluation_type]:
            raise ServingError(422, "INVALID_METRICS", "aggregate metrics do not match the suite")
        expected_cases = {str(item["key"]) for item in suite.case_definitions}
        actual_cases = {item.case_key for item in request.cases}
        if actual_cases != expected_cases or len(request.cases) != len(actual_cases):
            raise ServingError(422, "INVALID_CASE_SET", "run must contain every immutable suite case exactly once")
        evidence_payload = request.model_dump(mode="json")
        digest = _digest(evidence_payload)
        existing = self.session.scalar(
            select(CapabilityEvaluationRun).where(CapabilityEvaluationRun.evidence_digest == digest)
        )
        if existing:
            return self.run_response(existing)
        run = CapabilityEvaluationRun(
            suite_id=suite.id,
            capability_deployment_id=deployment.id,
            status=request.status,
            metric_values=request.metrics,
            case_results=[item.model_dump(mode="json") for item in request.cases],
            resource_metrics=request.resource_metrics,
            environment_fingerprint=request.environment_fingerprint,
            evidence_digest=digest,
            evidence={**request.evidence, "payload_persisted": False, "content_logged": False},
            started_at=request.started_at,
            completed_at=request.completed_at,
        )
        self.session.add(run)
        self.session.commit()
        self.session.refresh(run)
        return self.run_response(run)

    def run_response(self, run: CapabilityEvaluationRun) -> CapabilityEvaluationRunResponse:
        suite = self.session.get(CapabilityEvaluationSuite, run.suite_id)
        if not suite:
            raise ServingError(409, "EVALUATION_PROVENANCE_INCOMPLETE", "run suite is missing")
        return CapabilityEvaluationRunResponse(
            id=run.id,
            suite_id=run.suite_id,
            capability_deployment_id=run.capability_deployment_id,
            evaluation_type=cast(EvaluationType, suite.evaluation_type),
            status=run.status,
            metrics=run.metric_values,
            cases=[CapabilityCaseResult.model_validate(item) for item in run.case_results],
            resource_metrics=run.resource_metrics,
            environment_fingerprint=run.environment_fingerprint,
            evidence_digest=run.evidence_digest,
            evidence=run.evidence,
            started_at=run.started_at,
            completed_at=run.completed_at,
            created_at=run.created_at,
        )

    def runs(self) -> list[CapabilityEvaluationRunResponse]:
        rows = self.session.scalars(
            select(CapabilityEvaluationRun).order_by(CapabilityEvaluationRun.created_at)
        ).all()
        return [self.run_response(item) for item in rows]

    def advisor(self) -> list[CapabilityAdvisorResponse]:
        contracts = self.session.execute(
            select(CapabilityContract, Capability)
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .order_by(Capability.key, CapabilityContract.version)
        ).all()
        result: list[CapabilityAdvisorResponse] = []
        for contract, capability in contracts:
            deployment = self.session.scalar(
                select(CapabilityDeployment)
                .where(
                    CapabilityDeployment.capability_contract_id == contract.id,
                    CapabilityDeployment.status.in_(["candidate", "approved", "active", "stable"]),
                )
                .order_by(CapabilityDeployment.production.desc(), CapabilityDeployment.created_at.desc())
            )
            if not deployment:
                result.append(CapabilityAdvisorResponse(
                    capability=capability.key,
                    contract_version=contract.version,
                    state="REQUIRES_MORE_EVIDENCE",
                    reasons=["no active capability deployment has proven this contract"],
                ))
                continue
            run = self.session.scalar(
                select(CapabilityEvaluationRun)
                .join(CapabilityEvaluationSuite, CapabilityEvaluationSuite.id == CapabilityEvaluationRun.suite_id)
                .where(
                    CapabilityEvaluationRun.capability_deployment_id == deployment.id,
                    CapabilityEvaluationSuite.capability_contract_id == contract.id,
                )
                .order_by(CapabilityEvaluationRun.completed_at.desc())
            )
            if not run:
                if deployment.production:
                    result.append(CapabilityAdvisorResponse(
                        capability=capability.key,
                        contract_version=contract.version,
                        state="KEEP_CURRENT",
                        deployment_id=deployment.id,
                        reasons=["current production deployment remains active; no comparable new typed run supersedes it"],
                    ))
                    continue
                result.append(CapabilityAdvisorResponse(
                    capability=capability.key,
                    contract_version=contract.version,
                    state="LAB_READY",
                    deployment_id=deployment.id,
                    reasons=["runtime deployment is available; modality evaluation is still required"],
                ))
                continue
            suite = self.session.get(CapabilityEvaluationSuite, run.suite_id)
            if suite is None:
                raise ServingError(
                    409, "EVALUATION_PROVENANCE_INCOMPLETE", "run suite is missing"
                )
            failures = [item["case_key"] for item in run.case_results if item["status"] != "passed"]
            threshold_failures: list[str] = []
            for name, threshold in suite.thresholds.items():
                definition = suite.metric_definitions[name]
                value = float(run.metric_values[name])
                direction = definition["direction"]
                if (direction == "higher_is_better" and value < float(threshold)) or (
                    direction == "lower_is_better" and value > float(threshold)
                ):
                    threshold_failures.append(name)
            if run.status != "completed" or failures or threshold_failures:
                reasons = []
                if run.status != "completed":
                    reasons.append("latest evaluation run did not complete")
                if failures:
                    reasons.append("case failures: " + ",".join(failures))
                if threshold_failures:
                    reasons.append("threshold failures: " + ",".join(threshold_failures))
                state: CapabilityRecommendationState = "BLOCKED"
            else:
                reasons = ["completed typed evaluation satisfies every declared threshold"]
                state = "PROMOTION_ELIGIBLE"
            result.append(CapabilityAdvisorResponse(
                capability=capability.key,
                contract_version=contract.version,
                state=state,
                deployment_id=deployment.id,
                evaluation_run_id=run.id,
                reasons=reasons,
            ))
        return result
