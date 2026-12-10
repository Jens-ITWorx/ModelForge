from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any


class AttributionConfidence(StrEnum):
    KNOWN = "KNOWN"
    ESTIMATED = "ESTIMATED"
    UNKNOWN = "UNKNOWN"


class PressureState(StrEnum):
    NORMAL = "NORMAL"
    ELEVATED = "ELEVATED"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class PlacementVerdict(StrEnum):
    ADMIT = "ADMIT"
    ADMIT_AFTER_EVICTION = "ADMIT_AFTER_EVICTION"
    QUEUE = "QUEUE"
    REJECT_CAPACITY = "REJECT_CAPACITY"
    REJECT_HEALTH = "REJECT_HEALTH"
    REJECT_POLICY = "REJECT_POLICY"


class ResidencyPolicy(StrEnum):
    ALWAYS_WARM = "always_warm"
    KEEP_WARM = "keep_warm"
    LOAD_ON_DEMAND = "load_on_demand"
    LAB_ONLY = "lab_only"


PRIORITY_RANK = {"production": 0, "interactive": 1, "background": 2, "lab": 3, "benchmark": 3}


@dataclass(frozen=True)
class SchedulerPolicy:
    revision: str = "m10-v1"
    reserve_minimum_bytes: int = 1_073_741_824
    reserve_percentage: float = 0.05
    runtime_margin_bytes: int = 268_435_456
    deployment_margin_minimum_bytes: int = 134_217_728
    deployment_margin_percentage: float = 0.10
    request_execution_floor_bytes: int = 67_108_864
    elevated_headroom_percentage: float = 0.20
    high_headroom_percentage: float = 0.10
    critical_headroom_percentage: float = 0.03
    recovery_extra_percentage: float = 0.03
    pressure_stable_seconds: int = 30
    eviction_cooldown_seconds: int = 60
    global_queue_limit: int = 128
    placement_history_limit: int = 500
    lab_paused: bool = False


@dataclass(frozen=True)
class LeaseAllocation:
    reserved_bytes: int
    materialized_bytes: int = 0

    @property
    def future_bytes(self) -> int:
        return max(0, self.reserved_bytes - self.materialized_bytes)


@dataclass(frozen=True)
class AccountingSnapshot:
    total_bytes: int
    observed_used_bytes: int | None
    resident_bytes: int
    future_lease_bytes: int
    reserve_bytes: int
    external_bytes: int
    schedulable_bytes: int
    attribution: AttributionConfidence
    invariant_delta_bytes: int
    pressure: PressureState
    # True while a managed residency on this accelerator was released after the latest GPU
    # telemetry sample: the observed usage still counts the freed memory as external.
    measurement_settling: bool = False


@dataclass(frozen=True)
class ResidentCandidate:
    deployment_id: str
    capability: str
    resident_bytes: int
    active_requests: int
    priority: str
    policy: str
    idle_since: datetime | None
    cold_load_ms: float
    last_used_at: datetime | None
    pinned: bool = False


@dataclass(frozen=True)
class PlacementInput:
    deployment_id: str
    capability: str
    node_id: str
    accelerator_id: str
    priority: str
    required_bytes: int
    cold_load_ms: float
    is_resident: bool
    envelope_stale: bool
    runtime_healthy: bool
    node_eligible: bool
    deadline_remaining_ms: float | None = None
    exclusive_reservation: bool = False


@dataclass(frozen=True)
class PlannedEviction:
    deployment_id: str
    capability: str
    expected_reclaimed_bytes: int
    reason: str


@dataclass(frozen=True)
class PlacementDecision:
    verdict: PlacementVerdict
    reason_codes: tuple[str, ...]
    required_bytes: int
    headroom_before_bytes: int
    headroom_after_bytes: int
    evictions: tuple[PlannedEviction, ...] = field(default_factory=tuple)
    fingerprint: str = ""

    def evidence(self) -> dict[str, Any]:
        result = asdict(self)
        result["verdict"] = self.verdict.value
        result["evictions"] = [asdict(item) for item in self.evictions]
        return result


def dynamic_reserve(total_bytes: int, policy: SchedulerPolicy) -> int:
    return max(
        policy.reserve_minimum_bytes,
        int(total_bytes * policy.reserve_percentage),
        policy.runtime_margin_bytes,
    )


def required_envelope(peak_bytes: int, policy: SchedulerPolicy) -> int:
    margin = max(
        policy.deployment_margin_minimum_bytes,
        int(peak_bytes * policy.deployment_margin_percentage),
    )
    return max(0, peak_bytes) + margin


def pressure_for(
    headroom: int, total: int, previous: PressureState = PressureState.NORMAL
) -> PressureState:
    ratio = headroom / total if total > 0 else 0.0
    thresholds = {
        PressureState.CRITICAL: 0.03,
        PressureState.HIGH: 0.10,
        PressureState.ELEVATED: 0.20,
    }
    if ratio <= thresholds[PressureState.CRITICAL]:
        return PressureState.CRITICAL
    if ratio <= thresholds[PressureState.HIGH]:
        return PressureState.HIGH
    if ratio <= thresholds[PressureState.ELEVATED]:
        return PressureState.ELEVATED
    # Recovery has a 3%-of-total gap. Persistence of the candidate state is
    # handled by the accelerator pressure record in the service.
    if previous == PressureState.CRITICAL and ratio <= 0.06:
        return previous
    if previous == PressureState.HIGH and ratio <= 0.13:
        return previous
    if previous == PressureState.ELEVATED and ratio <= 0.23:
        return previous
    return PressureState.NORMAL


def calculate_accounting(
    *,
    total_bytes: int,
    observed_used_bytes: int | None,
    resident_bytes: int,
    leases: list[LeaseAllocation],
    policy: SchedulerPolicy,
    telemetry_fresh: bool = True,
    previous_pressure: PressureState = PressureState.NORMAL,
) -> AccountingSnapshot:
    total = max(0, total_bytes)
    resident = max(0, resident_bytes)
    reserve = dynamic_reserve(total, policy)
    future = sum(item.future_bytes for item in leases)
    if observed_used_bytes is None or not telemetry_fresh:
        return AccountingSnapshot(
            total,
            observed_used_bytes,
            resident,
            future,
            reserve,
            max(0, total - resident),
            0,
            AttributionConfidence.UNKNOWN,
            0,
            PressureState.CRITICAL,
        )
    observed = min(total, max(0, observed_used_bytes))
    external = max(0, observed - resident)
    attributed = external + resident
    delta = observed - attributed
    tolerance = max(67_108_864, int(total * 0.01))
    confidence = (
        AttributionConfidence.KNOWN if abs(delta) <= tolerance else AttributionConfidence.ESTIMATED
    )
    # NVML used already contains resident allocations. Only the unmaterialized
    # portion of leases is additionally reserved, preventing double counting.
    schedulable = max(0, total - max(observed, resident) - future - reserve)
    pressure = pressure_for(schedulable, total, previous_pressure)
    return AccountingSnapshot(
        total,
        observed,
        resident,
        future,
        reserve,
        external,
        schedulable,
        confidence,
        delta,
        pressure,
    )


def _eviction_key(candidate: ResidentCandidate) -> tuple[int, int, float, float]:
    policy_penalty = {
        ResidencyPolicy.LAB_ONLY.value: 0,
        ResidencyPolicy.LOAD_ON_DEMAND.value: 1,
        ResidencyPolicy.KEEP_WARM.value: 2,
        ResidencyPolicy.ALWAYS_WARM.value: 10,
    }.get(candidate.policy, 5)
    last_use = candidate.last_used_at or candidate.idle_since or datetime.min.replace(tzinfo=UTC)
    # Safety/priority precede reload cost; among equivalent candidates evict
    # the cheaper and least-recently-used residency first.
    return (
        policy_penalty,
        -PRIORITY_RANK.get(candidate.priority, 4),
        candidate.cold_load_ms,
        last_use.timestamp(),
    )


def plan_placement(
    request: PlacementInput,
    snapshot: AccountingSnapshot,
    residents: list[ResidentCandidate],
    policy: SchedulerPolicy,
    *,
    global_queue_depth: int = 0,
) -> PlacementDecision:
    reasons: list[str] = []
    verdict: PlacementVerdict
    evictions: list[PlannedEviction] = []
    needed = max(policy.request_execution_floor_bytes, request.required_bytes)
    if not request.node_eligible or not request.runtime_healthy:
        verdict = PlacementVerdict.REJECT_HEALTH
        reasons.append("NODE_UNAVAILABLE" if not request.node_eligible else "RUNTIME_UNHEALTHY")
    elif request.envelope_stale or snapshot.attribution is AttributionConfidence.UNKNOWN:
        verdict = PlacementVerdict.REJECT_HEALTH
        reasons.append("SCHEDULER_STATE_STALE")
    elif policy.lab_paused and PRIORITY_RANK.get(request.priority, 4) >= PRIORITY_RANK["lab"]:
        verdict = PlacementVerdict.REJECT_POLICY
        reasons.append("POLICY_BLOCKED")
    elif request.exclusive_reservation:
        # An exclusive external grant (LoRA training) owns the card; a resident hit could
        # silently reload weights the residency record still counts as loaded.
        verdict = (
            PlacementVerdict.QUEUE
            if global_queue_depth < policy.global_queue_limit
            else PlacementVerdict.REJECT_CAPACITY
        )
        reasons.append(
            "EXCLUSIVE_EXTERNAL_RESERVATION" if verdict is PlacementVerdict.QUEUE else "QUEUE_FULL"
        )
    elif (
        request.deadline_remaining_ms is not None
        and not request.is_resident
        and request.cold_load_ms > request.deadline_remaining_ms
    ):
        verdict = PlacementVerdict.REJECT_POLICY
        reasons.append("DEADLINE_CANNOT_BE_MET")
    elif snapshot.pressure is PressureState.CRITICAL:
        verdict = PlacementVerdict.REJECT_CAPACITY
        reasons.append("EXTERNAL_GPU_PRESSURE")
    elif (
        snapshot.pressure in {PressureState.HIGH, PressureState.ELEVATED}
        and PRIORITY_RANK.get(request.priority, 4) >= PRIORITY_RANK["background"]
        and not request.is_resident
    ):
        verdict = (
            PlacementVerdict.QUEUE
            if global_queue_depth < policy.global_queue_limit
            else PlacementVerdict.REJECT_CAPACITY
        )
        reasons.append(
            "EXTERNAL_GPU_PRESSURE" if verdict is PlacementVerdict.QUEUE else "QUEUE_FULL"
        )
    elif needed <= snapshot.schedulable_bytes:
        verdict = PlacementVerdict.ADMIT
        reasons.append(
            "RESIDENT_WARM_HIT" if request.is_resident else "MEASURED_CAPACITY_AVAILABLE"
        )
    else:
        reclaim = 0
        for candidate in sorted(residents, key=_eviction_key):
            if (
                candidate.deployment_id == request.deployment_id
                or candidate.active_requests > 0
                or candidate.pinned
                or candidate.policy == ResidencyPolicy.ALWAYS_WARM.value
                or PRIORITY_RANK.get(candidate.priority, 4) < PRIORITY_RANK.get(request.priority, 4)
            ):
                continue
            reason = (
                "IDLE_LAB_EVICTED_FOR_PRODUCTION"
                if PRIORITY_RANK.get(request.priority, 4) <= PRIORITY_RANK["interactive"]
                and PRIORITY_RANK.get(candidate.priority, 4) >= PRIORITY_RANK["lab"]
                else "CAPACITY_REBALANCE"
            )
            evictions.append(
                PlannedEviction(
                    candidate.deployment_id, candidate.capability, candidate.resident_bytes, reason
                )
            )
            reclaim += candidate.resident_bytes
            if needed <= snapshot.schedulable_bytes + reclaim:
                break
        if needed <= snapshot.schedulable_bytes + reclaim:
            verdict = PlacementVerdict.ADMIT_AFTER_EVICTION
            reasons.append("MANAGED_IDLE_EVICTION_REQUIRED")
        elif any(item.active_requests > 0 for item in residents):
            verdict = PlacementVerdict.QUEUE
            reasons.append("RESIDENCY_CONFLICT")
            evictions = []
        else:
            verdict = PlacementVerdict.REJECT_CAPACITY
            reasons.append("INSUFFICIENT_SCHEDULABLE_VRAM")
            evictions = []
    if (
        verdict is PlacementVerdict.REJECT_CAPACITY
        and snapshot.measurement_settling
        and set(reasons) <= {"INSUFFICIENT_SCHEDULABLE_VRAM", "EXTERNAL_GPU_PRESSURE"}
    ):
        # Memory a managed runtime just released is not yet visible in telemetry. Waiting for
        # the next sample is safe (admission re-plans from fresh evidence); refusing is not.
        verdict = PlacementVerdict.QUEUE
        reasons = ["VRAM_RELEASE_SETTLING"]
    after = max(
        0,
        snapshot.schedulable_bytes
        + sum(item.expected_reclaimed_bytes for item in evictions)
        - (
            needed
            if verdict in {PlacementVerdict.ADMIT, PlacementVerdict.ADMIT_AFTER_EVICTION}
            else 0
        ),
    )
    evidence = {
        "policy_revision": policy.revision,
        "request": asdict(request),
        "snapshot": asdict(snapshot),
        "verdict": verdict.value,
        "reasons": reasons,
        "evictions": [asdict(item) for item in evictions],
    }
    fingerprint = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()
    return PlacementDecision(
        verdict,
        tuple(reasons),
        needed,
        snapshot.schedulable_bytes,
        after,
        tuple(evictions),
        fingerprint,
    )


@dataclass
class PressureHysteresis:
    state: PressureState = PressureState.NORMAL
    candidate: PressureState | None = None
    candidate_since: datetime | None = None
    changed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def observe(
        self, candidate: PressureState, now: datetime, stable_seconds: int = 30
    ) -> PressureState:
        if candidate == self.state:
            self.candidate = None
            self.candidate_since = None
            return self.state
        if self.candidate != candidate:
            self.candidate = candidate
            self.candidate_since = now
            return self.state
        if self.candidate_since and now - self.candidate_since >= timedelta(seconds=stable_seconds):
            self.state = candidate
            self.changed_at = now
            self.candidate = None
            self.candidate_since = None
        return self.state
