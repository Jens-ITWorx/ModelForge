from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from modelforge_api.domain.dispatch_context import DispatchContext
from modelforge_api.domain.lab import (
    LabEmbeddingInput,
    LabExecutionRunResponse,
    LabExecutionStartRequest,
    LabInputSummary,
)
from modelforge_api.persistence.models import (
    CapabilityDeployment,
    GatewayRequest,
    LabExecutionRun,
    ServingGpuLease,
    ServingJob,
)
from modelforge_api.services.gpu_scheduler import PlacementVerdict
from modelforge_api.services.serving import ServingError, ServingService

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_ACTIVE_STATUSES = frozenset({"accepted", "preparing", "queued", "running", "cancel_requested"})
_TERMINAL_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})
_RESIDENT_STATES = frozenset({"warm", "idle"})


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class LabRunService:
    """Persist actor-scoped identities for bounded, selected embedding runs."""

    def __init__(self, serving: ServingService) -> None:
        self.serving = serving
        self.session = serving.session

    def _owned(self, run_id: UUID, actor_subject: str) -> LabExecutionRun:
        run = self.session.scalar(
            select(LabExecutionRun).where(
                LabExecutionRun.id == run_id,
                LabExecutionRun.actor_subject == actor_subject,
            )
        )
        if run is None:
            raise ServingError(404, "LAB_RUN_NOT_FOUND", "LAB run was not found")
        return run

    @staticmethod
    def _response(run: LabExecutionRun) -> LabExecutionRunResponse:
        return LabExecutionRunResponse(
            id=run.id,
            status=run.status,  # type: ignore[arg-type]
            target_snapshot=run.target_snapshot,
            input_summary=LabInputSummary(
                sha256=run.input_sha256,
                item_count=run.input_count,
                encoded_bytes=run.input_encoded_bytes,
            ),
            output_metadata=run.output_metadata,
            worker_observations=run.worker_observations,
            failure_code=run.failure_code,
            input_payload_expires_at=run.input_payload_expires_at,
            retention_seconds=run.retention_seconds,
            created_at=run.created_at,
            started_at=run.started_at,
            cancellation_requested_at=run.cancellation_requested_at,
            cancellation_acknowledged_at=run.cancellation_acknowledged_at,
            finished_at=run.finished_at,
        )

    def _fingerprint(self, request: LabExecutionStartRequest) -> str:
        return _sha256(request.model_dump(mode="json"))

    def _selected_target(
        self, request: LabExecutionStartRequest
    ) -> tuple[CapabilityDeployment, dict[str, Any], LabEmbeddingInput]:
        deployment = self.serving.repo.deployment(request.deployment_id)
        if deployment is None:
            raise ServingError(404, "LAB_TARGET_NOT_FOUND", "selected LAB target was not found")
        target = request.target
        if (
            deployment.deployment_candidate_id != target.deployment_candidate_id
            or deployment.artifact_set_id != target.artifact_set_id
            or deployment.runtime_profile_id != target.runtime_profile_id
            or deployment.compute_node_id != target.compute_node_id
            or deployment.execution_approval_id != target.execution_approval_id
        ):
            raise ServingError(
                409, "LAB_TARGET_MISMATCH", "selected LAB target identity does not match"
            )
        if not isinstance(request.input, LabEmbeddingInput):
            raise ServingError(
                422, "LAB_INPUT_NOT_SUPPORTED", "operator execution supports text embeddings only"
            )
        selected, _route_key = self.serving._admit_operator_embedding(
            request.input, deployment.id, request.experiment_route_id
        )
        return (
            selected,
            self.serving._operator_lab_target_snapshot(selected, request.experiment_route_id),
            request.input,
        )

    def _gateway(self, run: LabExecutionRun) -> GatewayRequest | None:
        return self.session.get(GatewayRequest, run.gateway_request_id)

    def _set_gateway_state(
        self,
        run: LabExecutionRun,
        status: str,
        *,
        failure_code: str | None = None,
    ) -> None:
        gateway = self._gateway(run)
        if gateway is None:
            return
        gateway.status = status
        if status in {"completed", "failed", "cancelled", "interrupted"}:
            gateway.finished_at = _now()
        if failure_code:
            gateway.failure_code = failure_code
        evidence = gateway.decision_evidence or {}
        lab_evidence = evidence.get("lab_run_evidence", {})
        if isinstance(lab_evidence, dict):
            updated = {**lab_evidence, "status": status}
            if failure_code:
                updated["failure_code"] = failure_code
            if run.output_metadata:
                updated["output"] = run.output_metadata
            if run.worker_observations:
                updated["worker_observations"] = run.worker_observations
            gateway.decision_evidence = {**evidence, "lab_run_evidence": updated}

    def _delete_payload(self, run: LabExecutionRun) -> None:
        if run.payload_reference:
            self.serving.payload_store.delete(run.payload_reference)
            run.payload_reference = None

    def _release_reservation(self, run: LabExecutionRun, *, failed: bool = False) -> None:
        gateway = self._gateway(run)
        if gateway is None:
            return
        now = _now()
        request_id = gateway.request_id
        lease = self.session.scalar(
            select(ServingGpuLease)
            .where(ServingGpuLease.request_id == request_id)
            .order_by(ServingGpuLease.created_at.desc())
            .limit(1)
        )
        if lease is None:
            return
        if lease and lease.state not in {"released", "expired", "failed"}:
            lease.state = "failed" if failed else "released"
            lease.released_at = now
        deployment = (
            self.serving.repo.deployment(gateway.capability_deployment_id)
            if gateway.capability_deployment_id
            else None
        )
        residency = self.serving.repo.residency(deployment.id, lock=True) if deployment else None
        if residency:
            residency.active_requests = max(0, residency.active_requests - 1)
            if residency.state == "busy":
                residency.state = "warm"
            elif residency.state == "loading":
                residency.state = "cold"
                residency.transition_reason = "LAB_RUN_CANCELLED_BEFORE_LOAD"
            residency.last_used_at = now

    def _finish(
        self,
        run: LabExecutionRun,
        status: str,
        *,
        failure_code: str | None = None,
    ) -> None:
        run.status = status
        run.failure_code = failure_code
        run.finished_at = _now()
        self._set_gateway_state(run, status, failure_code=failure_code)
        self._delete_payload(run)

    def start(
        self,
        request: LabExecutionStartRequest,
        *,
        actor_subject: str,
        idempotency_key: str,
    ) -> LabExecutionRunResponse:
        if not actor_subject or len(actor_subject) > 255:
            raise ServingError(
                401, "OPERATOR_CONTEXT_REQUIRED", "operator principal is unavailable"
            )
        if not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
            raise ServingError(422, "LAB_IDEMPOTENCY_KEY_INVALID", "idempotency key is invalid")
        fingerprint = self._fingerprint(request)
        existing = self.session.scalar(
            select(LabExecutionRun).where(
                LabExecutionRun.actor_subject == actor_subject,
                LabExecutionRun.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint:
                raise ServingError(
                    409,
                    "LAB_IDEMPOTENCY_CONFLICT",
                    "idempotency key was already used for a different LAB request",
                )
            return self._response(existing)

        deployment, target_snapshot, embedding_input = self._selected_target(request)
        payload = embedding_input.payload
        inputs = payload.inputs()
        input_sha256 = _sha256(inputs)
        encoded_input = _canonical_json(payload.model_dump(mode="json"))
        run_id = uuid4()
        context = DispatchContext.for_operator(actor_subject, run_id)
        now = _now()
        payload_reference = self.serving.payload_store.put(
            {"input": inputs, "input_type": payload.input_type},
            request.limits.retention_seconds,
        )
        gateway_request = GatewayRequest(
            request_id=uuid4(),
            service_client_id=None,
            capability_key="rag.embedding",
            capability_version=self.serving._deployment_contract_version(deployment),
            capability_deployment_id=deployment.id,
            compute_node_id=deployment.compute_node_id,
            status="queued",
            priority="lab",
            input_sha256=input_sha256,
            input_count=len(inputs),
            decision_evidence={
                "dispatch_context": context.provenance(),
                "operator_route_id": str(request.experiment_route_id),
                "input_persisted": False,
                "input_type": payload.input_type,
                "lab_run_evidence": {
                    "schema_version": 1,
                    "status": "accepted",
                    "capability": "rag.embedding@1",
                    "operation_id": str(run_id),
                    "target": target_snapshot,
                    "input": {
                        "sha256": input_sha256,
                        "item_count": len(inputs),
                        "content_logged": False,
                    },
                },
            },
        )
        self.session.add(gateway_request)
        try:
            self.session.flush()
            run = LabExecutionRun(
                id=run_id,
                actor_subject=actor_subject,
                idempotency_key=idempotency_key,
                request_fingerprint=fingerprint,
                status="accepted",
                capability="rag.embedding@1",
                target_snapshot=target_snapshot,
                input_sha256=input_sha256,
                input_count=len(inputs),
                input_encoded_bytes=len(encoded_input),
                payload_reference=payload_reference,
                input_payload_expires_at=now + timedelta(seconds=request.limits.retention_seconds),
                gateway_request_id=gateway_request.id,
                timeout_seconds=request.limits.timeout_seconds,
                queue_timeout_seconds=request.limits.queue_timeout_seconds,
                retention_seconds=request.limits.retention_seconds,
                created_at=now,
            )
            self.session.add(run)
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            winner = self.session.scalar(
                select(LabExecutionRun).where(
                    LabExecutionRun.actor_subject == actor_subject,
                    LabExecutionRun.idempotency_key == idempotency_key,
                )
            )
            self.serving.payload_store.delete(payload_reference)
            if winner is not None and winner.request_fingerprint == fingerprint:
                return self._response(winner)
            if winner is not None:
                raise ServingError(
                    409,
                    "LAB_IDEMPOTENCY_CONFLICT",
                    "idempotency key was already used for a different LAB request",
                ) from None
            raise ServingError(409, "STATE_CONFLICT", "LAB run could not be persisted") from None
        except Exception:
            self.session.rollback()
            self.serving.payload_store.delete(payload_reference)
            raise
        self.session.refresh(run)
        return self._response(run)

    def _active_job(self, run: LabExecutionRun) -> ServingJob | None:
        return self.session.scalar(
            select(ServingJob)
            .where(ServingJob.lab_execution_run_id == run.id)
            .order_by(ServingJob.created_at.desc())
            .limit(1)
        )

    def _input(self, run: LabExecutionRun) -> LabEmbeddingInput | None:
        if not run.payload_reference or _aware(run.input_payload_expires_at) <= _now():
            return None
        payload = self.serving.payload_store.get(run.payload_reference)
        if not payload:
            return None
        values = payload.get("input")
        input_type = payload.get("input_type", "raw")
        if (
            not isinstance(values, list)
            or not values
            or len(values) != run.input_count
            or any(not isinstance(value, str) for value in values)
            or input_type not in {"raw", "query", "document"}
            or _sha256(values) != run.input_sha256
        ):
            return None
        try:
            return LabEmbeddingInput.model_validate(
                {
                    "capability": "rag.embedding",
                    "payload": {"input": values, "input_type": input_type},
                }
            )
        except ValueError:
            return None

    def _revalidate_target(
        self, run: LabExecutionRun, input_value: LabEmbeddingInput
    ) -> CapabilityDeployment:
        deployment_id = UUID(str(run.target_snapshot["deployment_id"]))
        route_id = UUID(str(run.target_snapshot["experiment_route_id"]))
        deployment, _ = self.serving._admit_operator_embedding(input_value, deployment_id, route_id)
        current_snapshot = self.serving._operator_lab_target_snapshot(deployment, route_id)
        if current_snapshot != run.target_snapshot:
            raise ServingError(
                409, "LAB_TARGET_CHANGED", "selected LAB target changed after run acceptance"
            )
        return deployment

    def _add_job(
        self,
        run: LabExecutionRun,
        deployment: CapabilityDeployment,
        gateway: GatewayRequest,
        operation: str,
        *,
        now: datetime,
    ) -> ServingJob:
        key = _sha256({"run_id": str(run.id), "operation": operation})
        existing = self.session.scalar(select(ServingJob).where(ServingJob.idempotency_key == key))
        if existing is not None:
            return existing
        job = ServingJob(
            capability_deployment_id=deployment.id,
            compute_node_id=deployment.compute_node_id,
            gateway_request_id=gateway.id,
            lab_execution_run_id=run.id,
            operation=operation,
            status="queued",
            priority="lab",
            idempotency_key=key,
            payload_reference=(run.payload_reference if operation == "invoke" else None),
            attempt_count=0,
            result_summary={},
            created_at=now,
            updated_at=now,
        )
        self.session.add(job)
        self.session.flush()
        return job

    def _queue_invoke(
        self,
        run: LabExecutionRun,
        deployment: CapabilityDeployment,
        gateway: GatewayRequest,
        *,
        now: datetime,
    ) -> bool:
        if self._input(run) is None:
            self._finish(run, "failed", failure_code="REQUEST_PAYLOAD_EXPIRED")
            self._release_reservation(run, failed=True)
            return False
        if self.serving.repo.queued_job_count(deployment.id) >= deployment.max_queue_depth:
            return False
        if (
            self.serving.repo.active_gateway_requests()
            > self.serving.settings.scheduler_global_queue_limit
        ):
            return False
        job = self._add_job(run, deployment, gateway, "invoke", now=now)
        lease = self.session.scalar(
            select(ServingGpuLease)
            .where(ServingGpuLease.request_id == gateway.request_id)
            .order_by(ServingGpuLease.created_at.desc())
            .limit(1)
        )
        if lease:
            lease.serving_job_id = job.id
        run.status = "queued"
        gateway.status = "running"
        self._set_gateway_state(run, "queued")
        self.session.commit()
        return True

    def _admit_and_queue(self, run: LabExecutionRun, now: datetime) -> bool:
        input_value = self._input(run)
        if input_value is None:
            self._finish(run, "failed", failure_code="REQUEST_PAYLOAD_EXPIRED")
            self.session.commit()
            return True
        try:
            deployment = self._revalidate_target(run, input_value)
        except ServingError as exc:
            self._finish(run, "failed", failure_code=exc.code)
            self.session.commit()
            return True
        gateway = self._gateway(run)
        if gateway is None:
            self._finish(run, "failed", failure_code="LAB_EVIDENCE_MISSING")
            self.session.commit()
            return True
        if self.serving.repo.queued_job_count(deployment.id) >= deployment.max_queue_depth:
            return False
        if (
            self.serving.repo.active_gateway_requests()
            > self.serving.settings.scheduler_global_queue_limit
        ):
            return False
        self.serving.repo.lock_accelerator(deployment.accelerator_id)
        residency = self.serving.repo.residency(deployment.id, lock=True)
        if residency is None:
            self._finish(run, "failed", failure_code="SCHEDULER_STATE_STALE")
            self.session.commit()
            return True
        if residency.active_requests >= deployment.max_concurrency:
            return False
        if residency.state not in _RESIDENT_STATES and residency.state != "cold":
            if residency.state in {"loading", "busy", "unloading", "draining"}:
                return False
            self._finish(run, "failed", failure_code="LAB_TARGET_UNAVAILABLE")
            self.session.commit()
            return True
        plan = self.serving._placement_plan(
            deployment,
            priority="lab",
            deadline_remaining_ms=float(run.timeout_seconds * 1000),
            request_id=gateway.request_id,
            dry_run=True,
            persist=False,
            commit=False,
        )
        if plan.verdict == PlacementVerdict.QUEUE.value:
            self.session.commit()
            return False
        if plan.verdict == PlacementVerdict.ADMIT_AFTER_EVICTION.value:
            self._finish(run, "failed", failure_code="LAB_EVICTION_REQUIRED")
            self.session.commit()
            return True
        if plan.verdict != PlacementVerdict.ADMIT.value:
            code = {
                PlacementVerdict.REJECT_HEALTH.value: "LAB_TARGET_UNAVAILABLE",
                PlacementVerdict.REJECT_POLICY.value: "LAB_POLICY_BLOCKED",
                PlacementVerdict.REJECT_CAPACITY.value: "LAB_CAPACITY_BLOCKED",
            }.get(plan.verdict, "LAB_ADMISSION_BLOCKED")
            self._finish(run, "failed", failure_code=code)
            self.session.commit()
            return True

        context = DispatchContext.for_operator(run.actor_subject, run.id)
        deadline = _aware(run.created_at) + timedelta(seconds=run.timeout_seconds)
        lease = ServingGpuLease(
            accelerator_id=deployment.accelerator_id,
            capability_deployment_id=deployment.id,
            request_id=gateway.request_id,
            reserved_vram_bytes=plan.required_vram_bytes,
            priority="lab",
            state="active",
            owner=context.lease_owner,
            created_at=now,
            acquired_at=now,
            heartbeat_at=now,
            expires_at=deadline,
            lease_type=(
                "request_execution"
                if residency.state in _RESIDENT_STATES
                else "residency_reservation"
            ),
            materialized_vram_bytes=(
                residency.measured_resident_vram_bytes if residency.state in _RESIDENT_STATES else 0
            ),
            generation=residency.generation,
        )
        self.session.add(lease)
        gateway.status = "running"
        gateway.decision_evidence = {
            **(gateway.decision_evidence or {}),
            "dispatch_context": context.provenance(),
            "placement": {
                "verdict": plan.verdict,
                "decision_fingerprint": plan.decision_fingerprint,
                "required_vram_bytes": plan.required_vram_bytes,
                "reason_codes": plan.reason_codes,
            },
        }
        run.dispatch_started_at = now
        if residency.state == "cold":
            residency.state = "loading"
            residency.transition_started_at = now
            residency.transition_reason = "LAB_RUN_LOAD"
            residency.generation += 1
            operation = "load"
            run.status = "preparing"
        else:
            residency.state = "busy"
            operation = "invoke"
            run.status = "queued"
        residency.active_requests += 1
        residency.last_used_at = now
        job = self._add_job(run, deployment, gateway, operation, now=now)
        self.session.flush()
        lease.serving_job_id = job.id
        lab_evidence = (gateway.decision_evidence or {}).get("lab_run_evidence", {})
        if isinstance(lab_evidence, dict):
            gateway.decision_evidence = {
                **gateway.decision_evidence,
                "lab_run_evidence": {**lab_evidence, "status": run.status},
            }
        self.session.commit()
        return True

    def _drive_preparing(self, run: LabExecutionRun, now: datetime) -> bool:
        gateway = self._gateway(run)
        deployment = (
            self.serving.repo.deployment(gateway.capability_deployment_id)
            if gateway and gateway.capability_deployment_id
            else None
        )
        if gateway is None or deployment is None:
            self._finish(run, "failed", failure_code="LAB_EVIDENCE_MISSING")
            self.session.commit()
            return True
        jobs = list(
            self.session.scalars(
                select(ServingJob)
                .where(ServingJob.lab_execution_run_id == run.id)
                .order_by(ServingJob.created_at.desc())
            )
        )
        latest = jobs[0] if jobs else None
        if latest is None:
            self._finish(run, "interrupted", failure_code="LAB_DISPATCH_STATE_INCOMPLETE")
            self.session.commit()
            return True
        if latest.status in {"queued", "running"}:
            return False
        if latest.operation != "load" or latest.status != "completed":
            self._finish(run, "failed", failure_code=latest.failure_code or "RESIDENCY_LOAD_FAILED")
            self._release_reservation(run, failed=True)
            self.session.commit()
            return True
        input_value = self._input(run)
        if input_value is None:
            self._finish(run, "failed", failure_code="REQUEST_PAYLOAD_EXPIRED")
            self._release_reservation(run, failed=True)
            self.session.commit()
            return True
        try:
            selected = self._revalidate_target(run, input_value)
        except ServingError as exc:
            self._finish(run, "failed", failure_code=exc.code)
            self._release_reservation(run, failed=True)
            self.session.commit()
            return True
        if _aware(run.created_at) + timedelta(seconds=run.timeout_seconds) <= now:
            self._finish(run, "failed", failure_code="REQUEST_TIMEOUT")
            self._release_reservation(run, failed=True)
            self.session.commit()
            return True
        self._queue_invoke(run, selected, gateway, now=now)
        return run.status == "queued"

    def _expire_run(self, run: LabExecutionRun, now: datetime) -> bool:
        gateway = self._gateway(run)
        if gateway is None:
            self._finish(run, "failed", failure_code="LAB_EVIDENCE_MISSING")
            self.session.commit()
            return True
        job = self._active_job(run)
        if job and job.status == "running":
            run.status = "cancel_requested"
            run.failure_code = "REQUEST_TIMEOUT"
            run.cancellation_requested_at = run.cancellation_requested_at or now
            self._set_gateway_state(run, "cancel_requested", failure_code="REQUEST_TIMEOUT")
            self._delete_payload(run)
            self.session.commit()
            return True
        # Do not lock/update a queued job here: claim and completion lock job then run.
        # The terminal run state fences a concurrent claim, which will mark that job
        # failed after acquiring the same locks in the established order.
        self._release_reservation(run, failed=True)
        self._finish(run, "failed", failure_code="REQUEST_TIMEOUT")
        self.session.commit()
        return True

    def _interrupt_stale_job(self, job_id: UUID, now: datetime) -> bool:
        job = self.session.scalar(
            select(ServingJob).where(ServingJob.id == job_id).with_for_update()
        )
        if (
            job is None
            or job.lab_execution_run_id is None
            or job.status != "running"
            or job.lease_expires_at is None
            or _aware(job.lease_expires_at) > now
        ):
            self.session.rollback()
            return False
        run = self.session.scalar(
            select(LabExecutionRun)
            .where(LabExecutionRun.id == job.lab_execution_run_id)
            .with_for_update()
        )
        if run is None or run.status in _TERMINAL_STATUSES:
            self.session.rollback()
            return False
        job.status = "failed"
        job.failure_code = "LAB_WORKER_LEASE_STALE"
        job.finished_at = now
        job.lease_token_hash = None
        job.lease_expires_at = None
        gateway = self._gateway(run)
        deployment = (
            self.serving.repo.deployment(gateway.capability_deployment_id)
            if gateway and gateway.capability_deployment_id
            else None
        )
        if deployment:
            deployment.health_status = "unavailable"
            residency = self.serving.repo.residency(deployment.id, lock=True)
            if residency:
                residency.state = "failed"
                residency.failure_code = "LAB_WORKER_LEASE_STALE"
                residency.failure_message = None
                residency.transition_reason = "LAB_WORKER_LEASE_STALE"
        self._finish(run, "interrupted", failure_code="LAB_WORKER_LEASE_STALE")
        # The GPU reservation is intentionally left until its own expiry. A missing
        # worker heartbeat is not proof that the process has stopped using the device.
        self.session.commit()
        return True

    def reconcile(self) -> dict[str, int]:
        now = _now()
        interrupted = 0
        stale_job_ids = list(
            self.session.scalars(
                select(ServingJob.id)
                .where(
                    ServingJob.lab_execution_run_id.is_not(None),
                    ServingJob.status == "running",
                    ServingJob.lease_expires_at <= now,
                )
                .order_by(ServingJob.lease_expires_at)
                .limit(100)
            )
        )
        for job_id in stale_job_ids:
            interrupted += self._interrupt_stale_job(job_id, now)
        driven = 0
        candidate_ids = list(
            self.session.scalars(
                select(LabExecutionRun.id)
                .where(LabExecutionRun.status.in_(("accepted", "preparing", "queued")))
                .order_by(LabExecutionRun.created_at)
                .limit(100)
            )
        )
        for run_id in candidate_ids:
            run = self.session.scalar(
                select(LabExecutionRun)
                .where(
                    LabExecutionRun.id == run_id,
                    LabExecutionRun.status.in_(("accepted", "preparing", "queued")),
                )
                .with_for_update(skip_locked=True)
            )
            if run is None:
                self.session.rollback()
                continue
            now = _now()
            if _aware(run.created_at) + timedelta(seconds=run.timeout_seconds) <= now:
                driven += self._expire_run(run, now)
                continue
            if run.status in {"accepted", "queued"} and (
                _aware(run.created_at) + timedelta(seconds=run.queue_timeout_seconds) <= now
            ):
                self._expire_run(run, now)
                driven += 1
                continue
            if run.status == "accepted":
                driven += self._admit_and_queue(run, now)
            elif run.status == "preparing":
                driven += self._drive_preparing(run, now)
            elif run.status == "queued":
                job = self._active_job(run)
                if job is None or job.status not in {"queued", "running"}:
                    self._finish(run, "interrupted", failure_code="LAB_DISPATCH_STATE_INCOMPLETE")
                    self.session.commit()
                    driven += 1
                else:
                    self.session.rollback()
        return {"runs_driven": driven, "stale_runs_interrupted": interrupted}

    def get(self, run_id: UUID, *, actor_subject: str) -> LabExecutionRunResponse:
        return self._response(self._owned(run_id, actor_subject))

    def cancel(self, run_id: UUID, *, actor_subject: str) -> LabExecutionRunResponse:
        # Check ownership before taking locks so a foreign id stays indistinguishable from a
        # missing run. Lock order is job then run, matching claim and worker completion.
        self._owned(run_id, actor_subject)
        job = self.session.scalar(
            select(ServingJob)
            .where(
                ServingJob.lab_execution_run_id == run_id,
                ServingJob.status.in_(("queued", "running")),
            )
            .order_by(ServingJob.created_at.desc())
            .limit(1)
            .with_for_update()
        )
        run = self.session.scalar(
            select(LabExecutionRun)
            .where(
                LabExecutionRun.id == run_id,
                LabExecutionRun.actor_subject == actor_subject,
            )
            .with_for_update()
        )
        if run is None:
            raise ServingError(404, "LAB_RUN_NOT_FOUND", "LAB run was not found")
        if run.status in _TERMINAL_STATUSES:
            self.session.commit()
            return self._response(run)
        now = _now()
        if job is not None and job.status == "running":
            # Inference is synchronous inside the worker. The run remains nonterminal until
            # the worker reaches a safe boundary and acknowledges cancellation.
            run.status = "cancel_requested"
            run.cancellation_requested_at = run.cancellation_requested_at or now
            self._delete_payload(run)
            self._set_gateway_state(run, "cancel_requested")
        else:
            if job is not None:
                job.status = "cancelled"
                job.failure_code = "CANCELLED"
                job.finished_at = now
                job.lease_token_hash = None
                job.lease_expires_at = None
                job.payload_reference = None
            self._release_reservation(run)
            self._finish(run, "cancelled")
            run.cancellation_requested_at = run.cancellation_requested_at or now
            run.cancellation_acknowledged_at = None
        self.session.commit()
        if job is not None and job.status == "cancelled":
            # The worker never claimed this job, so no worker acknowledgement is expected.
            pass
        self.session.refresh(run)
        return self._response(run)
