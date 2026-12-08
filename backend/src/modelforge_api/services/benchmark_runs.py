from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from modelforge_api.domain.benchmarking import (
    BenchmarkRunHistoryPage,
    BenchmarkRunProgress,
    BenchmarkRunResponse,
    BenchmarkRunStartRequest,
    BenchmarkRunStatus,
    BenchmarkSuiteResponse,
)
from modelforge_api.domain.contracts import BenchmarkEnvironmentFingerprint, BenchmarkRunContract
from modelforge_api.domain.lab import (
    LabEmbeddingInput,
    LabExecutionStartRequest,
)
from modelforge_api.domain.serving import EmbeddingInvokeRequest
from modelforge_api.persistence.models import (
    Accelerator,
    ArtifactSet,
    BenchmarkRun,
    BenchmarkSuite,
    Capability,
    CapabilityContract,
    GatewayRequest,
    LabExecutionRun,
    ModelRevision,
    RuntimeEnvironment,
    RuntimeProfile,
)
from modelforge_api.services.lab_runs import LabRunService
from modelforge_api.services.serving import ServingError, ServingService

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SUITE_KEY = "modelforge.rag-embedding.operator-performance"
_SUITE_REVISION = "1"
_DATASET_REVISION = "builtin:rag-embedding-performance-v1"
_SUITE_ID = uuid5(NAMESPACE_URL, f"{_SUITE_KEY}@{_SUITE_REVISION}")
_SUITE_IMMUTABLE_AT = datetime(2026, 9, 24, tzinfo=UTC)
_BENCHMARK_INPUTS = (
    "ModelForge embedding performance sample one.",
    "ModelForge embedding performance sample two.",
    "ModelForge embedding performance sample three.",
    "ModelForge embedding performance sample four.",
)
_HISTORY_CURSOR_VERSION = 1
_HISTORY_CURSOR_MAX_LENGTH = 512


@dataclass(frozen=True, slots=True)
class _BenchmarkHistoryCursor:
    created_at: datetime
    run_id: UUID


def _encode_history_cursor(run: BenchmarkRun, actor_subject: str) -> str:
    payload = json.dumps(
        {
            "v": _HISTORY_CURSOR_VERSION,
            "created_at": _aware(run.created_at).astimezone(UTC).isoformat(),
            "run_id": str(run.id),
            "actor": hashlib.sha256(actor_subject.encode("utf-8")).hexdigest(),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).rstrip(b"=").decode("ascii")


def _decode_history_cursor(value: str, actor_subject: str) -> _BenchmarkHistoryCursor:
    def invalid() -> ServingError:
        return ServingError(422, "BENCHMARK_CURSOR_INVALID", "benchmark history cursor is invalid")

    if len(value) > _HISTORY_CURSOR_MAX_LENGTH or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise invalid()
    padded = value + "=" * (-len(value) % 4)
    try:
        decoded = base64.b64decode(padded, altchars=b"-_", validate=True)
        payload = json.loads(decoded)
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError, ValueError):
        raise invalid() from None
    if not isinstance(payload, dict) or set(payload) != {"v", "created_at", "run_id", "actor"}:
        raise invalid()
    cursor_version = payload["v"]
    created_at_value = payload["created_at"]
    run_id_value = payload["run_id"]
    actor_digest = payload["actor"]
    if (
        type(cursor_version) is not int
        or cursor_version != _HISTORY_CURSOR_VERSION
        or not isinstance(created_at_value, str)
        or not isinstance(run_id_value, str)
        or not isinstance(actor_digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", actor_digest)
        or actor_digest != hashlib.sha256(actor_subject.encode("utf-8")).hexdigest()
    ):
        raise invalid()
    try:
        created_at = datetime.fromisoformat(created_at_value)
        run_id = UUID(run_id_value)
    except (TypeError, ValueError):
        raise invalid() from None
    if (
        created_at.tzinfo is None
        or created_at.utcoffset() is None
        or str(run_id) != run_id_value
    ):
        raise invalid()
    return _BenchmarkHistoryCursor(created_at=created_at.astimezone(UTC), run_id=run_id)
_BENCHMARK_CASES = tuple(f"request-{index + 1}" for index in range(len(_BENCHMARK_INPUTS)))
_TERMINAL_RUNS = frozenset({"completed", "failed", "cancelled", "interrupted"})
_TERMINAL_BENCHMARKS = frozenset({"completed", "failed", "cancelled", "interrupted"})


def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def _finite_nonnegative(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) and number >= 0 else None


def _percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil(len(ordered) * fraction) - 1))
    return ordered[index]


def _suite_definition() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "capability": "rag.embedding@1",
        "execution": {"concurrency": 1, "max_invocations": len(_BENCHMARK_INPUTS)},
        "cases": [
            {"case_id": case_id, "input_sha256": _sha256([value])}
            for case_id, value in zip(_BENCHMARK_CASES, _BENCHMARK_INPUTS, strict=True)
        ],
        "reported_metrics": [
            "initial_request_latency_ms",
            "cold_load_latency_ms",
            "warm_latency_ms",
            "throughput",
            "failure_rate",
            "gpu_vram_telemetry",
        ],
        "quality_metrics": {"status": "unknown", "reason": "PROJECT_CORPUS_NOT_INCLUDED"},
    }


class BenchmarkRunService:
    """Drive small operator benchmarks through the durable LAB and private-worker path."""

    def __init__(self, serving: ServingService) -> None:
        self.serving = serving
        self.session = serving.session

    def suites(self) -> list[BenchmarkSuiteResponse]:
        definition = _suite_definition()
        contract = self.session.scalar(
            select(CapabilityContract)
            .join(Capability, Capability.id == CapabilityContract.capability_id)
            .where(Capability.key == "rag.embedding", CapabilityContract.version == 1)
        )
        if contract is None:
            raise ServingError(
                503,
                "BENCHMARK_CAPABILITY_UNAVAILABLE",
                "the declared rag.embedding@1 contract is unavailable",
            )
        suite = self.session.scalar(
            select(BenchmarkSuite).where(
                BenchmarkSuite.key == _SUITE_KEY,
                BenchmarkSuite.revision == _SUITE_REVISION,
            )
        )
        if suite is not None and (
            suite.id != _SUITE_ID
            or suite.immutable_at is None
            or suite.dataset_revision != _DATASET_REVISION
            or suite.definition != definition
            or suite.capability_contract_id != contract.id
        ):
            raise ServingError(
                409, "BENCHMARK_SUITE_INVALID", "the immutable benchmark suite is inconsistent"
            )
        if suite is not None:
            return [self._suite_response(suite)]
        return [
            BenchmarkSuiteResponse(
                id=_SUITE_ID,
                key=_SUITE_KEY,
                revision=_SUITE_REVISION,
                capability="rag.embedding@1",
                dataset_revision=_DATASET_REVISION,
                definition=definition,
                immutable_at=_SUITE_IMMUTABLE_AT,
            )
        ]

    @staticmethod
    def _suite_response(suite: BenchmarkSuite) -> BenchmarkSuiteResponse:
        return BenchmarkSuiteResponse(
            id=suite.id,
            key=suite.key,
            revision=suite.revision,
            capability="rag.embedding@1",
            dataset_revision=suite.dataset_revision,
            definition=suite.definition,
            immutable_at=suite.immutable_at or _now(),
        )

    def _suite(self, suite_id: UUID) -> BenchmarkSuite:
        if suite_id != _SUITE_ID:
            raise ServingError(404, "BENCHMARK_SUITE_NOT_FOUND", "benchmark suite was not found")
        suite = self.session.scalar(
            select(BenchmarkSuite).where(
                BenchmarkSuite.id == _SUITE_ID,
                BenchmarkSuite.id == suite_id,
                BenchmarkSuite.key == _SUITE_KEY,
                BenchmarkSuite.revision == _SUITE_REVISION,
            )
        )
        if suite is None:
            contract = self.session.scalar(
                select(CapabilityContract)
                .join(Capability, Capability.id == CapabilityContract.capability_id)
                .where(Capability.key == "rag.embedding", CapabilityContract.version == 1)
            )
            if contract is None:
                raise ServingError(
                    503,
                    "BENCHMARK_CAPABILITY_UNAVAILABLE",
                    "the declared rag.embedding@1 contract is unavailable",
                )
            suite = BenchmarkSuite(
                id=_SUITE_ID,
                key=_SUITE_KEY,
                revision=_SUITE_REVISION,
                capability_contract_id=contract.id,
                dataset_revision=_DATASET_REVISION,
                definition=_suite_definition(),
                immutable_at=_SUITE_IMMUTABLE_AT,
            )
            self.session.add(suite)
            try:
                self.session.flush()
                self.session.commit()
            except IntegrityError:
                self.session.rollback()
                suite = self.session.get(BenchmarkSuite, _SUITE_ID)
        if (
            suite is None
            or suite.immutable_at is None
            or suite.dataset_revision != _DATASET_REVISION
            or suite.definition != _suite_definition()
        ):
            raise ServingError(
                409, "BENCHMARK_SUITE_INVALID", "the immutable benchmark suite is inconsistent"
            )
        contract = self.session.get(CapabilityContract, suite.capability_contract_id)
        capability = self.session.get(Capability, contract.capability_id) if contract else None
        if (
            contract is None
            or contract.version != 1
            or capability is None
            or capability.key != "rag.embedding"
        ):
            raise ServingError(409, "BENCHMARK_SUITE_INVALID", "suite capability identity changed")
        return suite

    def _provenance(
        self, request: BenchmarkRunStartRequest
    ) -> tuple[dict[str, Any], str, str, BenchmarkEnvironmentFingerprint, bool]:
        sample = LabEmbeddingInput(
            capability="rag.embedding",
            payload=EmbeddingInvokeRequest(input=_BENCHMARK_INPUTS[0]),
        )
        deployment, route_key = self.serving._admit_operator_embedding(
            sample, request.deployment_id, request.experiment_route_id
        )
        snapshot = self.serving._operator_lab_target_snapshot(
            deployment, request.experiment_route_id
        )
        expected = request.target.model_dump(mode="json")
        actual = {
            "deployment_candidate_id": snapshot["candidate_id"],
            "artifact_set_id": snapshot["artifact_set_id"],
            "runtime_profile_id": snapshot["runtime_profile_id"],
            "compute_node_id": snapshot["compute_node_id"],
            "execution_approval_id": snapshot["execution_approval_id"],
        }
        if expected != actual:
            raise ServingError(
                409, "BENCHMARK_TARGET_MISMATCH", "selected benchmark identities do not match"
            )
        if route_key == "":
            raise ServingError(
                409, "BENCHMARK_TARGET_MISMATCH", "selected experiment route is invalid"
            )

        profile = self.session.get(RuntimeProfile, deployment.runtime_profile_id)
        artifact_set = self.session.get(ArtifactSet, deployment.artifact_set_id)
        accelerator = self.session.get(Accelerator, deployment.accelerator_id)
        node = self.serving.repo.node(deployment.compute_node_id)
        environment = (
            self.session.get(RuntimeEnvironment, profile.runtime_environment_id)
            if profile and profile.runtime_environment_id
            else None
        )
        revision = (
            self.session.get(ModelRevision, artifact_set.revision_id) if artifact_set else None
        )
        if (
            profile is None
            or artifact_set is None
            or accelerator is None
            or node is None
            or environment is None
            or revision is None
            or len(profile.artifact_sha256) != 64
        ):
            raise ServingError(
                409,
                "BENCHMARK_PROVENANCE_INCOMPLETE",
                "exact benchmark model, artifact, runtime or hardware provenance is unavailable",
            )
        launch_arguments = profile.launch_arguments or {}
        if self._contains_secret_argument(launch_arguments):
            raise ServingError(
                409,
                "BENCHMARK_RUNTIME_ARGUMENTS_UNSAFE",
                "runtime arguments cannot be recorded safely for benchmark provenance",
            )
        context_length = next(
            (
                value
                for value in (
                    profile.context_policy.get("context_length"),
                    profile.context_policy.get("max_sequence_length"),
                    profile.context_policy.get("max_model_len"),
                )
                if isinstance(value, int) and not isinstance(value, bool) and value > 0
            ),
            None,
        )
        os_name = node.os_name
        operating_system = (
            f"{os_name} {node.os_version}" if os_name and node.os_version else os_name
        )
        fingerprint = BenchmarkEnvironmentFingerprint(
            runtime_type=profile.runtime_type,
            runtime_version=profile.runtime_version,
            runtime_image_digest=profile.runtime_image_digest or environment.image_digest,
            launch_arguments=launch_arguments,
            cuda_version=environment.cuda_runtime_version,
            driver_version=accelerator.driver_version,
            accelerator_name=accelerator.name,
            accelerator_uuid=accelerator.device_uuid,
            context_length=context_length,
            concurrency=profile.concurrency,
            seed=None,
            operating_system=operating_system,
            python_version=environment.python_version,
        )
        complete = all(
            value is not None and value != ""
            for value in (
                fingerprint.runtime_image_digest,
                fingerprint.cuda_version,
                fingerprint.driver_version,
                fingerprint.accelerator_name,
                fingerprint.accelerator_uuid,
                fingerprint.operating_system,
                fingerprint.python_version,
            )
        )
        return (
            snapshot,
            revision.resolved_commit_sha,
            profile.artifact_sha256,
            fingerprint,
            complete,
        )

    @staticmethod
    def _contains_secret_argument(value: Any) -> bool:
        sensitive = {"credential", "password", "secret", "token", "private_key", "api_key"}
        if isinstance(value, dict):
            for key, item in value.items():
                normalized = re.sub(r"[^a-z0-9]+", "_", str(key).lower()).strip("_")
                if any(word in normalized.split("_") for word in sensitive):
                    return True
                if BenchmarkRunService._contains_secret_argument(item):
                    return True
        elif isinstance(value, list):
            return any(BenchmarkRunService._contains_secret_argument(item) for item in value)
        elif isinstance(value, str):
            normalized = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")
            return any(word in normalized.split("_") for word in sensitive)
        return False

    def start(
        self,
        request: BenchmarkRunStartRequest,
        *,
        actor_subject: str,
        idempotency_key: str,
    ) -> BenchmarkRunResponse:
        if not actor_subject or len(actor_subject) > 255:
            raise ServingError(
                401, "OPERATOR_CONTEXT_REQUIRED", "operator principal is unavailable"
            )
        if not _IDEMPOTENCY_KEY.fullmatch(idempotency_key):
            raise ServingError(
                422, "BENCHMARK_IDEMPOTENCY_KEY_INVALID", "idempotency key is invalid"
            )
        fingerprint_hash = _sha256(request.model_dump(mode="json"))
        existing = self.session.scalar(
            select(BenchmarkRun).where(
                BenchmarkRun.actor_subject == actor_subject,
                BenchmarkRun.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            if existing.request_fingerprint != fingerprint_hash:
                raise ServingError(
                    409,
                    "BENCHMARK_IDEMPOTENCY_CONFLICT",
                    "idempotency key was already used for a different benchmark request",
                )
            return self._response(existing)

        suite = self._suite(request.suite_id)
        snapshot, revision_sha, artifact_sha, environment, comparable = self._provenance(request)
        now = _now()
        run = BenchmarkRun(
            deployment_id=None,
            capability_deployment_id=request.deployment_id,
            actor_subject=actor_subject,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint_hash,
            suite_id=suite.id,
            target_snapshot=snapshot,
            model_revision_sha=revision_sha,
            artifact_sha256=artifact_sha,
            runtime_type=environment.runtime_type,
            runtime_version=environment.runtime_version,
            runtime_image_digest=environment.runtime_image_digest,
            launch_arguments=environment.launch_arguments,
            suite_revision=suite.revision,
            dataset_revision=suite.dataset_revision,
            environment_fingerprint=environment.model_dump(mode="json"),
            environment_digest=environment.digest,
            seed=environment.seed,
            results=self._initial_results(comparable),
            status="accepted",
            comparable=comparable,
            stale_reason=None if comparable else "ENVIRONMENT_PROVENANCE_INCOMPLETE",
            started_at=now,
            created_at=now,
        )
        self.session.add(run)
        try:
            self.session.commit()
        except IntegrityError:
            self.session.rollback()
            winner = self.session.scalar(
                select(BenchmarkRun).where(
                    BenchmarkRun.actor_subject == actor_subject,
                    BenchmarkRun.idempotency_key == idempotency_key,
                )
            )
            if winner is not None and winner.request_fingerprint == fingerprint_hash:
                return self._response(winner)
            if winner is not None:
                raise ServingError(
                    409,
                    "BENCHMARK_IDEMPOTENCY_CONFLICT",
                    "idempotency key was already used for a different benchmark request",
                ) from None
            raise ServingError(
                409, "STATE_CONFLICT", "benchmark run could not be persisted"
            ) from None
        self._advance(run.id)
        return self.get(run.id, actor_subject=actor_subject)

    @staticmethod
    def _initial_results(comparable: bool) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "execution": {
                "next_case_index": 0,
                "active_case": None,
                "active_lab_run_id": None,
                "attempts": [],
            },
            "metrics": {
                "initial_request_latency_ms": None,
                "cold_load_latency_ms": {"p50": None, "p95": None, "samples": 0},
                "warm_latency_ms": {"p50": None, "p95": None, "samples": 0},
                "total_latency_ms": {"p50": None, "p95": None, "samples": 0},
                "throughput": {
                    "successful_vectors_per_inference_second": None,
                    "inference_samples": 0,
                    "measured_vectors": 0,
                    "successful_vectors_coverage": None,
                    "successful_calls_per_observed_second": None,
                    "observed_elapsed_ms": None,
                },
                "failures": {
                    "attempted": 0,
                    "failed": 0,
                    "rate": None,
                },
                "gpu_vram": {
                    "telemetry_status": "UNKNOWN",
                    "vram_status": "UNKNOWN",
                    "gpu_utilization_status": "UNKNOWN",
                    "source": None,
                    "measured_samples": 0,
                    "peak_used_vram_bytes": None,
                    "peak_process_used_vram_bytes": None,
                    "minimum_free_vram_bytes": None,
                    "peak_gpu_utilization_percent": None,
                    "target_matched_samples": 0,
                    "target_accelerator_uuid": None,
                },
                "quality": {
                    "status": "UNKNOWN",
                    "metrics": {"recall_at_k": None, "mrr": None, "ndcg_at_k": None},
                    "reason": "PROJECT_CORPUS_NOT_INCLUDED_IN_PERFORMANCE_SUITE",
                },
                "environment_comparable": comparable,
            },
        }

    def _response(self, run: BenchmarkRun) -> BenchmarkRunResponse:
        suite = self.session.get(BenchmarkSuite, run.suite_id)
        if suite is None or run.capability_deployment_id is None:
            raise ServingError(
                500, "BENCHMARK_PROVENANCE_MISSING", "benchmark provenance is incomplete"
            )
        try:
            environment = BenchmarkEnvironmentFingerprint.model_validate(
                run.environment_fingerprint
            )
        except ValueError as error:
            raise ServingError(
                500, "BENCHMARK_PROVENANCE_INVALID", "benchmark environment is invalid"
            ) from error
        contract = BenchmarkRunContract(
            deployment_id=str(run.capability_deployment_id),
            model_revision_sha=run.model_revision_sha,
            artifact_sha256=run.artifact_sha256,
            suite_key=suite.key,
            suite_revision=run.suite_revision,
            dataset_revision=run.dataset_revision,
            environment=environment,
            started_at=_aware(run.started_at),
            completed_at=_aware(run.completed_at) if run.completed_at else None,
        )
        results = run.results if isinstance(run.results, dict) else {}
        execution_value = results.get("execution")
        execution = execution_value if isinstance(execution_value, dict) else {}
        attempts = execution.get("attempts", [])
        completed = len(attempts) if isinstance(attempts, list) else 0
        active_case = execution.get("active_case")
        return BenchmarkRunResponse(
            id=run.id,
            capability="rag.embedding@1",
            suite_id=suite.id,
            capability_deployment_id=run.capability_deployment_id,
            status=cast(BenchmarkRunStatus, run.status),
            contract=contract,
            target_snapshot=run.target_snapshot or {},
            progress=BenchmarkRunProgress(
                completed_invocations=completed,
                total_invocations=len(_BENCHMARK_CASES),
                active_case=active_case if isinstance(active_case, str) else None,
            ),
            results=results,
            failure_code=run.failure_code,
            cancellation_requested_at=(
                _aware(run.cancellation_requested_at) if run.cancellation_requested_at else None
            ),
            created_at=_aware(run.created_at),
            completed_at=_aware(run.completed_at) if run.completed_at else None,
        )

    def _owned(self, run_id: UUID, actor_subject: str) -> BenchmarkRun:
        run = self.session.scalar(
            select(BenchmarkRun).where(
                BenchmarkRun.id == run_id,
                BenchmarkRun.actor_subject == actor_subject,
            )
        )
        if run is None:
            raise ServingError(404, "BENCHMARK_RUN_NOT_FOUND", "benchmark run was not found")
        return run

    def get(self, run_id: UUID, *, actor_subject: str) -> BenchmarkRunResponse:
        return self._response(self._owned(run_id, actor_subject))

    def list_page(
        self,
        *,
        actor_subject: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> BenchmarkRunHistoryPage:
        if not actor_subject:
            raise ServingError(
                401, "OPERATOR_CONTEXT_REQUIRED", "operator principal is unavailable"
            )
        if not 1 <= limit <= 100:
            raise ServingError(422, "BENCHMARK_LIMIT_INVALID", "benchmark history limit is invalid")
        decoded_cursor = (
            _decode_history_cursor(cursor, actor_subject) if cursor is not None else None
        )
        predicates = [BenchmarkRun.actor_subject == actor_subject]
        if decoded_cursor is not None:
            predicates.append(
                or_(
                    BenchmarkRun.created_at < decoded_cursor.created_at,
                    and_(
                        BenchmarkRun.created_at == decoded_cursor.created_at,
                        BenchmarkRun.id < decoded_cursor.run_id,
                    ),
                )
            )
        rows = list(
            self.session.scalars(
                select(BenchmarkRun)
                .where(*predicates)
                .order_by(BenchmarkRun.created_at.desc(), BenchmarkRun.id.desc())
                .limit(limit + 1)
            )
        )
        has_more = len(rows) > limit
        page_rows = rows[:limit]
        next_cursor = _encode_history_cursor(page_rows[-1], actor_subject) if has_more else None
        return BenchmarkRunHistoryPage(
            runs=[self._response(row) for row in page_rows],
            next_cursor=next_cursor,
            limit=limit,
        )

    def list(self, *, actor_subject: str, limit: int = 50) -> list[BenchmarkRunResponse]:
        """Return the original list contract for callers that do not page history."""
        return self.list_page(actor_subject=actor_subject, limit=limit).runs

    def cancel(self, run_id: UUID, *, actor_subject: str) -> BenchmarkRunResponse:
        self._owned(run_id, actor_subject)
        run = self.session.scalar(
            select(BenchmarkRun)
            .where(BenchmarkRun.id == run_id, BenchmarkRun.actor_subject == actor_subject)
            .with_for_update()
        )
        if run is None:
            raise ServingError(404, "BENCHMARK_RUN_NOT_FOUND", "benchmark run was not found")
        if run.status in _TERMINAL_BENCHMARKS:
            self.session.commit()
            return self._response(run)
        run.cancellation_requested_at = run.cancellation_requested_at or _now()
        run.status = "cancel_requested"
        results = (
            run.results if isinstance(run.results, dict) else self._initial_results(run.comparable)
        )
        execution = results.get("execution")
        active_id = execution.get("active_lab_run_id") if isinstance(execution, dict) else None
        if not active_id:
            run.status = "cancelled"
            run.completed_at = _now()
        self.session.commit()
        if active_id:
            try:
                LabRunService(self.serving).cancel(
                    UUID(str(active_id)), actor_subject=actor_subject
                )
            except ServingError as error:
                if error.code != "LAB_RUN_NOT_FOUND":
                    raise
        self.reconcile_one(run_id)
        return self.get(run_id, actor_subject=actor_subject)

    def _lab_request(self, parent: BenchmarkRun, index: int) -> LabExecutionStartRequest:
        if parent.capability_deployment_id is None:
            raise ServingError(
                409, "BENCHMARK_TARGET_MISSING", "benchmark target identity is missing"
            )
        snapshot = parent.target_snapshot
        if not isinstance(snapshot, dict):
            raise ServingError(
                409, "BENCHMARK_TARGET_MISSING", "benchmark target snapshot is missing"
            )
        text = _BENCHMARK_INPUTS[index]
        return LabExecutionStartRequest.model_validate(
            {
                "target": {
                    "deployment_candidate_id": snapshot["candidate_id"],
                    "artifact_set_id": snapshot["artifact_set_id"],
                    "runtime_profile_id": snapshot["runtime_profile_id"],
                    "compute_node_id": snapshot["compute_node_id"],
                    "execution_approval_id": snapshot["execution_approval_id"],
                },
                "input": {"capability": "rag.embedding", "payload": {"input": text}},
                "limits": {
                    "timeout_seconds": 60,
                    "queue_timeout_seconds": 10,
                    "retention_seconds": 60,
                    "max_output_bytes": 65536,
                    "concurrency": 1,
                },
                "deployment_id": str(parent.capability_deployment_id),
                "experiment_route_id": snapshot["experiment_route_id"],
            }
        )

    @staticmethod
    def _child_idempotency_key(run_id: UUID, index: int) -> str:
        return f"benchmark-{run_id.hex}-{index:02d}"

    def _advance(self, run_id: UUID) -> bool:
        run = self.session.scalar(
            select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update(skip_locked=True)
        )
        if run is None or run.status in _TERMINAL_BENCHMARKS:
            self.session.rollback()
            return False
        if run.actor_subject is None:
            run.status = "failed"
            run.failure_code = "BENCHMARK_ACTOR_MISSING"
            run.completed_at = _now()
            self.session.commit()
            return True
        results = (
            run.results if isinstance(run.results, dict) else self._initial_results(run.comparable)
        )
        execution = results.get("execution")
        if not isinstance(execution, dict):
            run.status = "failed"
            run.failure_code = "BENCHMARK_EXECUTION_STATE_INVALID"
            run.completed_at = _now()
            self.session.commit()
            return True
        active_id = execution.get("active_lab_run_id")
        child: LabExecutionRun | None = None
        if active_id:
            child = self.session.get(LabExecutionRun, UUID(str(active_id)))
            if child is None:
                run.status = "interrupted"
                run.failure_code = "BENCHMARK_LINKED_LAB_RUN_MISSING"
                run.completed_at = _now()
                self.session.commit()
                return True
            if child.status not in _TERMINAL_RUNS:
                if run.cancellation_requested_at is not None:
                    self.session.commit()
                    LabRunService(self.serving).cancel(child.id, actor_subject=run.actor_subject)
                    return True
                run.status = "running"
                self.session.commit()
                return False
            index = execution.get("next_case_index")
            if not isinstance(index, int) or not 0 <= index < len(_BENCHMARK_CASES):
                run.status = "interrupted"
                run.failure_code = "BENCHMARK_CASE_INDEX_INVALID"
                run.completed_at = _now()
                self.session.commit()
                return True
            try:
                attempt = self._attempt(child, index)
            except ServingError as error:
                run.status = "interrupted"
                run.failure_code = error.code
                run.completed_at = _now()
                self.session.commit()
                return True
            attempts = execution.get("attempts")
            if not isinstance(attempts, list):
                attempts = []
            execution = {
                **execution,
                "next_case_index": index + 1,
                "active_case": None,
                "active_lab_run_id": None,
                "attempts": [*attempts, attempt],
            }
            results = {**results, "execution": execution}
            results = self._refresh_metrics(results, run.environment_fingerprint)
            run.results = results
            if child.status == "interrupted":
                run.status = "interrupted"
                run.failure_code = child.failure_code or "LAB_WORKER_INTERRUPTED"
                run.completed_at = _now()
                self.session.commit()
                return True
            if child.status == "cancelled" or run.cancellation_requested_at is not None:
                run.status = "cancelled"
                run.completed_at = _now()
                self.session.commit()
                return True
            if index + 1 >= len(_BENCHMARK_CASES):
                run.status = "completed"
                run.completed_at = _now()
                self.session.commit()
                return True
            run.status = "running"
            self.session.commit()
            return self._launch_next(run_id)

        if run.cancellation_requested_at is not None:
            run.status = "cancelled"
            run.completed_at = _now()
            self.session.commit()
            return True
        next_index = execution.get("next_case_index", 0)
        if not isinstance(next_index, int) or not 0 <= next_index < len(_BENCHMARK_CASES):
            run.status = "interrupted"
            run.failure_code = "BENCHMARK_CASE_INDEX_INVALID"
            run.completed_at = _now()
            self.session.commit()
            return True
        self.session.commit()
        return self._launch_next(run_id, next_index)

    def _launch_next(self, run_id: UUID, index: int | None = None) -> bool:
        run = self.session.get(BenchmarkRun, run_id)
        if run is None or run.status in _TERMINAL_BENCHMARKS or run.actor_subject is None:
            return False
        actor_subject = run.actor_subject
        results = (
            run.results if isinstance(run.results, dict) else self._initial_results(run.comparable)
        )
        execution = results.get("execution")
        if not isinstance(execution, dict) or execution.get("active_lab_run_id"):
            return False
        chosen = execution.get("next_case_index", 0) if index is None else index
        if not isinstance(chosen, int) or not 0 <= chosen < len(_BENCHMARK_CASES):
            return False
        if run.cancellation_requested_at is not None:
            run.status = "cancelled"
            run.completed_at = _now()
            self.session.commit()
            return True
        try:
            child_response = LabRunService(self.serving).start(
                self._lab_request(run, chosen),
                actor_subject=actor_subject,
                idempotency_key=self._child_idempotency_key(run.id, chosen),
            )
        except ServingError as error:
            current = self.session.scalar(
                select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update()
            )
            if current is None:
                self.session.rollback()
                return False
            current.status = "failed"
            current.failure_code = error.code
            current.completed_at = _now()
            self.session.commit()
            return True
        current = self.session.scalar(
            select(BenchmarkRun).where(BenchmarkRun.id == run_id).with_for_update()
        )
        if current is None:
            self.session.rollback()
            return False
        current_results = (
            current.results
            if isinstance(current.results, dict)
            else self._initial_results(current.comparable)
        )
        current_execution = current_results.get("execution")
        if not isinstance(current_execution, dict):
            current.status = "interrupted"
            current.failure_code = "BENCHMARK_EXECUTION_STATE_INVALID"
            current.completed_at = _now()
            self.session.commit()
            try:
                LabRunService(self.serving).cancel(child_response.id, actor_subject=actor_subject)
            except ServingError as error:
                if error.code != "LAB_RUN_NOT_FOUND":
                    raise
            return True
        # The child idempotency key is deterministic, so two reconcilers racing here can only
        # converge on the same LAB run even on databases without row-level lock support.
        cancel_child = False
        if not current_execution.get("active_lab_run_id"):
            same_case = current_execution.get("next_case_index", 0) == chosen
            if same_case:
                current_execution = {
                    **current_execution,
                    "active_case": (
                        None
                        if current.status in _TERMINAL_BENCHMARKS
                        else _BENCHMARK_CASES[chosen]
                    ),
                    "active_lab_run_id": str(child_response.id),
                    "next_case_index": chosen,
                }
                current.results = {**current_results, "execution": current_execution}
            if not same_case:
                cancel_child = True
            elif current.status in _TERMINAL_BENCHMARKS:
                # Cancellation can commit while LAB admission is in progress. Preserve that
                # terminal truth and stop the just-created child instead of resurrecting it.
                cancel_child = True
            elif (
                current.cancellation_requested_at is not None
                or current.status == "cancel_requested"
            ):
                current.cancellation_requested_at = current.cancellation_requested_at or _now()
                current.status = "cancel_requested"
                cancel_child = True
            else:
                current.status = "running"
        elif current_execution.get("active_lab_run_id") != str(child_response.id):
            # Progress moved while this reconciler was waiting on LAB admission. The
            # deterministic child key prevents duplicate rows; cancel any obsolete child.
            cancel_child = child_response.status not in _TERMINAL_RUNS
        self.session.commit()
        if cancel_child:
            try:
                LabRunService(self.serving).cancel(child_response.id, actor_subject=actor_subject)
            except ServingError as error:
                if error.code != "LAB_RUN_NOT_FOUND":
                    raise
        return True

    def _attempt(self, child: LabExecutionRun, index: int) -> dict[str, Any]:
        gateway = self.session.get(GatewayRequest, child.gateway_request_id)
        if gateway is None:
            raise ServingError(
                409,
                "BENCHMARK_GATEWAY_EVIDENCE_MISSING",
                "linked Gateway request evidence is missing",
            )
        worker = child.worker_observations if isinstance(child.worker_observations, dict) else {}
        return {
            "case_id": _BENCHMARK_CASES[index],
            "lab_run_id": str(child.id),
            "status": child.status,
            "failure_code": child.failure_code or gateway.failure_code,
            "gateway": {
                "cold": gateway.cold,
                "queue_time_ms": _finite_nonnegative(gateway.queue_time_ms),
                "load_time_ms": _finite_nonnegative(gateway.load_time_ms),
                "inference_time_ms": _finite_nonnegative(gateway.inference_time_ms),
                "total_latency_ms": _finite_nonnegative(gateway.total_latency_ms),
                "created_at": _aware(gateway.created_at).isoformat(),
                "finished_at": _aware(gateway.finished_at).isoformat()
                if gateway.finished_at
                else None,
                "input_count": gateway.input_count,
            },
            "worker_observations": worker,
        }

    @staticmethod
    def _refresh_metrics(results: dict[str, Any], environment: dict[str, Any]) -> dict[str, Any]:
        execution = results.get("execution")
        attempts = execution.get("attempts", []) if isinstance(execution, dict) else []
        if not isinstance(attempts, list):
            attempts = []
        gateways = [item.get("gateway", {}) for item in attempts if isinstance(item, dict)]
        total_latencies = [
            value
            for gateway in gateways
            if isinstance(gateway, dict)
            if (value := _finite_nonnegative(gateway.get("total_latency_ms"))) is not None
        ]
        warm_latencies = [
            value
            for gateway in gateways
            if isinstance(gateway, dict) and gateway.get("cold") is False
            if (value := _finite_nonnegative(gateway.get("total_latency_ms"))) is not None
        ]
        cold_load = [
            value
            for gateway in gateways
            if isinstance(gateway, dict) and gateway.get("cold") is True
            if (value := _finite_nonnegative(gateway.get("load_time_ms"))) is not None
        ]
        failures = sum(
            1 for item in attempts if isinstance(item, dict) and item.get("status") != "completed"
        )
        successful = [
            item
            for item in attempts
            if isinstance(item, dict) and item.get("status") == "completed"
        ]
        measured_inference: list[tuple[int, float]] = []
        successful_vectors = 0
        for item in successful:
            gateway = item.get("gateway")
            if not isinstance(gateway, dict):
                continue
            input_count = gateway.get("input_count")
            if (
                isinstance(input_count, int)
                and not isinstance(input_count, bool)
                and input_count > 0
            ):
                successful_vectors += input_count
            inference_ms_value = _finite_nonnegative(gateway.get("inference_time_ms"))
            if (
                inference_ms_value is not None
                and inference_ms_value > 0
                and isinstance(input_count, int)
                and not isinstance(input_count, bool)
                and input_count > 0
            ):
                measured_inference.append((input_count, inference_ms_value))
        inference_ms = sum(value for _, value in measured_inference)
        vectors = sum(count for count, _ in measured_inference)
        times: list[datetime] = []
        for gateway in gateways:
            if not isinstance(gateway, dict):
                continue
            for key in ("created_at", "finished_at"):
                value = gateway.get(key)
                if isinstance(value, str):
                    try:
                        times.append(datetime.fromisoformat(value))
                    except ValueError:
                        continue
        elapsed_ms = (
            max(0.0, (_aware(max(times)) - _aware(min(times))).total_seconds() * 1000)
            if len(times) >= 2
            else None
        )
        samples: list[dict[str, float]] = []
        for item in attempts:
            if not isinstance(item, dict):
                continue
            observation = item.get("worker_observations")
            if not isinstance(observation, dict):
                continue
            worker_metrics = observation.get("metrics")
            if not isinstance(worker_metrics, dict):
                continue
            if observation.get("device_matches_target") is True:
                safe_metrics = {
                    key: value
                    for key in (
                        "used_vram_bytes",
                        "process_used_vram_bytes",
                        "free_vram_bytes",
                        "gpu_utilization_percent",
                    )
                    if (value := _finite_nonnegative(worker_metrics.get(key))) is not None
                    and (key != "gpu_utilization_percent" or value <= 100)
                }
                if safe_metrics:
                    samples.append(safe_metrics)
        observed_values = {
            key: [
                value
                for item in samples
                if (value := _finite_nonnegative(item.get(key))) is not None
            ]
            for key in (
                "used_vram_bytes",
                "process_used_vram_bytes",
                "free_vram_bytes",
                "gpu_utilization_percent",
            )
        }
        initial_gateway = gateways[0] if gateways and isinstance(gateways[0], dict) else {}
        metrics = {
            "initial_request_latency_ms": _finite_nonnegative(
                initial_gateway.get("total_latency_ms")
            ),
            "cold_load_latency_ms": {
                "p50": _percentile(cold_load, 0.50),
                "p95": _percentile(cold_load, 0.95),
                "samples": len(cold_load),
            },
            "warm_latency_ms": {
                "p50": _percentile(warm_latencies, 0.50),
                "p95": _percentile(warm_latencies, 0.95),
                "samples": len(warm_latencies),
            },
            "total_latency_ms": {
                "p50": _percentile(total_latencies, 0.50),
                "p95": _percentile(total_latencies, 0.95),
                "samples": len(total_latencies),
            },
            "throughput": {
                "successful_vectors_per_inference_second": (
                    vectors / (inference_ms / 1000) if inference_ms > 0 else None
                ),
                "inference_samples": len(measured_inference),
                "measured_vectors": vectors,
                "successful_vectors_coverage": (
                    vectors / successful_vectors if successful_vectors > 0 else None
                ),
                "successful_calls_per_observed_second": (
                    len(successful) / (elapsed_ms / 1000)
                    if elapsed_ms is not None and elapsed_ms > 0
                    else None
                ),
                "observed_elapsed_ms": elapsed_ms,
            },
            "failures": {
                "attempted": len(attempts),
                "failed": failures,
                "rate": failures / len(attempts) if attempts else None,
            },
            "gpu_vram": {
                "telemetry_status": "MEASURED" if samples else "UNKNOWN",
                "vram_status": (
                    "MEASURED"
                    if any(
                        observed_values[key]
                        for key in (
                            "used_vram_bytes",
                            "process_used_vram_bytes",
                            "free_vram_bytes",
                        )
                    )
                    else "UNKNOWN"
                ),
                "gpu_utilization_status": (
                    "MEASURED" if observed_values["gpu_utilization_percent"] else "UNKNOWN"
                ),
                "source": "runtime-worker" if samples else None,
                "measured_samples": len(samples),
                "peak_used_vram_bytes": max(observed_values["used_vram_bytes"], default=None),
                "peak_process_used_vram_bytes": max(
                    observed_values["process_used_vram_bytes"], default=None
                ),
                "minimum_free_vram_bytes": min(observed_values["free_vram_bytes"], default=None),
                "peak_gpu_utilization_percent": max(
                    observed_values["gpu_utilization_percent"], default=None
                ),
                "target_matched_samples": len(samples),
                "target_accelerator_uuid": environment.get("accelerator_uuid"),
            },
        }
        current_metrics = results.get("metrics")
        merged = {
            **(current_metrics if isinstance(current_metrics, dict) else {}),
            **metrics,
            "environment_comparable": bool(
                current_metrics.get("environment_comparable")
                if isinstance(current_metrics, dict)
                else False
            ),
            "quality": {
                "status": "UNKNOWN",
                "metrics": {"recall_at_k": None, "mrr": None, "ndcg_at_k": None},
                "reason": "PROJECT_CORPUS_NOT_INCLUDED_IN_PERFORMANCE_SUITE",
            },
        }
        return {**results, "metrics": merged}

    def reconcile_one(self, run_id: UUID) -> bool:
        try:
            return self._advance(run_id)
        except StaleDataError:
            # The row generation is the portable fallback when a test/development SQLite
            # database ignores SELECT FOR UPDATE. A concurrent reconciler will retry next tick.
            self.session.rollback()
            return False
        except ServingError:
            raise

    def reconcile(self) -> dict[str, int]:
        driven = 0
        run_ids = list(
            self.session.scalars(
                select(BenchmarkRun.id)
                .where(BenchmarkRun.status.in_(("accepted", "running", "cancel_requested")))
                .order_by(BenchmarkRun.created_at)
                .limit(100)
            )
        )
        for run_id in run_ids:
            try:
                driven += int(self.reconcile_one(run_id))
            except ServingError:
                # Admission failures are persisted as typed terminal benchmark outcomes by
                # _launch_next; unexpected errors remain visible to the normal reconciler.
                self.session.rollback()
                raise
        return {"benchmark_runs_driven": driven}
