"""Complete, memory-bounded semantic fingerprints over authoritative control-plane identity.

A raw binary hash of a database file proves nothing useful about a restore: two correct
PostgreSQL clusters holding the same logical state differ byte for byte. Instead, every
authoritative table is hashed over its logical columns, secrets excluded, so a restored control
plane can be compared with the state that was backed up and every difference can be explained.

Current-truth tables (NVML telemetry, leases, residency, inventory runs) are deliberately excluded:
they must be re-measured after a restore, never resurrected from a snapshot.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Iterable
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Column, MetaData, Table, func, inspect, or_, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from modelforge_api.persistence.models import Base

_ROW_HASH_BATCH_SIZE = 16_384
_MAX_POSTGRES_COUNT = (1 << 63) - 1
FINGERPRINT_VERSION = "m15.2"
LEGACY_FINGERPRINT_VERSION = "m15.1"
AUDIT_CHECKPOINT_SOURCE_SCHEMA = "20260828_0022"
AUDIT_CHECKPOINT_CURRENT_SCHEMA = "20260830_0024"
NON_FINGERPRINT_INFRASTRUCTURE_TABLES = frozenset({"alembic_version"})
CONFIGURATION_TABLES = frozenset({"configuration_state", "configuration_revisions"})
CONFIGURATION_SCHEMA = "20260907_0025"
PROJECT_SCHEMA = "20260908_0026"
PROJECT_TABLES = frozenset({"project_onboarding"})
MANAGED_IDENTITY_SCHEMA = "20260908_0027"
MANAGED_IDENTITY_TABLES = frozenset({
    "managed_operator_state", "managed_operator_identities", "managed_operator_credentials",
})
SECRET_SCHEMA = "20260908_0028"  # noqa: S105 - schema identifier
SECRET_TABLES = frozenset({"platform_secret_state", "platform_secret_versions"})
SECRET_CURRENT_TABLES = frozenset({"platform_secret_tests", "platform_secret_activations"})
MODEL_UPDATE_SCHEMA = "20260909_0030"
MODEL_UPDATE_TABLES = frozenset({"model_update_watches", "model_update_notices"})
MODEL_UPDATE_TRANSIENT_COLUMNS = frozenset({"check_token", "check_until"})
SELECTED_COMPARISON_SCHEMA = "20260909_0033"
SERVING_GENERATION_SCHEMA = "20260910_0034"
MODEL_CHANGE_SCHEMA = "20260911_0035"
MODEL_CHANGE_TABLES = frozenset({"model_change_cases"})
PORTFOLIO_SCHEMA = "20260923_0036"
PORTFOLIO_TABLES = frozenset({"portfolio_reconciliation_runs", "portfolio_repository_observations"})
ALERT_NOTIFICATION_SCHEMA = "20260923_0037"
ALERT_NOTIFICATION_TABLES = frozenset({"alert_notification_deliveries"})
ALERT_NOTIFICATION_RESTORABLE_STATES = frozenset({"PENDING", "DISPATCHING", "RETRY_WAIT"})
LAB_EXECUTION_SCHEMA = "20260924_0038"
LAB_EXECUTION_TABLES = frozenset({"lab_execution_runs"})
BENCHMARK_RUN_SCHEMA = "20260924_0039"
BENCHMARK_RUN_MIGRATION_COLUMNS = frozenset(
    {
        "capability_deployment_id",
        "target_snapshot",
        "actor_subject",
        "idempotency_key",
        "request_fingerprint",
        "failure_code",
        "cancellation_requested_at",
        "created_at",
        "generation",
    }
)
BENCHMARK_RUN_SCHEMA_PROJECTION = "benchmark_run_schema_projection"
BENCHMARK_RUN_SCHEMA_OBSERVED = "benchmark_runs_schema_observed"
SELECTED_COMPARISON_TABLES = frozenset({"selected_model_comparisons"})
SELECTED_COMPARISON_TRANSIENT_COLUMNS = frozenset({"claim_token_hash", "claim_expires_at"})
SELECTED_COMPARISON_ACTIVE_STATUSES = frozenset({"pending", "running", "cancel_requested"})
SELECTED_COMPARISON_RESTORE_ERROR = "COMPARISON_RESTORE_INTERRUPTED"
CREATIVE_SCHEMA = "20260909_0029"
CREATIVE_GOVERNANCE_SCHEMA = "20260909_0031"
CREATIVE_ALLOCATION_TABLE = "external_creative_allocations"
CREATIVE_TABLES = frozenset({CREATIVE_ALLOCATION_TABLE, "external_creative_resources",
    "external_creative_action_attestations", "external_creative_profile_observations"})
CREATIVE_RESTORE_ERROR = "CREATIVE_RESTORE_INTERRUPTED"
DEPLOYED_SOURCE_SCHEMAS = frozenset({"20260909_0029", "20260909_0030", "20260909_0031", "20260909_0032", "20260909_0033"})
MANAGED_ACTIVATION_TABLE = "managed_operator_credential_activations"
# creative.cpu.resource@1, backported onto the live baseline as one revision. The four tables are
# authoritative history. Allocations that were queued or granted when a backup was taken are
# marked uncertain by restore reconciliation, so the source fingerprint carries an exact
# restore projection of that table instead of tolerating an arbitrary difference.
CREATIVE_CPU_SCHEMA = "20260909_0032a"
CREATIVE_CPU_ALLOCATION_TABLE = "external_creative_cpu_allocations"
CREATIVE_CPU_TABLES = frozenset({
    "external_creative_cpu_pools",
    "external_creative_cpu_resources",
    CREATIVE_CPU_ALLOCATION_TABLE,
    "external_creative_cpu_completions",
})
CREATIVE_CPU_RESTORE_ERROR = "CREATIVE_CPU_RESTORE_INTERRUPTED"
_PROJECT_CREATIVE_CPU: ContextVar[bool] = ContextVar("project_creative_cpu", default=False)
# 20261118_0040 joins the 1.2.4 production line (0032a) with the RC chain (0033..0039). A database
# at or after the merge, or one still carrying 0032a as a separate head, holds the CPU tables; a
# database that only followed the RC chain to 0033..0039 does not.
CREATIVE_CPU_MERGE_SCHEMA = "20261118_0040"


def _cpu_branch_applied(revision: str | None) -> bool:
    return revision == CREATIVE_CPU_SCHEMA or (
        isinstance(revision, str) and revision >= CREATIVE_CPU_MERGE_SCHEMA
    )


def _inner_schema(revision: str | None) -> str | None:
    """Match the non-CPU schema after the outer layer validates the CPU backport."""

    if revision == CREATIVE_CPU_SCHEMA:
        return "20260909_0032"
    if isinstance(revision, str) and revision >= CREATIVE_CPU_MERGE_SCHEMA:
        return BENCHMARK_RUN_SCHEMA
    return revision

# Column names carrying secret material never enter a fingerprint, even as a hash.
SENSITIVE_COLUMN_TOKENS = (
    "secret",
    "token",
    "password",
    "passphrase",
    "api_key",
    "private_key",
)

FINGERPRINT_GROUPS: dict[str, tuple[str, ...]] = {
    "alert_notifications": tuple(sorted(ALERT_NOTIFICATION_TABLES)),
    "portfolio": tuple(sorted(PORTFOLIO_TABLES)),
    "model_changes": tuple(sorted(MODEL_CHANGE_TABLES)),
    "external_creative": tuple(sorted(CREATIVE_TABLES)),
    "selected_comparisons": tuple(sorted(SELECTED_COMPARISON_TABLES)),
    "model_updates": tuple(sorted(MODEL_UPDATE_TABLES)),
    "external_creative_cpu": tuple(sorted(CREATIVE_CPU_TABLES)),
    "platform_secrets": tuple(sorted(SECRET_TABLES)),
    "managed_identities": tuple(sorted(MANAGED_IDENTITY_TABLES)),
    "configuration": ("configuration_state", "configuration_revisions"),
    "provenance": (
        "models",
        "model_revisions",
        "model_artifacts",
        "derived_artifacts",
        "derived_artifact_sources",
        "artifact_sets",
        "artifact_set_members",
        "upstream_snapshots",
        "upstream_files",
    ),
    "artifact_placement": (
        "storage_roots",
        "artifact_locations",
        "artifact_location_removal_records",
    ),
    "acquisition": (
        "download_plans",
        "download_plan_files",
        "artifact_jobs",
        "artifact_job_attempts",
        "artifact_inspections",
        "discovery_candidate_assessments",
    ),
    "registry": (
        "project_onboarding",
        "capabilities",
        "capability_contracts",
        "projects",
        "project_bindings",
        "project_evaluation_bindings",
        "embedding_spaces",
    ),
    "runtime": (
        "runtime_environments",
        "runtime_profiles",
        "runtime_compatibility_assessments",
        "execution_approvals",
        "deployment_candidates",
        "deployments",
        "resource_envelopes",
    ),
    "serving": (
        "capability_deployments",
        "capability_experiment_routes",
        "capability_resource_envelopes",
        "service_clients",
        "production_execution_approvals",
        "promotions",
    ),
    "evaluation": (
        "evaluation_suites",
        "evaluation_suite_revisions",
        "evaluation_cases",
        "evaluation_runs",
        "evaluation_case_results",
        "capability_evaluation_suites",
        "capability_evaluation_runs",
        "evaluation_comparisons",
        "model_comparisons",
        "advisor_policies",
        "advisor_recommendations",
        "retrieval_candidate_pools",
        "retrieval_pipeline_identities",
        "reranking_evaluation_runs",
        "reranking_case_results",
        "project_fit_evidence",
        "benchmark_suites",
        "benchmark_runs",
        "experiments",
        "recommendations",
    ),
    "lifecycle": (
        "lifecycle_subjects",
        "lifecycle_policy_revisions",
        "lifecycle_approval_requests",
        "lifecycle_approval_evidence",
        "lifecycle_promotion_plans",
        "lifecycle_rollback_snapshots",
        "lifecycle_operations",
        "lifecycle_canary_runs",
        "lifecycle_events",
        "retention_policy_revisions",
        "lifecycle_retention_records",
        "lifecycle_cleanup_plans",
    ),
    "migration": (
        "migration_validation_policy_revisions",
        "migration_plans",
        "migration_batch_checkpoints",
        "migration_validation_snapshots",
        "migration_shadow_sessions",
        "migration_rollback_snapshots",
        "migration_cutover_operations",
        "migration_events",
        "embedding_migrations",
        "migrations",
    ),
    "observability": (
        "service_level_indicators",
        "slo_policy_revisions",
        "slo_evaluations",
        "alert_rule_revisions",
        "operational_alerts",
        "alert_history_events",
        "maintenance_windows",
        "operational_incidents",
        "incident_timeline_events",
        "capacity_snapshots",
        "capacity_aggregates",
    ),
    "identity": (
        "compute_nodes",
        "accelerators",
        "node_enrollments",
        "node_credentials",
        "node_decommission_operations",
        "service_credentials",
    ),
    "scheduler_history": (
        "scheduler_policy_revisions",
        "placement_plans",
        "co_residency_evidence",
        "scheduler_evictions",
    ),
    "traffic_history": (
        "gateway_requests",
        "serving_jobs",
        "runtime_probes",
        "runtime_probe_metrics",
    ),
    "lab_execution": tuple(sorted(LAB_EXECUTION_TABLES)),
    "audit": ("audit_events", "audit_chain_heads"),
    "recovery": (
        "recovery_policy_revisions",
        "recovery_asset_records",
        "backup_sets",
        "backup_manifest_entries",
        "restore_plans",
        "restore_operations",
        "restore_operation_events",
        "artifact_recovery_operations",
    ),
}

# Current truth, not history: these must be re-measured by a running control plane after a
# restore. Restoring them would present a stale NVML or lease snapshot as present-day fact.
CURRENT_TRUTH_TABLES: frozenset[str] = frozenset(
    {
        "host_telemetry_latest",
        "accelerator_telemetry_latest",
        "storage_volume_states",
        "hardware_inventory_runs",
        "scheduler_accelerator_states",
        "residency_allocations",
        "serving_gpu_leases",
        "gpu_leases",
        MANAGED_ACTIVATION_TABLE,
        *SECRET_CURRENT_TABLES,
    }
)


@dataclass(frozen=True, slots=True)
class FingerprintCompatibility:
    """Explicit comparison mode for fingerprints spanning schema 0022 -> 0024."""

    compatible: bool
    mode: str
    allow_audit_checkpoint_introduction: bool
    reason: str


def _fingerprint_table_contract(
    fingerprint: dict[str, Any],
    *,
    expected_tables: frozenset[str],
    allow_legacy_unexpected_field_absent: bool = False,
) -> bool:
    tables = fingerprint.get("tables")
    digest = fingerprint.get("digest")
    unexpected_tables = fingerprint.get("unexpected_tables")
    physical_tables = fingerprint.get("physical_tables")
    if allow_legacy_unexpected_field_absent and "unexpected_tables" not in fingerprint:
        unexpected_tables = []
    current_truth = CURRENT_TRUTH_TABLES
    if not MANAGED_IDENTITY_TABLES & expected_tables:
        current_truth = current_truth - {MANAGED_ACTIVATION_TABLE}
    if not SECRET_TABLES & expected_tables:
        current_truth = current_truth - SECRET_CURRENT_TABLES
    expected_physical = expected_tables | current_truth
    if allow_legacy_unexpected_field_absent and "physical_tables" not in fingerprint:
        physical_tables = sorted(expected_physical)
    if (
        not isinstance(tables, dict)
        or set(tables) != set(expected_tables)
        or unexpected_tables != []
        or not isinstance(physical_tables, list)
        or any(not isinstance(name, str) for name in physical_tables)
        or physical_tables != sorted(set(physical_tables))
        or set(physical_tables) - NON_FINGERPRINT_INFRASTRUCTURE_TABLES != set(expected_physical)
        or not isinstance(digest, str)
        or len(digest) != 64
        or any(character not in "0123456789abcdef" for character in digest)
    ):
        return False
    for entry in tables.values():
        if not isinstance(entry, dict):
            return False
        status = entry.get("status")
        row_count = entry.get("row_count")
        table_digest = entry.get("digest")
        redacted_columns = entry.get("redacted_columns")
        if (
            not isinstance(redacted_columns, list)
            or any(not isinstance(column, str) for column in redacted_columns)
            or redacted_columns != sorted(set(redacted_columns))
        ):
            return False
        if status == "COMPLETE":
            if (
                not isinstance(row_count, int)
                or isinstance(row_count, bool)
                or row_count < 0
                or row_count > _MAX_POSTGRES_COUNT
                or not isinstance(table_digest, str)
                or len(table_digest) != 64
                or any(character not in "0123456789abcdef" for character in table_digest)
            ):
                return False
        else:
            return False
    return True


def _physical_table_transition_is_exact(
    source: dict[str, Any],
    restored: dict[str, Any],
    *,
    introduce_checkpoint: bool,
) -> bool:
    source_physical = source.get("physical_tables")
    restored_physical = restored.get("physical_tables")
    if not isinstance(restored_physical, list):
        return False
    if source_physical is None and introduce_checkpoint:
        return True
    if not isinstance(source_physical, list):
        return False
    expected = set(source_physical)
    if introduce_checkpoint:
        expected.add("audit_chain_heads")
    return set(restored_physical) == expected


def _has_single_complete_checkpoint(fingerprint: dict[str, Any]) -> bool:
    checkpoint = fingerprint["tables"]["audit_chain_heads"]
    return (
        isinstance(checkpoint, dict)
        and checkpoint.get("status") == "COMPLETE"
        and checkpoint.get("row_count") == 1
    )


def _without_configuration(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {
        **fingerprint,
        "tables": {
            key: value
            for key, value in fingerprint["tables"].items()
            if key not in CONFIGURATION_TABLES
        },
        "physical_tables": [
            name
            for name in fingerprint.get("physical_tables", [])
            if name not in CONFIGURATION_TABLES
        ],
    }


def _configuration_is_empty(fingerprint: dict[str, Any]) -> bool:
    empty = {
        "row_count": 0,
        "digest": hashlib.sha256(b"").hexdigest(),
        "status": "COMPLETE",
        "redacted_columns": [],
    }
    return all(fingerprint.get("tables", {}).get(name) == empty for name in CONFIGURATION_TABLES)


def _without_projects(fingerprint: dict[str, Any], *, legacy: bool) -> dict[str, Any]:
    tables = {key: value for key, value in fingerprint["tables"].items() if key not in PROJECT_TABLES}
    credential = tables.get("service_credentials", {})
    if legacy and "pre_onboarding" in credential:
        tables["service_credentials"] = credential["pre_onboarding"]
    return {**fingerprint, "tables": tables, "physical_tables": [
        name for name in fingerprint.get("physical_tables", []) if name not in PROJECT_TABLES
    ]}


def _empty_project_upgrade(fingerprint: dict[str, Any]) -> bool:
    empty = {"row_count": 0, "digest": hashlib.sha256(b"").hexdigest(), "status": "COMPLETE", "redacted_columns": []}
    credential = fingerprint.get("tables", {}).get("service_credentials", {})
    legacy = credential.get("pre_onboarding")
    return (
        all(fingerprint.get("tables", {}).get(name) == empty for name in PROJECT_TABLES)
        and credential.get("superseded_count") == 0
        and isinstance(legacy, dict)
        and legacy.get("status") == "COMPLETE"
        and legacy.get("row_count") == credential.get("row_count")
        and legacy.get("redacted_columns") == credential.get("redacted_columns")
    )


def _without_managed_identities(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {**fingerprint,
        "tables": {key: value for key, value in fingerprint["tables"].items() if key not in MANAGED_IDENTITY_TABLES},
        "physical_tables": [name for name in fingerprint.get("physical_tables", [])
                            if name not in MANAGED_IDENTITY_TABLES and name != MANAGED_ACTIVATION_TABLE]}


def _empty_managed_identity_upgrade(fingerprint: dict[str, Any]) -> bool:
    row_hash = hashlib.sha256(_canonical_row((0, 1))).digest()
    state_digest = hashlib.sha256(len(row_hash).to_bytes(4, "big") + row_hash).hexdigest()
    expected = {
        name: {"row_count": 1 if name == "managed_operator_state" else 0,
               "digest": state_digest if name == "managed_operator_state" else hashlib.sha256(b"").hexdigest(),
               "status": "COMPLETE", "redacted_columns": ["token_sha256"] if name == "managed_operator_credentials" else []}
        for name in MANAGED_IDENTITY_TABLES
    }
    return all(fingerprint.get("tables", {}).get(name) == value for name, value in expected.items())


def _without_secrets(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {**fingerprint,
        "tables": {name: entry for name, entry in fingerprint["tables"].items() if name not in SECRET_TABLES},
        "physical_tables": [name for name in fingerprint.get("physical_tables", [])
                            if name not in SECRET_TABLES | SECRET_CURRENT_TABLES]}


def _empty_secret_upgrade(fingerprint: dict[str, Any]) -> bool:
    row_hash = hashlib.sha256(_canonical_row((False, 0, 1))).digest()
    state_digest = hashlib.sha256(len(row_hash).to_bytes(4, "big") + row_hash).hexdigest()
    return all(fingerprint.get("tables", {}).get(name) == {
        "row_count": 1 if name == "platform_secret_state" else 0,
        "digest": state_digest if name == "platform_secret_state" else hashlib.sha256(b"").hexdigest(),
        "status": "COMPLETE",
        "redacted_columns": ["secret_ciphertext", "secret_nonce"] if name == "platform_secret_versions" else [],
    } for name in SECRET_TABLES)


def _pre_updates_tables() -> frozenset[str]:
    return _pre_comparison_tables() - MODEL_UPDATE_TABLES


def _pre_comparison_tables() -> frozenset[str]:
    return _core_tables() - SELECTED_COMPARISON_TABLES


def _without_selected_comparisons(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {**fingerprint,
        "tables": {name: entry for name, entry in fingerprint["tables"].items()
                   if name not in SELECTED_COMPARISON_TABLES},
        "physical_tables": [name for name in fingerprint.get("physical_tables", [])
                            if name not in SELECTED_COMPARISON_TABLES]}


def _empty_selected_comparison_upgrade(fingerprint: dict[str, Any]) -> bool:
    empty = {"row_count": 0, "digest": hashlib.sha256(b"").hexdigest(), "status": "COMPLETE",
             "redacted_columns": ["claim_token_hash"]}
    return bool(fingerprint.get("tables", {}).get("selected_model_comparisons") == {
        **empty, "restore_projection": empty,
    })


def _selected_comparison_recovery_matches(source: dict[str, Any], restored: dict[str, Any]) -> bool:
    before = source.get("tables", {}).get("selected_model_comparisons", {})
    after = restored.get("tables", {}).get("selected_model_comparisons", {})
    projection = before.get("restore_projection")
    actual = {name: value for name, value in after.items() if name != "restore_projection"}
    return (isinstance(projection, dict) and projection == actual
            and all(projection.get(name) == before.get(name) for name in ("row_count", "status", "redacted_columns"))
            and after.get("restore_projection") == actual)


def _without_model_updates(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {**fingerprint,
        "tables": {name: entry for name, entry in fingerprint["tables"].items()
                   if name not in MODEL_UPDATE_TABLES},
        "physical_tables": [name for name in fingerprint.get("physical_tables", [])
                            if name not in MODEL_UPDATE_TABLES]}


def _empty_model_update_upgrade(fingerprint: dict[str, Any]) -> bool:
    return all(fingerprint.get("tables", {}).get(name) == {
        "row_count": 0, "digest": hashlib.sha256(b"").hexdigest(), "status": "COMPLETE",
        "redacted_columns": ["check_token"] if name == "model_update_watches" else [],
    } for name in MODEL_UPDATE_TABLES)


def _without_model_changes(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {
        **fingerprint,
        "tables": {
            name: entry
            for name, entry in fingerprint["tables"].items()
            if name not in MODEL_CHANGE_TABLES
        },
        "physical_tables": [
            name
            for name in fingerprint.get("physical_tables", [])
            if name not in MODEL_CHANGE_TABLES
        ],
    }


def _without_portfolio(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {
        **fingerprint,
        "tables": {
            name: entry
            for name, entry in fingerprint["tables"].items()
            if name not in PORTFOLIO_TABLES
        },
        "physical_tables": [
            name
            for name in fingerprint.get("physical_tables", [])
            if name not in PORTFOLIO_TABLES
        ],
    }


def _portfolio_is_empty(fingerprint: dict[str, Any]) -> bool:
    empty = {
        "row_count": 0,
        "digest": hashlib.sha256(b"").hexdigest(),
        "status": "COMPLETE",
        "redacted_columns": [],
    }
    return all(fingerprint.get("tables", {}).get(name) == empty for name in PORTFOLIO_TABLES)


def _portfolio_has_rows(fingerprint: dict[str, Any]) -> bool:
    tables = fingerprint.get("tables", {})
    return any(
        isinstance(tables.get(name), dict)
        and isinstance(tables[name].get("row_count"), int)
        and tables[name].get("row_count", 0) > 0
        for name in PORTFOLIO_TABLES
    )


def _empty_model_change_upgrade(fingerprint: dict[str, Any]) -> bool:
    empty = {
        "row_count": 0,
        "digest": hashlib.sha256(b"").hexdigest(),
        "status": "COMPLETE",
        "redacted_columns": [],
    }
    return all(fingerprint.get("tables", {}).get(name) == empty for name in MODEL_CHANGE_TABLES)


def _pre_model_change_tables() -> frozenset[str]:
    return classified_tables() - MODEL_CHANGE_TABLES


def _core_tables() -> frozenset[str]:
    return (
        _pre_model_change_tables()
        - CREATIVE_TABLES
        - PORTFOLIO_TABLES
        - ALERT_NOTIFICATION_TABLES
        - LAB_EXECUTION_TABLES
    )


def _without_creative(fingerprint: dict[str, Any]) -> dict[str, Any]:
    """Projection seam; callers must validate the removed authoritative state first."""
    projected = {**fingerprint,
        "tables": {name: entry for name, entry in fingerprint["tables"].items() if name not in CREATIVE_TABLES}}
    if "physical_tables" in fingerprint:
        projected["physical_tables"] = [name for name in fingerprint["physical_tables"] if name not in CREATIVE_TABLES]
    return projected


def _deployed_tables(schema: str) -> frozenset[str]:
    expected = _core_tables()
    if schema < ALERT_NOTIFICATION_SCHEMA:
        expected -= ALERT_NOTIFICATION_TABLES
    if schema < SELECTED_COMPARISON_SCHEMA:
        expected -= SELECTED_COMPARISON_TABLES
    if schema < MODEL_UPDATE_SCHEMA:
        expected -= MODEL_UPDATE_TABLES
    if schema >= ALERT_NOTIFICATION_SCHEMA:
        expected |= ALERT_NOTIFICATION_TABLES
    if schema >= CREATIVE_GOVERNANCE_SCHEMA:
        return expected | CREATIVE_TABLES
    return expected | {CREATIVE_ALLOCATION_TABLE}


def _watch_controls_for_core(fingerprint: dict[str, Any]) -> dict[str, Any]:
    entry = fingerprint.get("tables", {}).get("model_update_watches")
    if not isinstance(entry, dict) or "hub_controls_projection" not in entry:
        return fingerprint
    return {**fingerprint, "tables": {**fingerprint["tables"],
                                     "model_update_watches": entry["hub_controls_projection"]}}


def _valid_watch_projection(fingerprint: dict[str, Any]) -> bool:
    entry = fingerprint.get("tables", {}).get("model_update_watches")
    if not isinstance(entry, dict):
        return False
    projection = entry.get("hub_controls_projection")
    if not isinstance(projection, dict):
        return entry == {"row_count": 0, "digest": hashlib.sha256(b"").hexdigest(),
                         "status": "COMPLETE", "redacted_columns": ["check_token"]}
    return all(projection.get(key) == entry.get(key) for key in ("row_count", "status", "redacted_columns"))


def _creative_recovery_matches(source: dict[str, Any], restored: dict[str, Any]) -> bool:
    empty = {"row_count": 0, "digest": hashlib.sha256(b"").hexdigest(),
             "status": "COMPLETE", "redacted_columns": []}
    for name in CREATIVE_TABLES:
        before, after = source.get("tables", {}).get(name), restored.get("tables", {}).get(name)
        if before is None:
            if after is not None and after != (dict(empty, restore_projection=empty) if name == CREATIVE_ALLOCATION_TABLE else empty):
                return False
        elif after is None:
            return False
        elif name == CREATIVE_ALLOCATION_TABLE:
            projection = before.get("restore_projection", before)
            actual = {key: value for key, value in after.items() if key != "restore_projection"}
            if (projection != actual or after.get("restore_projection", actual) != actual
                    or any(projection.get(key) != before.get(key) for key in ("row_count", "status", "redacted_columns"))):
                return False
        elif before != after:
            return False
    return True


def _without_alert_notifications(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {
        **fingerprint,
        "tables": {
            name: entry
            for name, entry in fingerprint.get("tables", {}).items()
            if name not in ALERT_NOTIFICATION_TABLES
        },
        "physical_tables": [
            name
            for name in fingerprint.get("physical_tables", [])
            if name not in ALERT_NOTIFICATION_TABLES
        ],
    }


def _alert_notifications_empty(fingerprint: dict[str, Any]) -> bool:
    empty = {
        "row_count": 0,
        "digest": hashlib.sha256(b"").hexdigest(),
        "status": "COMPLETE",
        "redacted_columns": ["claim_token_hash"],
        "restore_projection": {
            "row_count": 0,
            "digest": hashlib.sha256(b"").hexdigest(),
            "status": "COMPLETE",
            "redacted_columns": ["claim_token_hash"],
        },
    }
    return all(fingerprint.get("tables", {}).get(name) == empty for name in ALERT_NOTIFICATION_TABLES)


def _alert_notifications_have_rows(fingerprint: dict[str, Any]) -> bool:
    return any(
        isinstance(fingerprint.get("tables", {}).get(name), dict)
        and int(fingerprint["tables"][name].get("row_count") or 0) > 0
        for name in ALERT_NOTIFICATION_TABLES
    )


def _alert_notification_recovery_matches(
    source: dict[str, Any], restored: dict[str, Any]
) -> bool:
    for name in ALERT_NOTIFICATION_TABLES:
        before = source.get("tables", {}).get(name)
        after = restored.get("tables", {}).get(name)
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        projection = before.get("restore_projection")
        actual = {key: value for key, value in after.items() if key != "restore_projection"}
        if (
            not isinstance(projection, dict)
            or projection != actual
            or after.get("restore_projection") != actual
            or any(
                projection.get(key) != before.get(key)
                for key in ("row_count", "status", "redacted_columns")
            )
        ):
            return False
    return True


def _generation_for_core(fingerprint: dict[str, Any]) -> dict[str, Any]:
    entry = fingerprint.get("tables", {}).get("capability_contracts", {})
    projection = entry.get("serving_generation_projection")
    if not isinstance(projection, dict):
        return fingerprint
    return {**fingerprint, "tables": {**fingerprint["tables"], "capability_contracts": projection}}


def _without_lab_execution(fingerprint: dict[str, Any]) -> dict[str, Any]:
    """Project post-0037 schema additions only when their state remains legacy-compatible."""
    tables = {
        name: entry
        for name, entry in fingerprint.get("tables", {}).items()
        if name not in LAB_EXECUTION_TABLES
    }
    serving_jobs = tables.get("serving_jobs")
    if isinstance(serving_jobs, dict):
        projection = serving_jobs.get("lab_execution_projection")
        if isinstance(projection, dict) and isinstance(projection.get("base"), dict):
            tables["serving_jobs"] = projection["base"]
    if _benchmark_runs_legacy_upgrade_is_safe(fingerprint):
        tables["benchmark_runs"] = fingerprint["tables"]["benchmark_runs"][
            BENCHMARK_RUN_SCHEMA_PROJECTION
        ]["base"]
    return {
        **fingerprint,
        "tables": tables,
        "physical_tables": [
            name
            for name in fingerprint.get("physical_tables", [])
            if name not in LAB_EXECUTION_TABLES
        ],
    }


def _valid_table_digest_entry(entry: Any) -> bool:
    if not isinstance(entry, dict):
        return False
    row_count = entry.get("row_count")
    digest = entry.get("digest")
    redacted_columns = entry.get("redacted_columns")
    return (
        entry.get("status") == "COMPLETE"
        and isinstance(row_count, int)
        and not isinstance(row_count, bool)
        and 0 <= row_count <= _MAX_POSTGRES_COUNT
        and isinstance(digest, str)
        and len(digest) == 64
        and all(character in "0123456789abcdef" for character in digest)
        and isinstance(redacted_columns, list)
        and all(isinstance(column, str) for column in redacted_columns)
        and redacted_columns == sorted(set(redacted_columns))
        and set(entry) == {"row_count", "digest", "status", "redacted_columns"}
    )


def _valid_lab_execution_projection(fingerprint: dict[str, Any]) -> bool:
    tables = fingerprint.get("tables")
    serving_jobs = tables.get("serving_jobs") if isinstance(tables, dict) else None
    projection = serving_jobs.get("lab_execution_projection") if isinstance(serving_jobs, dict) else None
    if not isinstance(serving_jobs, dict) or not isinstance(projection, dict):
        return False
    base = projection.get("base")
    run_link_count = projection.get("run_link_count")
    run_link_digest = projection.get("run_link_digest")
    return (
        isinstance(base, dict)
        and _valid_table_digest_entry(base)
        and isinstance(run_link_count, int)
        and not isinstance(run_link_count, bool)
        and run_link_count >= 0
        and isinstance(run_link_digest, str)
        and len(run_link_digest) == 64
        and all(character in "0123456789abcdef" for character in run_link_digest)
        and set(projection) == {"base", "run_link_count", "run_link_digest"}
        and set(serving_jobs) == {*base, "lab_execution_projection"}
        and serving_jobs.get("status") == base.get("status")
        and serving_jobs.get("row_count") == base.get("row_count")
        and serving_jobs.get("redacted_columns") == base.get("redacted_columns")
    )


def _lab_execution_upgrade_is_empty(fingerprint: dict[str, Any]) -> bool:
    empty = {
        "row_count": 0,
        "digest": hashlib.sha256(b"").hexdigest(),
        "status": "COMPLETE",
        "redacted_columns": [],
    }
    entry = fingerprint.get("tables", {}).get("lab_execution_runs")
    return (
        entry == empty
        and _valid_lab_execution_projection(fingerprint)
        and fingerprint["tables"]["serving_jobs"]["lab_execution_projection"][
            "run_link_count"
        ]
        == 0
        and fingerprint["tables"]["serving_jobs"]["lab_execution_projection"][
            "run_link_digest"
        ]
        == hashlib.sha256(b"").hexdigest()
    )


def _lab_execution_state_matches(
    source: dict[str, Any], restored: dict[str, Any]
) -> bool:
    if source.get("tables", {}).get("lab_execution_runs") != restored.get("tables", {}).get(
        "lab_execution_runs"
    ):
        return False
    if not _valid_lab_execution_projection(source) or not _valid_lab_execution_projection(restored):
        return False
    source_projection = source["tables"]["serving_jobs"]["lab_execution_projection"]
    restored_projection = restored["tables"]["serving_jobs"]["lab_execution_projection"]
    return all(
        source_projection[key] == restored_projection[key]
        for key in ("run_link_count", "run_link_digest")
    )


def _benchmark_runs_projection_present(fingerprint: dict[str, Any]) -> bool:
    entry = fingerprint.get("tables", {}).get("benchmark_runs")
    return isinstance(entry, dict) and BENCHMARK_RUN_SCHEMA_PROJECTION in entry


def _benchmark_runs_schema_observed(fingerprint: dict[str, Any]) -> bool:
    entry = fingerprint.get("tables", {}).get("benchmark_runs")
    return isinstance(entry, dict) and entry.get(BENCHMARK_RUN_SCHEMA_OBSERVED) is True


def _valid_benchmark_runs_projection(fingerprint: dict[str, Any]) -> bool:
    entry = fingerprint.get("tables", {}).get("benchmark_runs")
    projection = (
        entry.get(BENCHMARK_RUN_SCHEMA_PROJECTION) if isinstance(entry, dict) else None
    )
    if not isinstance(entry, dict) or not isinstance(projection, dict):
        return False
    base = projection.get("base")
    non_legacy_row_count = projection.get("non_legacy_row_count")
    if not isinstance(base, dict):
        return False
    return (
        set(entry) == {
            "row_count",
            "digest",
            "status",
            "redacted_columns",
            BENCHMARK_RUN_SCHEMA_PROJECTION,
        }
        and _valid_table_digest_entry(base)
        and set(projection) == {"base", "non_legacy_row_count"}
        and isinstance(non_legacy_row_count, int)
        and not isinstance(non_legacy_row_count, bool)
        and 0 <= non_legacy_row_count <= base["row_count"]
        and all(
            entry.get(key) == base.get(key)
            for key in ("row_count", "status", "redacted_columns")
        )
        and _valid_table_digest_entry({key: entry[key] for key in (
            "row_count", "digest", "status", "redacted_columns"
        )})
    )


def _benchmark_runs_legacy_upgrade_is_safe(fingerprint: dict[str, Any]) -> bool:
    return (
        _valid_benchmark_runs_projection(fingerprint)
        and fingerprint["tables"]["benchmark_runs"][BENCHMARK_RUN_SCHEMA_PROJECTION][
            "non_legacy_row_count"
        ]
        == 0
    )


def _without_benchmark_runs_schema(fingerprint: dict[str, Any]) -> dict[str, Any]:
    """Project migration-0039 columns away after validating their restore state."""
    tables = dict(fingerprint.get("tables", {}))
    entry = tables.get("benchmark_runs")
    projection = (
        entry.get(BENCHMARK_RUN_SCHEMA_PROJECTION) if isinstance(entry, dict) else None
    )
    if isinstance(projection, dict) and isinstance(projection.get("base"), dict):
        tables["benchmark_runs"] = projection["base"]
    return {**fingerprint, "tables": tables}


def _lab_execution_fingerprint_present(fingerprint: dict[str, Any]) -> bool:
    tables = fingerprint.get("tables")
    physical_tables = fingerprint.get("physical_tables")
    serving_jobs = tables.get("serving_jobs") if isinstance(tables, dict) else None
    return bool(
        (isinstance(tables, dict) and LAB_EXECUTION_TABLES & set(tables))
        or (
            isinstance(physical_tables, list)
            and any(isinstance(name, str) and name in LAB_EXECUTION_TABLES for name in physical_tables)
        )
        or (
            isinstance(serving_jobs, dict)
            and (
                "lab_execution_projection" in serving_jobs
                or serving_jobs.get("lab_execution_schema_observed") is True
            )
        )
    )


_EMPTY_TABLE_DIGEST = hashlib.sha256(b"").hexdigest()


def _without_creative_cpu(fingerprint: dict[str, Any]) -> dict[str, Any]:
    # Preserve absent keys: genuine m15.1 fingerprints carry no physical-table inventory.
    result = dict(fingerprint)
    if isinstance(fingerprint.get("tables"), dict):
        result["tables"] = {
            name: entry for name, entry in fingerprint["tables"].items()
            if name not in CREATIVE_CPU_TABLES
        }
    if isinstance(fingerprint.get("physical_tables"), list):
        result["physical_tables"] = [
            name for name in fingerprint["physical_tables"] if name not in CREATIVE_CPU_TABLES
        ]
    return result


def _empty_creative_cpu(fingerprint: dict[str, Any]) -> bool:
    empty = {"row_count": 0, "digest": _EMPTY_TABLE_DIGEST, "status": "COMPLETE",
             "redacted_columns": []}
    tables = fingerprint.get("tables", {})
    return all(
        tables.get(name) == (
            {**empty, "restore_projection": empty} if name == CREATIVE_CPU_ALLOCATION_TABLE
            else empty
        )
        for name in CREATIVE_CPU_TABLES
    )


def _creative_cpu_complete(fingerprint: dict[str, Any]) -> bool:
    tables = fingerprint.get("tables", {})
    return all(
        isinstance(tables.get(name), dict) and tables[name].get("status") == "COMPLETE"
        for name in CREATIVE_CPU_TABLES
    )


def _creative_cpu_recovery_matches(source: dict[str, Any], restored: dict[str, Any]) -> bool:
    """Pools, resources and completions are exact; allocations equal the restore projection."""

    for name in CREATIVE_CPU_TABLES:
        before = source.get("tables", {}).get(name)
        after = restored.get("tables", {}).get(name)
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        if name != CREATIVE_CPU_ALLOCATION_TABLE:
            if before != after:
                return False
            continue
        projection = before.get("restore_projection")
        actual = {key: value for key, value in after.items() if key != "restore_projection"}
        if (
            not isinstance(projection, dict)
            or projection != actual
            # After reconciliation nothing is queued or granted, so the restored table is its
            # own projection. Anything else means reconciliation did not run or was bypassed.
            or after.get("restore_projection") != actual
            or any(projection.get(key) != before.get(key)
                   for key in ("row_count", "status", "redacted_columns"))
        ):
            return False
    return True


def _pre_creative_cpu_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    token = _PROJECT_CREATIVE_CPU.set(True)
    try:
        return fingerprint_compatibility(
            source, restored, source_schema_revision=source_schema_revision
        )
    finally:
        _PROJECT_CREATIVE_CPU.reset(token)


def _pre_creative_cpu_audit(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    token = _PROJECT_CREATIVE_CPU.set(True)
    try:
        return audit_fingerprint_differences_are_compatible(source, restored, contract)
    finally:
        _PROJECT_CREATIVE_CPU.reset(token)


def _creative_cpu_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    source_has = bool(CREATIVE_CPU_TABLES & set(source.get("tables", {})))
    restored_has = bool(CREATIVE_CPU_TABLES & set(restored.get("tables", {})))
    if _cpu_branch_applied(source_schema_revision):
        # The CPU group must be complete on both sides. The rest of the table set belongs to the
        # source schema (a 0032a backup predates the RC tables), which the inner layers judge.
        valid = _creative_cpu_complete(source) and _creative_cpu_complete(restored)
        # The exact restore projection of allocations is enforced by the audit-difference gate
        # (``_creative_cpu_audit_compatible``), which READY also requires.
        if not valid:
            return FingerprintCompatibility(
                False, "INCOMPATIBLE", False,
                "CPU creative state at schema 0032a or later requires a complete authoritative table proof",
            )
        base = _pre_creative_cpu_compatibility(
            _without_creative_cpu(source), _without_creative_cpu(restored),
            source_schema_revision=_inner_schema(source_schema_revision),
        )
        return FingerprintCompatibility(
            base.compatible,
            f"CREATIVE_CPU_STRICT|{base.mode}" if base.compatible else "INCOMPATIBLE",
            base.allow_audit_checkpoint_introduction, base.reason,
        )
    if source_has:
        if not _empty_creative_cpu(source) or (restored_has and not _empty_creative_cpu(restored)):
            return FingerprintCompatibility(
                False, "INCOMPATIBLE", False, "CPU creative state cannot exist before schema 0032a"
            )
        return _pre_creative_cpu_compatibility(
            _without_creative_cpu(source), _without_creative_cpu(restored),
            source_schema_revision=_inner_schema(source_schema_revision),
        )
    if restored_has:
        if not _creative_cpu_complete(restored) or not _empty_creative_cpu(restored):
            return FingerprintCompatibility(
                False, "INCOMPATIBLE", False,
                "schema-0032a upgrade may introduce only empty CPU creative state",
            )
        base = _pre_creative_cpu_compatibility(
            _without_creative_cpu(source), _without_creative_cpu(restored),
            source_schema_revision=_inner_schema(source_schema_revision),
        )
        return FingerprintCompatibility(
            base.compatible,
            f"CREATIVE_CPU_UPGRADE|{base.mode}" if base.compatible else "INCOMPATIBLE",
            base.allow_audit_checkpoint_introduction, base.reason,
        )
    # Neither side records CPU state. A pre-0032a fingerprint never lists the CPU tables, so
    # remove them from the physical-table inventory as well before the live layers compare.
    return _pre_creative_cpu_compatibility(
        _without_creative_cpu(source), _without_creative_cpu(restored),
        source_schema_revision=_inner_schema(source_schema_revision),
    )


def _creative_cpu_audit_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    source_has = bool(CREATIVE_CPU_TABLES & set(source.get("tables", {})))
    restored_has = bool(CREATIVE_CPU_TABLES & set(restored.get("tables", {})))
    if contract.mode.startswith("CREATIVE_CPU_STRICT|"):
        # The contract does not carry its schema; re-derive it for both CPU-bearing heads.
        verified = [
            fingerprint_compatibility(source, restored, source_schema_revision=revision)
            for revision in (CREATIVE_CPU_SCHEMA, CREATIVE_CPU_MERGE_SCHEMA)
        ]
        return (
            any(item.compatible and item.mode == contract.mode for item in verified)
            and _creative_cpu_recovery_matches(source, restored)
            and _pre_creative_cpu_audit(
                _without_creative_cpu(source), _without_creative_cpu(restored),
                FingerprintCompatibility(
                    True, contract.mode.removeprefix("CREATIVE_CPU_STRICT|"),
                    contract.allow_audit_checkpoint_introduction, contract.reason,
                ),
            )
        )
    if contract.mode.startswith("CREATIVE_CPU_UPGRADE|"):
        return (
            not source_has
            and _creative_cpu_complete(restored)
            and _empty_creative_cpu(restored)
            and _pre_creative_cpu_audit(
                _without_creative_cpu(source), _without_creative_cpu(restored),
                FingerprintCompatibility(
                    True, contract.mode.removeprefix("CREATIVE_CPU_UPGRADE|"),
                    contract.allow_audit_checkpoint_introduction, contract.reason,
                ),
            )
        )
    if source_has:
        if not _empty_creative_cpu(source) or (restored_has and not _empty_creative_cpu(restored)):
            return False
        return _pre_creative_cpu_audit(
            _without_creative_cpu(source), _without_creative_cpu(restored), contract
        )
    if restored_has:
        return False
    return _pre_creative_cpu_audit(
        _without_creative_cpu(source), _without_creative_cpu(restored), contract
    )


def fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if not _PROJECT_CREATIVE_CPU.get():
        for origin, fingerprint in (("source", source), ("restored", restored)):
            tables = fingerprint.get("tables")
            if isinstance(tables, dict):
                truncated = sorted(
                    name for name in classified_tables()
                    if isinstance(tables.get(name), dict) and tables[name].get("status") == "BOUNDED"
                )
                if truncated:
                    return FingerprintCompatibility(
                        False, "INCOMPATIBLE", False,
                        f"{origin} fingerprint has partial row coverage for {', '.join(truncated)}",
                    )
        return _creative_cpu_compatibility(
            source, restored, source_schema_revision=source_schema_revision
        )
    schema = source_schema_revision
    source_names = set(source.get("tables", {}))
    restored_names = set(restored.get("tables", {}))
    if _benchmark_runs_schema_observed(source) or _benchmark_runs_schema_observed(restored):
        return FingerprintCompatibility(
            False,
            "INCOMPATIBLE",
            False,
            "benchmark_runs physical columns do not match a complete declared schema",
        )
    source_has_benchmark_projection = _benchmark_runs_projection_present(source)
    restored_has_benchmark_projection = _benchmark_runs_projection_present(restored)
    if schema == BENCHMARK_RUN_SCHEMA:
        if not (
            _fingerprint_table_contract(source, expected_tables=classified_tables())
            and _fingerprint_table_contract(restored, expected_tables=classified_tables())
            and _valid_benchmark_runs_projection(source)
            and _valid_benchmark_runs_projection(restored)
            and source["tables"]["benchmark_runs"] == restored["tables"]["benchmark_runs"]
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "schema-0039 benchmark operator history requires exact retention",
            )
        base = fingerprint_compatibility(
            _without_benchmark_runs_schema(source),
            _without_benchmark_runs_schema(restored),
            source_schema_revision=LAB_EXECUTION_SCHEMA,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"BENCHMARK_RUNS_STRICT|{base.mode}" if base.compatible else "INCOMPATIBLE",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if source_has_benchmark_projection:
        return FingerprintCompatibility(
            False,
            "INCOMPATIBLE",
            False,
            "pre-0039 source contains future benchmark operator evidence",
        )
    if restored_has_benchmark_projection:
        source_benchmark_runs = source.get("tables", {}).get("benchmark_runs")
        if not isinstance(schema, str) or schema >= BENCHMARK_RUN_SCHEMA:
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "benchmark schema projection requires a known pre-0039 source revision",
            )
        if not (
            _fingerprint_table_contract(restored, expected_tables=classified_tables())
            and _valid_table_digest_entry(source_benchmark_runs)
            and _benchmark_runs_legacy_upgrade_is_safe(restored)
            and source_benchmark_runs
            == restored["tables"]["benchmark_runs"][BENCHMARK_RUN_SCHEMA_PROJECTION]["base"]
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "schema-0039 upgrade may add only default benchmark metadata while preserving legacy rows",
            )
        base = fingerprint_compatibility(
            source,
            _without_benchmark_runs_schema(restored),
            source_schema_revision=schema,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"BENCHMARK_RUNS_UPGRADE|{schema}|{base.mode}" if base.compatible else "INCOMPATIBLE",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if schema == LAB_EXECUTION_SCHEMA:
        valid_contract = (
            _fingerprint_table_contract(source, expected_tables=classified_tables())
            and _fingerprint_table_contract(restored, expected_tables=classified_tables())
        )
        if not valid_contract or not _lab_execution_state_matches(source, restored):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "schema-0038 LAB run history and serving-job links require exact retention",
            )
        base = fingerprint_compatibility(
            _without_lab_execution(source),
            _without_lab_execution(restored),
            source_schema_revision=ALERT_NOTIFICATION_SCHEMA,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"LAB_EXECUTION_STRICT|{base.mode}" if base.compatible else "INCOMPATIBLE",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if isinstance(schema, str) and schema < LAB_EXECUTION_SCHEMA:
        source_has_lab = _lab_execution_fingerprint_present(source)
        restored_has_lab = _lab_execution_fingerprint_present(restored)
        if source_has_lab:
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "pre-0038 source contains future LAB schema or execution evidence",
            )
        if restored_has_lab:
            if not (
                _fingerprint_table_contract(restored, expected_tables=classified_tables())
                and _lab_execution_upgrade_is_empty(restored)
            ):
                return FingerprintCompatibility(
                    False,
                    "INCOMPATIBLE",
                    False,
                    "schema-0038 upgrade may introduce only an empty LAB table and unlinked serving jobs",
                )
            base = fingerprint_compatibility(
                source,
                _without_lab_execution(restored),
                source_schema_revision=schema,
            )
            return FingerprintCompatibility(
                base.compatible,
                f"LAB_EXECUTION_UPGRADE|{schema}|{base.mode}" if base.compatible else "INCOMPATIBLE",
                base.allow_audit_checkpoint_introduction,
                base.reason,
            )
    if schema == ALERT_NOTIFICATION_SCHEMA:
        if not (
            _fingerprint_table_contract(source, expected_tables=_pre_lab_execution_tables())
            and _fingerprint_table_contract(restored, expected_tables=_pre_lab_execution_tables())
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "current alert notification history requires the complete schema-0037 table contract",
            )
        base = fingerprint_compatibility(
            _without_alert_notifications(source),
            _without_alert_notifications(restored),
            source_schema_revision=PORTFOLIO_SCHEMA,
        )
        notification_match = _alert_notification_recovery_matches(source, restored)
        return FingerprintCompatibility(
            base.compatible and notification_match,
            f"ALERT_NOTIFICATION_STRICT|{base.mode}" if base.compatible and notification_match else "INCOMPATIBLE",
            base.allow_audit_checkpoint_introduction,
            base.reason if notification_match else "alert deliveries differ beyond the exact pending-to-held restore projection",
        )
    if ALERT_NOTIFICATION_TABLES & restored_names:
        if not isinstance(schema, str) or schema >= ALERT_NOTIFICATION_SCHEMA:
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "alert notification history predates its declared migration",
            )
        if not _alert_notifications_empty(restored):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "schema-0037 upgrade may introduce only empty alert notification history",
            )
        if _alert_notifications_have_rows(source):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "alert notification history predates its declared migration",
            )
        base = fingerprint_compatibility(
            _without_alert_notifications(source),
            _without_alert_notifications(restored),
            source_schema_revision=schema,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"ALERT_NOTIFICATION_UPGRADE|{base.mode}",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if ALERT_NOTIFICATION_TABLES & source_names:
        return FingerprintCompatibility(
            False,
            "INCOMPATIBLE",
            False,
            "alert notification history cannot exist before schema 0037",
        )
    if schema == PORTFOLIO_SCHEMA:
        if not (
            _fingerprint_table_contract(
                source, expected_tables=_pre_lab_execution_tables() - ALERT_NOTIFICATION_TABLES
            )
            and _fingerprint_table_contract(
                restored, expected_tables=_pre_lab_execution_tables() - ALERT_NOTIFICATION_TABLES
            )
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "current portfolio history requires the complete schema-0036 table contract",
            )
        base = fingerprint_compatibility(
            _without_portfolio(source),
            _without_portfolio(restored),
            source_schema_revision=MODEL_CHANGE_SCHEMA,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"PORTFOLIO_STRICT|{base.mode}",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if PORTFOLIO_TABLES & restored_names:
        if _portfolio_has_rows(source):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "portfolio history predates its declared migration",
            )
        if (
            not _portfolio_is_empty(restored)
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "schema-0036 upgrade may introduce only empty portfolio history",
            )
        base = fingerprint_compatibility(
            _without_portfolio(source),
            _without_portfolio(restored),
            source_schema_revision=schema,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"PORTFOLIO_UPGRADE|{base.mode}",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if _portfolio_has_rows(source):
        return FingerprintCompatibility(
            False,
            "INCOMPATIBLE",
            False,
            "portfolio history cannot exist before schema 0036",
        )
    if schema == MODEL_CHANGE_SCHEMA:
        if not (
            _fingerprint_table_contract(
                source,
                expected_tables=_pre_lab_execution_tables() - PORTFOLIO_TABLES - ALERT_NOTIFICATION_TABLES,
            )
            and _fingerprint_table_contract(
                restored,
                expected_tables=_pre_lab_execution_tables() - PORTFOLIO_TABLES - ALERT_NOTIFICATION_TABLES,
            )
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "current model change history requires the complete schema-0035 table contract",
            )
        base = fingerprint_compatibility(
            _without_model_changes(source),
            _without_model_changes(restored),
            source_schema_revision=SERVING_GENERATION_SCHEMA,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"MODEL_CHANGE_STRICT|{base.mode}",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if MODEL_CHANGE_TABLES & restored_names:
        if MODEL_CHANGE_TABLES & source_names:
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "model change history predates its declared migration",
            )
        if (
            not _fingerprint_table_contract(
                restored,
                expected_tables=_pre_lab_execution_tables() - PORTFOLIO_TABLES - ALERT_NOTIFICATION_TABLES,
            )
            or not _empty_model_change_upgrade(restored)
        ):
            return FingerprintCompatibility(
                False,
                "INCOMPATIBLE",
                False,
                "schema-0035 upgrade may introduce only empty model change history",
            )
        base = fingerprint_compatibility(
            source,
            _without_model_changes(restored),
            source_schema_revision=schema,
        )
        return FingerprintCompatibility(
            base.compatible,
            f"MODEL_CHANGE_UPGRADE|{base.mode}",
            base.allow_audit_checkpoint_introduction,
            base.reason,
        )
    if MODEL_CHANGE_TABLES & source_names:
        return FingerprintCompatibility(
            False,
            "INCOMPATIBLE",
            False,
            "model change history cannot exist before schema 0035",
        )

    before = source.get("tables", {}).get("capability_contracts", {})
    after = restored.get("tables", {}).get("capability_contracts", {})
    projection = before.get("serving_generation_projection")
    current = source_schema_revision == SERVING_GENERATION_SCHEMA
    if current and (projection is not None or "serving_generation_projection" in after):
        return FingerprintCompatibility(False, "INCOMPATIBLE", False, "current serving generation cannot be projected away")
    if projection is not None and (
        not isinstance(projection, dict) or "serving_generation_projection" in after
        or not all(projection.get(key) == before.get(key)
                   for key in ("row_count", "status", "redacted_columns"))
        or projection.get("status") != "COMPLETE"
    ):
        return FingerprintCompatibility(False, "INCOMPATIBLE", False, "serving generation requires an exact source default-zero projection")
    mapped_schema = SELECTED_COMPARISON_SCHEMA if current else source_schema_revision
    contract = _deployed_fingerprint_compatibility(
        _generation_for_core(source), restored, source_schema_revision=mapped_schema)
    if current or projection is not None:
        return FingerprintCompatibility(contract.compatible,
            f"SERVING|{source_schema_revision or 'none'}|{contract.mode}",
            contract.allow_audit_checkpoint_introduction, contract.reason)
    return contract


def audit_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if not _PROJECT_CREATIVE_CPU.get():
        return _creative_cpu_audit_compatible(source, restored, contract)
    if contract.mode.startswith("BENCHMARK_RUNS_STRICT|"):
        base_mode = contract.mode.removeprefix("BENCHMARK_RUNS_STRICT|")
        verified = fingerprint_compatibility(
            source, restored, source_schema_revision=BENCHMARK_RUN_SCHEMA
        )
        return (
            verified.compatible
            and verified.mode == contract.mode
            and source.get("tables", {}).get("benchmark_runs")
            == restored.get("tables", {}).get("benchmark_runs")
            and audit_fingerprint_differences_are_compatible(
                _without_benchmark_runs_schema(source),
                _without_benchmark_runs_schema(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("BENCHMARK_RUNS_UPGRADE|"):
        _, schema, base_mode = contract.mode.split("|", 2)
        verified = fingerprint_compatibility(source, restored, source_schema_revision=schema)
        source_entry = source.get("tables", {}).get("benchmark_runs")
        projection = (
            restored.get("tables", {})
            .get("benchmark_runs", {})
            .get(BENCHMARK_RUN_SCHEMA_PROJECTION)
        )
        return (
            verified.compatible
            and verified.mode == contract.mode
            and not _benchmark_runs_projection_present(source)
            and _benchmark_runs_legacy_upgrade_is_safe(restored)
            and isinstance(projection, dict)
            and source_entry == projection.get("base")
            and audit_fingerprint_differences_are_compatible(
                source,
                _without_benchmark_runs_schema(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("LAB_EXECUTION_STRICT|"):
        base_mode = contract.mode.removeprefix("LAB_EXECUTION_STRICT|")
        verified = fingerprint_compatibility(
            source, restored, source_schema_revision=LAB_EXECUTION_SCHEMA
        )
        return (
            verified.compatible
            and verified.mode == contract.mode
            and _lab_execution_state_matches(source, restored)
            and audit_fingerprint_differences_are_compatible(
                _without_lab_execution(source),
                _without_lab_execution(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("LAB_EXECUTION_UPGRADE|"):
        _, schema, base_mode = contract.mode.split("|", 2)
        verified = fingerprint_compatibility(
            source, restored, source_schema_revision=schema
        )
        return (
            verified.compatible
            and verified.mode == contract.mode
            and _lab_execution_upgrade_is_empty(restored)
            and not _lab_execution_fingerprint_present(source)
            and audit_fingerprint_differences_are_compatible(
                _without_lab_execution(source),
                _without_lab_execution(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("PORTFOLIO_STRICT|"):
        base_mode = contract.mode.removeprefix("PORTFOLIO_STRICT|")
        return (
            _fingerprint_table_contract(
                source, expected_tables=_pre_lab_execution_tables() - ALERT_NOTIFICATION_TABLES
            )
            and _fingerprint_table_contract(
                restored, expected_tables=_pre_lab_execution_tables() - ALERT_NOTIFICATION_TABLES
            )
            and all(
                source["tables"][name] == restored["tables"][name]
                for name in PORTFOLIO_TABLES
            )
            and audit_fingerprint_differences_are_compatible(
                _without_portfolio(source),
                _without_portfolio(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("PORTFOLIO_UPGRADE|"):
        base_mode = contract.mode.removeprefix("PORTFOLIO_UPGRADE|")
        return (
            _portfolio_is_empty(restored)
            and audit_fingerprint_differences_are_compatible(
                _without_portfolio(source),
                _without_portfolio(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("ALERT_NOTIFICATION_STRICT|"):
        base_mode = contract.mode.removeprefix("ALERT_NOTIFICATION_STRICT|")
        verified = fingerprint_compatibility(
            source, restored, source_schema_revision=ALERT_NOTIFICATION_SCHEMA
        )
        return (
            verified.compatible
            and verified.mode == contract.mode
            and _fingerprint_table_contract(source, expected_tables=_pre_lab_execution_tables())
            and _fingerprint_table_contract(restored, expected_tables=_pre_lab_execution_tables())
            and _alert_notification_recovery_matches(source, restored)
            and audit_fingerprint_differences_are_compatible(
                _without_alert_notifications(source),
                _without_alert_notifications(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("ALERT_NOTIFICATION_UPGRADE|"):
        base_mode = contract.mode.removeprefix("ALERT_NOTIFICATION_UPGRADE|")
        return (
            _alert_notifications_empty(restored)
            and not _alert_notifications_have_rows(source)
            and audit_fingerprint_differences_are_compatible(
                _without_alert_notifications(source),
                _without_alert_notifications(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("MODEL_CHANGE_STRICT|"):
        base_mode = contract.mode.removeprefix("MODEL_CHANGE_STRICT|")
        return (
            _fingerprint_table_contract(
                source,
                expected_tables=_pre_lab_execution_tables() - PORTFOLIO_TABLES - ALERT_NOTIFICATION_TABLES,
            )
            and _fingerprint_table_contract(
                restored,
                expected_tables=_pre_lab_execution_tables() - PORTFOLIO_TABLES - ALERT_NOTIFICATION_TABLES,
            )
            and all(
                source["tables"][name] == restored["tables"][name]
                for name in MODEL_CHANGE_TABLES
            )
            and audit_fingerprint_differences_are_compatible(
                _without_model_changes(source),
                _without_model_changes(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if contract.mode.startswith("MODEL_CHANGE_UPGRADE|"):
        base_mode = contract.mode.removeprefix("MODEL_CHANGE_UPGRADE|")
        return (
            _fingerprint_table_contract(
                restored,
                expected_tables=_pre_lab_execution_tables() - PORTFOLIO_TABLES - ALERT_NOTIFICATION_TABLES,
            )
            and _empty_model_change_upgrade(restored)
            and audit_fingerprint_differences_are_compatible(
                source,
                _without_model_changes(restored),
                FingerprintCompatibility(
                    True,
                    base_mode,
                    contract.allow_audit_checkpoint_introduction,
                    contract.reason,
                ),
            )
        )
    if not contract.mode.startswith("SERVING|"):
        if "serving_generation_projection" in source.get("tables", {}).get("capability_contracts", {}):
            return False
        return _deployed_fingerprint_differences_are_compatible(source, restored, contract)
    _, schema, core_mode = contract.mode.split("|", 2)
    verified = fingerprint_compatibility(source, restored, source_schema_revision=None if schema == "none" else schema)
    return (verified.compatible and verified.mode == contract.mode
        and _deployed_fingerprint_differences_are_compatible(_generation_for_core(source), restored,
            FingerprintCompatibility(True, core_mode, contract.allow_audit_checkpoint_introduction, contract.reason)))


def _deployed_fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    schema = source_schema_revision
    source_names = set(source.get("tables", {}))
    restored_names = set(restored.get("tables", {}))
    if CREATIVE_TABLES & set(restored.get("physical_tables", [])) != CREATIVE_TABLES & restored_names:
        return FingerprintCompatibility(False, "INCOMPATIBLE", False, "creative physical state lacks its exact authoritative table proof")
    if isinstance(schema, str) and schema >= CREATIVE_SCHEMA:
        if schema not in DEPLOYED_SOURCE_SCHEMAS or not _fingerprint_table_contract(source, expected_tables=_deployed_tables(schema)):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "deployed source table contract is incomplete")
        if MODEL_UPDATE_SCHEMA <= schema < SELECTED_COMPARISON_SCHEMA and not _valid_watch_projection(source):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False,
                "legacy watch history requires a freshly qualified hub_controls_projection; opaque old hashes cannot be upgraded")
        if schema == SELECTED_COMPARISON_SCHEMA and "hub_controls_projection" in source.get("tables", {}).get("model_update_watches", {}):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "current watch controls cannot be projected away")
    elif CREATIVE_TABLES & (source_names | set(source.get("physical_tables", []))):
        return FingerprintCompatibility(False, "INCOMPATIBLE", False, "creative tables predate their declared migration")
    if CREATIVE_TABLES & restored_names:
        restored_schema = (SELECTED_COMPARISON_SCHEMA if SELECTED_COMPARISON_TABLES & restored_names
            else CREATIVE_GOVERNANCE_SCHEMA if (CREATIVE_TABLES - {CREATIVE_ALLOCATION_TABLE}) & restored_names
            else MODEL_UPDATE_SCHEMA if MODEL_UPDATE_TABLES & restored_names else CREATIVE_SCHEMA)
        if not _fingerprint_table_contract(restored, expected_tables=_deployed_tables(restored_schema)):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "deployed restore table contract is incomplete")
        if restored_schema == SELECTED_COMPARISON_SCHEMA and "hub_controls_projection" in restored.get("tables", {}).get("model_update_watches", {}):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "current restored watch controls cannot be projected away")
    if any(name not in restored_names for name in CREATIVE_TABLES & source_names):
        return FingerprintCompatibility(False, "INCOMPATIBLE", False, "creative history disappeared")
    introduced = {name: restored["tables"][name] for name in (CREATIVE_TABLES & restored_names) - source_names}
    if not _creative_recovery_matches({"tables": {}}, {"tables": introduced}):
        return FingerprintCompatibility(False, "INCOMPATIBLE", False, "new creative tables must be exactly empty")
    core_schema = (SECRET_SCHEMA if schema == CREATIVE_SCHEMA
        else MODEL_UPDATE_SCHEMA if isinstance(schema, str) and MODEL_UPDATE_SCHEMA <= schema < SELECTED_COMPARISON_SCHEMA else schema)
    core = _core_fingerprint_compatibility(_watch_controls_for_core(_without_creative(source)),
        _watch_controls_for_core(_without_creative(restored)), source_schema_revision=core_schema)
    if not CREATIVE_TABLES & (source_names | restored_names):
        return core
    return FingerprintCompatibility(core.compatible, f"DEPLOYED|{schema or 'none'}|{core.mode}",
                                    core.allow_audit_checkpoint_introduction, core.reason)


def _deployed_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if not contract.mode.startswith("DEPLOYED|"):
        if CREATIVE_TABLES & (set(source.get("tables", {})) | set(restored.get("tables", {}))
                             | set(source.get("physical_tables", [])) | set(restored.get("physical_tables", []))):
            return False
        return _core_fingerprint_differences_are_compatible(source, restored, contract)
    _, schema, core_mode = contract.mode.split("|", 2)
    verified = _deployed_fingerprint_compatibility(source, restored, source_schema_revision=None if schema == "none" else schema)
    return (verified.compatible and verified.mode == contract.mode
            and _creative_recovery_matches(source, restored)
            and _core_fingerprint_differences_are_compatible(
                _watch_controls_for_core(_without_creative(source)), _watch_controls_for_core(_without_creative(restored)),
                FingerprintCompatibility(True, core_mode, contract.allow_audit_checkpoint_introduction, contract.reason)))


def _core_fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if source_schema_revision == SELECTED_COMPARISON_SCHEMA:
        valid = (_fingerprint_table_contract(source, expected_tables=_core_tables())
                 and _fingerprint_table_contract(restored, expected_tables=_core_tables()))
        return FingerprintCompatibility(valid, "SELECTED_COMPARISON_STRICT" if valid else "INCOMPATIBLE",
                                        False, "comparison history requires the exact interrupted restore projection")
    if SELECTED_COMPARISON_TABLES & set(restored.get("tables", {})):
        if (not _fingerprint_table_contract(restored, expected_tables=_core_tables())
                or not _empty_selected_comparison_upgrade(restored)):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False,
                                            "unexpected selected comparison history during upgrade")
        prior = _model_update_fingerprint_compatibility(source, _without_selected_comparisons(restored),
                                                        source_schema_revision=source_schema_revision)
        return FingerprintCompatibility(prior.compatible, "SELECTED_COMPARISON_UPGRADE_" + prior.mode,
                                        prior.allow_audit_checkpoint_introduction, prior.reason)
    return _model_update_fingerprint_compatibility(source, restored, source_schema_revision=source_schema_revision)


def _core_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if contract.mode == "SELECTED_COMPARISON_STRICT":
        return (not contract.allow_audit_checkpoint_introduction
                and _fingerprint_table_contract(source, expected_tables=_core_tables())
                and _fingerprint_table_contract(restored, expected_tables=_core_tables())
                and _selected_comparison_recovery_matches(source, restored)
                and _model_update_fingerprint_differences_are_compatible(
                    _without_selected_comparisons(source), _without_selected_comparisons(restored),
                    FingerprintCompatibility(True, "MODEL_UPDATE_STRICT", False, contract.reason)))
    if contract.mode.startswith("SELECTED_COMPARISON_UPGRADE_"):
        return (_fingerprint_table_contract(restored, expected_tables=_core_tables())
                and _empty_selected_comparison_upgrade(restored)
                and _model_update_fingerprint_differences_are_compatible(
                    source, _without_selected_comparisons(restored),
                    FingerprintCompatibility(True, contract.mode.removeprefix("SELECTED_COMPARISON_UPGRADE_"),
                                             contract.allow_audit_checkpoint_introduction, contract.reason)))
    return _model_update_fingerprint_differences_are_compatible(source, restored, contract)


def _model_update_fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if source_schema_revision == MODEL_UPDATE_SCHEMA:
        valid = (_fingerprint_table_contract(source, expected_tables=_pre_comparison_tables())
                 and _fingerprint_table_contract(restored, expected_tables=_pre_comparison_tables()))
        return FingerprintCompatibility(valid, "MODEL_UPDATE_STRICT" if valid else "INCOMPATIBLE",
                                        False, "selected-model watch and notice history must be retained exactly")
    if MODEL_UPDATE_TABLES & set(restored.get("tables", {})):
        if (not _fingerprint_table_contract(restored, expected_tables=_pre_comparison_tables())
                or not _empty_model_update_upgrade(restored)):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False,
                                            "unexpected model update state during upgrade")
        prior = _secret_fingerprint_compatibility(source, _without_model_updates(restored),
                                                  source_schema_revision=source_schema_revision)
        return FingerprintCompatibility(prior.compatible, "MODEL_UPDATE_UPGRADE_" + prior.mode,
                                        prior.allow_audit_checkpoint_introduction, prior.reason)
    return _secret_fingerprint_compatibility(source, restored, source_schema_revision=source_schema_revision)


def _model_update_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if contract.mode == "MODEL_UPDATE_STRICT":
        return (not contract.allow_audit_checkpoint_introduction
                and _fingerprint_table_contract(source, expected_tables=_pre_comparison_tables())
                and _fingerprint_table_contract(restored, expected_tables=_pre_comparison_tables())
                and all(source["tables"][name] == restored["tables"][name] for name in MODEL_UPDATE_TABLES)
                and _secret_fingerprint_differences_are_compatible(
                    _without_model_updates(source), _without_model_updates(restored),
                    FingerprintCompatibility(True, "SECRET_STRICT", False, contract.reason)))
    if contract.mode.startswith("MODEL_UPDATE_UPGRADE_"):
        return (_fingerprint_table_contract(restored, expected_tables=_pre_comparison_tables())
                and _empty_model_update_upgrade(restored)
                and _secret_fingerprint_differences_are_compatible(
                    source, _without_model_updates(restored),
                    FingerprintCompatibility(True, contract.mode.removeprefix("MODEL_UPDATE_UPGRADE_"),
                                             contract.allow_audit_checkpoint_introduction, contract.reason)))
    return _secret_fingerprint_differences_are_compatible(source, restored, contract)


def _secret_fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if source_schema_revision == SECRET_SCHEMA:
        valid = (_fingerprint_table_contract(source, expected_tables=_pre_updates_tables())
                 and _fingerprint_table_contract(restored, expected_tables=_pre_updates_tables()))
        return FingerprintCompatibility(valid, "SECRET_STRICT" if valid else "INCOMPATIBLE", False,
                                        "secret version metadata must be retained exactly")
    if SECRET_TABLES & set(restored.get("tables", {})):
        if (not _fingerprint_table_contract(restored, expected_tables=_pre_updates_tables())
                or not _empty_secret_upgrade(restored)):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "unexpected secret state during upgrade")
        old = _managed_fingerprint_compatibility(source, _without_secrets(restored),
                                                 source_schema_revision=source_schema_revision)
        return FingerprintCompatibility(old.compatible, "SECRET_UPGRADE_" + old.mode,
                                        old.allow_audit_checkpoint_introduction, old.reason)
    return _managed_fingerprint_compatibility(source, restored, source_schema_revision=source_schema_revision)


def _secret_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if contract.mode == "SECRET_STRICT":
        return (not contract.allow_audit_checkpoint_introduction
                and _fingerprint_table_contract(source, expected_tables=_pre_updates_tables())
                and _fingerprint_table_contract(restored, expected_tables=_pre_updates_tables())
                and all(source["tables"][name] == restored["tables"][name] for name in SECRET_TABLES)
                and _managed_fingerprint_differences_are_compatible(
                    _without_secrets(source), _without_secrets(restored),
                    FingerprintCompatibility(True, "MANAGED_STRICT", False, contract.reason)))
    if contract.mode.startswith("SECRET_UPGRADE_"):
        return (_fingerprint_table_contract(restored, expected_tables=_pre_updates_tables())
                and _empty_secret_upgrade(restored)
                and _managed_fingerprint_differences_are_compatible(
                    source, _without_secrets(restored),
                    FingerprintCompatibility(True, contract.mode.removeprefix("SECRET_UPGRADE_"),
                                             contract.allow_audit_checkpoint_introduction, contract.reason)))
    return _managed_fingerprint_differences_are_compatible(source, restored, contract)


def _managed_fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if source_schema_revision == MANAGED_IDENTITY_SCHEMA:
        valid = (_fingerprint_table_contract(source, expected_tables=(_pre_updates_tables() - SECRET_TABLES))
                 and _fingerprint_table_contract(restored, expected_tables=(_pre_updates_tables() - SECRET_TABLES)))
        return FingerprintCompatibility(valid, "MANAGED_STRICT" if valid else "INCOMPATIBLE", False,
                                        "managed identity history must be retained exactly")
    if MANAGED_IDENTITY_TABLES & set(restored.get("tables", {})):
        if (not _fingerprint_table_contract(restored, expected_tables=(_pre_updates_tables() - SECRET_TABLES))
            or not _empty_managed_identity_upgrade(restored)):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "unexpected managed identity state during upgrade")
        old = _project_fingerprint_compatibility(source, _without_managed_identities(restored),
                                               source_schema_revision=source_schema_revision)
        return FingerprintCompatibility(old.compatible, "MANAGED_UPGRADE_" + old.mode,
                                        old.allow_audit_checkpoint_introduction, old.reason)
    return _project_fingerprint_compatibility(source, restored, source_schema_revision=source_schema_revision)


def _managed_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if contract.mode == "MANAGED_STRICT":
        return (not contract.allow_audit_checkpoint_introduction
                and _fingerprint_table_contract(source, expected_tables=(_pre_updates_tables() - SECRET_TABLES))
                and _fingerprint_table_contract(restored, expected_tables=(_pre_updates_tables() - SECRET_TABLES))
                and all(source["tables"][name] == restored["tables"][name]
                        for name in MANAGED_IDENTITY_TABLES)
                and _project_fingerprint_differences_are_compatible(
                    _without_managed_identities(source), _without_managed_identities(restored),
                    FingerprintCompatibility(True, "PROJECT_STRICT", False, contract.reason)))
    if contract.mode.startswith("MANAGED_UPGRADE_"):
        return (_fingerprint_table_contract(restored, expected_tables=(_pre_updates_tables() - SECRET_TABLES))
                and _empty_managed_identity_upgrade(restored)
                and _project_fingerprint_differences_are_compatible(
                    source, _without_managed_identities(restored),
                    FingerprintCompatibility(True, contract.mode.removeprefix("MANAGED_UPGRADE_"),
                                             contract.allow_audit_checkpoint_introduction, contract.reason)))
    return _project_fingerprint_differences_are_compatible(source, restored, contract)


def _project_fingerprint_compatibility(
    source: dict[str, Any], restored: dict[str, Any], *, source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if source_schema_revision == PROJECT_SCHEMA:
        valid = _fingerprint_table_contract(source, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES)) and _fingerprint_table_contract(restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES))
        return FingerprintCompatibility(valid, "PROJECT_STRICT" if valid else "INCOMPATIBLE", False, "schema 0026 retains onboarding and credential history exactly")
    if PROJECT_TABLES & set(restored.get("tables", {})):
        if not _fingerprint_table_contract(restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES)) or not _empty_project_upgrade(restored):
            return FingerprintCompatibility(False, "INCOMPATIBLE", False, "unexpected project or credential state during upgrade")
        old = _configuration_fingerprint_compatibility(source, _without_projects(restored, legacy=True), source_schema_revision=source_schema_revision)
        return FingerprintCompatibility(old.compatible, "PROJECT_UPGRADE_" + old.mode, old.allow_audit_checkpoint_introduction, old.reason)
    return _configuration_fingerprint_compatibility(source, restored, source_schema_revision=source_schema_revision)


def _project_fingerprint_differences_are_compatible(
    source: dict[str, Any], restored: dict[str, Any], contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if contract.mode == "PROJECT_STRICT":
        return (not contract.allow_audit_checkpoint_introduction
                and _fingerprint_table_contract(source, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES))
                and _fingerprint_table_contract(restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES))
                and all(source["tables"][name] == restored["tables"][name]
                        for name in PROJECT_TABLES | {"service_credentials"})
                and _configuration_fingerprint_differences_are_compatible(
                    _without_projects(source, legacy=False), _without_projects(restored, legacy=False),
                    FingerprintCompatibility(True, "CONFIGURATION_STRICT", False, contract.reason)))
    if contract.mode.startswith("PROJECT_UPGRADE_"):
        return (_fingerprint_table_contract(restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES))
                and _empty_project_upgrade(restored)
                and _configuration_fingerprint_differences_are_compatible(
                    source, _without_projects(restored, legacy=True),
                    FingerprintCompatibility(True, contract.mode.removeprefix("PROJECT_UPGRADE_"), contract.allow_audit_checkpoint_introduction, contract.reason)))
    return _configuration_fingerprint_differences_are_compatible(source, restored, contract)


def _configuration_fingerprint_compatibility(
    source: dict[str, Any],
    restored: dict[str, Any],
    *,
    source_schema_revision: str | None,
) -> FingerprintCompatibility:
    if source_schema_revision == CONFIGURATION_SCHEMA:
        if _fingerprint_table_contract(
            source, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - PROJECT_TABLES
        ) and _fingerprint_table_contract(restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - PROJECT_TABLES):
            old = _audit_fingerprint_compatibility(
                _without_configuration(source),
                _without_configuration(restored),
                source_schema_revision=AUDIT_CHECKPOINT_CURRENT_SCHEMA,
            )
            if old.compatible:
                return FingerprintCompatibility(
                    True,
                    "CONFIGURATION_STRICT",
                    False,
                    "schema 0025 retains configuration history exactly",
                )
        return FingerprintCompatibility(
            False, "INCOMPATIBLE", False, "schema 0025 requires complete configuration tables"
        )
    if CONFIGURATION_TABLES & set(restored.get("tables", {})):
        if _fingerprint_table_contract(
            restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - PROJECT_TABLES
        ) and _configuration_is_empty(restored):
            old = _audit_fingerprint_compatibility(
                source,
                _without_configuration(restored),
                source_schema_revision=source_schema_revision,
            )
            if old.compatible:
                return FingerprintCompatibility(
                    True,
                    "CONFIGURATION_UPGRADE_" + old.mode,
                    old.allow_audit_checkpoint_introduction,
                    "migration introduces exactly two empty configuration tables",
                )
        return FingerprintCompatibility(
            False, "INCOMPATIBLE", False, "unexpected configuration state during upgrade"
        )
    return _audit_fingerprint_compatibility(
        source, restored, source_schema_revision=source_schema_revision
    )


def _configuration_fingerprint_differences_are_compatible(
    source: dict[str, Any],
    restored: dict[str, Any],
    contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    if contract.mode == "CONFIGURATION_STRICT":
        if (
            contract.allow_audit_checkpoint_introduction
            or not _fingerprint_table_contract(source, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - PROJECT_TABLES)
            or not _fingerprint_table_contract(restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - PROJECT_TABLES)
            or any(
                source["tables"][name] != restored["tables"][name] for name in CONFIGURATION_TABLES
            )
        ):
            return False
        return _audit_fingerprint_differences_are_compatible(
            _without_configuration(source),
            _without_configuration(restored),
            FingerprintCompatibility(True, "CURRENT_STRICT", False, contract.reason),
        )
    if contract.mode.startswith("CONFIGURATION_UPGRADE_"):
        if not _fingerprint_table_contract(
            restored, expected_tables=((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - PROJECT_TABLES
        ) or not _configuration_is_empty(restored):
            return False
        return _audit_fingerprint_differences_are_compatible(
            source,
            _without_configuration(restored),
            FingerprintCompatibility(
                True,
                contract.mode.removeprefix("CONFIGURATION_UPGRADE_"),
                contract.allow_audit_checkpoint_introduction,
                contract.reason,
            ),
        )
    return _audit_fingerprint_differences_are_compatible(source, restored, contract)


def _audit_fingerprint_compatibility(
    source: dict[str, Any],
    restored: dict[str, Any],
    *,
    source_schema_revision: str | None,
) -> FingerprintCompatibility:
    source_version = source.get("version")
    restored_version = restored.get("version")
    current_tables = ((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - CONFIGURATION_TABLES - PROJECT_TABLES
    legacy_tables = current_tables - {"audit_chain_heads"}
    if (
        source_schema_revision == AUDIT_CHECKPOINT_CURRENT_SCHEMA
        and source_version == FINGERPRINT_VERSION
        and restored_version == FINGERPRINT_VERSION
        and _fingerprint_table_contract(source, expected_tables=current_tables)
        and _fingerprint_table_contract(restored, expected_tables=current_tables)
        and _has_single_complete_checkpoint(source)
        and _has_single_complete_checkpoint(restored)
        and _physical_table_transition_is_exact(source, restored, introduce_checkpoint=False)
    ):
        return FingerprintCompatibility(
            compatible=True,
            mode="CURRENT_STRICT",
            allow_audit_checkpoint_introduction=False,
            reason="both schema-0024 fingerprints use m15.2 and include one checkpoint",
        )
    if (
        source_schema_revision == AUDIT_CHECKPOINT_SOURCE_SCHEMA
        and source_version == LEGACY_FINGERPRINT_VERSION
        and restored_version == FINGERPRINT_VERSION
        and _fingerprint_table_contract(
            source,
            expected_tables=legacy_tables,
            allow_legacy_unexpected_field_absent=True,
        )
        and _fingerprint_table_contract(restored, expected_tables=current_tables)
        and _has_single_complete_checkpoint(restored)
        and _physical_table_transition_is_exact(source, restored, introduce_checkpoint=True)
    ):
        return FingerprintCompatibility(
            compatible=True,
            mode="SCHEMA_0022_TO_0024",
            allow_audit_checkpoint_introduction=True,
            reason="schema 0022 m15.1 legitimately gains one audit checkpoint at migration",
        )
    return FingerprintCompatibility(
        compatible=False,
        mode="INCOMPATIBLE",
        allow_audit_checkpoint_introduction=False,
        reason=(
            "unsupported fingerprint/schema pairing: "
            f"source_schema={source_schema_revision!r}, source_version={source_version!r}, "
            f"restored_version={restored_version!r}"
        ),
    )


def _audit_fingerprint_differences_are_compatible(
    source: dict[str, Any],
    restored: dict[str, Any],
    contract: FingerprintCompatibility,
) -> bool:
    if not contract.compatible:
        return False
    current_tables = ((_pre_updates_tables() - SECRET_TABLES) - MANAGED_IDENTITY_TABLES) - CONFIGURATION_TABLES - PROJECT_TABLES
    if contract.mode == "CURRENT_STRICT":
        if (
            contract.allow_audit_checkpoint_introduction
            or source.get("version") != FINGERPRINT_VERSION
            or restored.get("version") != FINGERPRINT_VERSION
            or not _fingerprint_table_contract(source, expected_tables=current_tables)
            or not _fingerprint_table_contract(restored, expected_tables=current_tables)
            or not _has_single_complete_checkpoint(source)
            or not _has_single_complete_checkpoint(restored)
            or not _physical_table_transition_is_exact(source, restored, introduce_checkpoint=False)
        ):
            return False
    elif contract.mode == "SCHEMA_0022_TO_0024":
        if (
            not contract.allow_audit_checkpoint_introduction
            or source.get("version") != LEGACY_FINGERPRINT_VERSION
            or restored.get("version") != FINGERPRINT_VERSION
            or not _fingerprint_table_contract(
                source,
                expected_tables=current_tables - {"audit_chain_heads"},
                allow_legacy_unexpected_field_absent=True,
            )
            or not _fingerprint_table_contract(restored, expected_tables=current_tables)
            or not _has_single_complete_checkpoint(restored)
            or not _physical_table_transition_is_exact(source, restored, introduce_checkpoint=True)
        ):
            return False
    else:
        return False
    source_tables: dict[str, Any] = source["tables"]
    restored_tables: dict[str, Any] = restored["tables"]
    if source_tables == restored_tables:
        return not contract.allow_audit_checkpoint_introduction

    def same_static_fields(left: dict[str, Any], right: dict[str, Any]) -> bool:
        return {
            key: value for key, value in left.items() if key not in {"row_count", "digest"}
        } == {key: value for key, value in right.items() if key not in {"row_count", "digest"}}

    changed: set[str] = set()
    for table in sorted(set(source_tables) | set(restored_tables)):
        left = source_tables.get(table)
        right = restored_tables.get(table)
        if left == right:
            continue
        changed.add(table)
        if table == "audit_events":
            if (
                not isinstance(left, dict)
                or not isinstance(right, dict)
                or not isinstance(left.get("row_count"), int)
                or right.get("row_count") != left["row_count"] + 1
                or right.get("digest") == left.get("digest")
                or not same_static_fields(left, right)
            ):
                return False
            continue
        if table == "audit_chain_heads":
            if contract.allow_audit_checkpoint_introduction:
                if left is not None or not isinstance(right, dict) or right.get("row_count") != 1:
                    return False
            elif (
                not isinstance(left, dict)
                or not isinstance(right, dict)
                or left.get("row_count") != 1
                or right.get("row_count") != 1
                or right.get("digest") == left.get("digest")
                or not same_static_fields(left, right)
            ):
                return False
            continue
        if table == "operational_alerts":
            if (
                not isinstance(left, dict)
                or not isinstance(right, dict)
                or left.get("row_count") != right.get("row_count")
                or left.get("digest") == right.get("digest")
                or not same_static_fields(left, right)
            ):
                return False
            continue
        return False
    return {"audit_events", "audit_chain_heads"} <= changed


def classified_tables() -> frozenset[str]:
    tables = frozenset(name for names in FINGERPRINT_GROUPS.values() for name in names)
    # Inner (pre-0032a) compatibility layers compare fingerprints with the CPU tables removed.
    return tables - CREATIVE_CPU_TABLES if _PROJECT_CREATIVE_CPU.get() else tables


def _pre_lab_execution_tables() -> frozenset[str]:
    return classified_tables() - LAB_EXECUTION_TABLES


def unclassified_tables() -> frozenset[str]:
    return frozenset(Base.metadata.tables) - classified_tables() - CURRENT_TRUTH_TABLES


def _sensitive(column_name: str) -> bool:
    lowered = column_name.lower()
    return any(marker in lowered for marker in SENSITIVE_COLUMN_TOKENS)


def _canonical_cell_payload(value: Any) -> tuple[bytes, bytes]:
    if value is None:
        return b"n", b""
    if isinstance(value, bool):
        return b"b", b"1" if value else b"0"
    if isinstance(value, datetime):
        moment = value if value.tzinfo else value.replace(tzinfo=UTC)
        payload = moment.astimezone(UTC).isoformat(timespec="microseconds").encode()
        return b"t", payload
    if isinstance(value, date):
        return b"d", value.isoformat().encode()
    if isinstance(value, uuid.UUID):
        return b"u", str(value).encode("ascii")
    if isinstance(value, Decimal):
        return b"m", format(value.normalize(), "f").encode("ascii")
    if isinstance(value, float):
        return b"f", repr(round(value, 9)).encode("ascii")
    if isinstance(value, int):
        return b"i", str(value).encode("ascii")
    if isinstance(value, bytes | bytearray | memoryview):
        return b"y", bytes(value)
    if isinstance(value, dict | list | tuple):
        payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
        return b"j", payload
    if isinstance(value, str):
        return b"s", value.encode("utf-8")
    return b"x", str(value).encode("utf-8")


def _canonical_cell(value: Any) -> bytes:
    tag, payload = _canonical_cell_payload(value)
    return tag + len(payload).to_bytes(8, byteorder="big") + payload


def _canonical_row(values: Any) -> bytes:
    cells = b"".join(_canonical_cell(value) for value in values)
    payload = len(values).to_bytes(4, byteorder="big") + cells
    return b"r" + len(payload).to_bytes(8, byteorder="big") + payload


def _creative_cpu_restore_row(names: list[str], values: list[Any]) -> list[Any]:
    """Mirror ``RecoveryService._reconcile_creative_cpu_allocations`` for one row exactly."""

    if values[names.index("state")] not in {"queued", "granted"}:
        return values
    projected = list(values)
    projected[names.index("state")] = "uncertain"
    projected[names.index("decision_code")] = CREATIVE_CPU_RESTORE_ERROR
    uncertain_index = names.index("uncertain_at")
    projected[uncertain_index] = (
        projected[uncertain_index]
        or projected[names.index("acquired_at")]
        or projected[names.index("created_at")]
    )
    projected[names.index("expires_at")] = None
    return projected


class _SortedRowHashes:
    """Preserve the canonical byte ordering without retaining a table in RAM."""

    def __init__(self, resources: ExitStack) -> None:
        self.resources = resources
        self.pending: list[bytes] = []
        self.storage: sqlite3.Connection | None = None
        self.count = 0

    def append(self, digest: bytes) -> None:
        self.pending.append(digest)
        self.count += 1
        if len(self.pending) == _ROW_HASH_BATCH_SIZE:
            if self.storage is None:
                # The empty filename creates a private, auto-deleted temporary database.
                # Only fixed-size row hashes enter it, including duplicate row hashes.
                self.storage = sqlite3.connect("")
                self.resources.callback(self.storage.close)
                self.storage.execute("PRAGMA temp_store = FILE")
                self.storage.execute("CREATE TABLE hashes (digest BLOB NOT NULL)")
            self._flush(self.storage)

    def _flush(self, storage: sqlite3.Connection) -> None:
        storage.executemany("INSERT INTO hashes VALUES (?)", ((item,) for item in self.pending))
        self.pending.clear()

    def hexdigest(self) -> str:
        ordered: Iterable[bytes]
        if self.storage is None:
            ordered = sorted(self.pending)
        else:
            self._flush(self.storage)
            ordered = (row[0] for row in self.storage.execute("SELECT digest FROM hashes ORDER BY digest"))
        aggregate = hashlib.sha256()
        for item in ordered:
            aggregate.update(len(item).to_bytes(4, byteorder="big"))
            aggregate.update(item)
        return aggregate.hexdigest()


def _table_digest(connection: Connection, table: Table, *, exclude: frozenset[str] = frozenset(),
                  include_comparison_projection: bool = False, include_creative_projection: bool = False,
                  include_watch_controls: bool = False, include_serving_generation: bool = False,
                  include_alert_notification_projection: bool = False,
                  transform: Callable[[list[str], list[Any]], list[Any]] | None = None) -> dict[str, Any]:
    columns = [
        column
        for column in sorted(table.columns, key=lambda item: item.name)
        if not _sensitive(column.name) and column.name not in exclude
    ]
    redacted = sorted(column.name for column in table.columns if _sensitive(column.name))
    if not columns:
        row_count = int(connection.scalar(select(func.count()).select_from(table)) or 0)
        return {
            "row_count": row_count,
            "digest": hashlib.sha256(_canonical_row((row_count,))).hexdigest(),
            "status": "FULLY_REDACTED",
            "redacted_columns": redacted,
        }
    statement = select(*columns).select_from(table).execution_options(yield_per=2_000)
    names = [column.name for column in columns]
    with ExitStack() as resources:
        hashes = _SortedRowHashes(resources)
        projected_hashes = _SortedRowHashes(resources)
        for row in connection.execute(statement).yield_per(2_000):
            values = list(row) if transform is None else transform(names, list(row))
            hashes.append(hashlib.sha256(_canonical_row(values)).digest())
            if include_comparison_projection:
                status_index = names.index("status")
                if values[status_index] in SELECTED_COMPARISON_ACTIVE_STATUSES:
                    values[status_index] = "interrupted"
                    values[names.index("version")] += 1
                    values[names.index("error_code")] = SELECTED_COMPARISON_RESTORE_ERROR
                projected_hashes.append(hashlib.sha256(_canonical_row(values)).digest())
            elif include_creative_projection:
                if values[names.index("state")] in {"queued", "granted"}:
                    values[names.index("state")] = "uncertain"
                    values[names.index("decision_code")] = CREATIVE_RESTORE_ERROR
                projected_hashes.append(hashlib.sha256(_canonical_row(values)).digest())
            elif include_serving_generation:
                projected_values = dict(zip(names, values, strict=True))
                projected_values["serving_generation"] = 0
                projected_hashes.append(hashlib.sha256(_canonical_row(
                    [projected_values[name] for name in sorted(projected_values)])).digest())
            elif include_alert_notification_projection:
                projected_values = dict(zip(names, values, strict=True))
                if projected_values.get("status") in ALERT_NOTIFICATION_RESTORABLE_STATES:
                    projected_values["status"] = "HELD_FOR_REVIEW"
                    projected_values["next_attempt_at"] = None
                    projected_values["lease_expires_at"] = None
                projected_hashes.append(hashlib.sha256(_canonical_row(
                    [projected_values[name] for name in names])).digest())
            elif include_watch_controls:
                projected_values = {name: value for name, value in zip(names, values, strict=True)
                                    if name not in MODEL_UPDATE_TRANSIENT_COLUMNS}
                projected_values.update(enabled=True, version=1)
                projected_hashes.append(hashlib.sha256(_canonical_row(
                    [projected_values[name] for name in sorted(projected_values)])).digest())
        entry = {
            "row_count": hashes.count,
            "digest": hashes.hexdigest(),
            "status": "COMPLETE",
            "redacted_columns": redacted,
        }
        if (include_comparison_projection or include_creative_projection or include_watch_controls
                or include_serving_generation or include_alert_notification_projection):
            projection_key = ("restore_projection" if include_alert_notification_projection else
                              "serving_generation_projection" if include_serving_generation else
                              "hub_controls_projection" if include_watch_controls else "restore_projection")
            entry[projection_key] = {**entry, "digest": projected_hashes.hexdigest()}
        return entry


def _actual_table(connection: Connection, name: str) -> Table:
    declared = Base.metadata.tables[name]
    return Table(name, MetaData(), *(Column(column["name"],
        declared.columns[column["name"]].type if column["name"] in declared.columns else column["type"])
        for column in inspect(connection).get_columns(name)))


def semantic_fingerprint(connection: Connection) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    groups: dict[str, Any] = {}
    inspector_tables = set(connection.dialect.get_table_names(connection))
    benchmark_run_columns = (
        {column["name"] for column in inspect(connection).get_columns("benchmark_runs")}
        if "benchmark_runs" in inspector_tables
        else set()
    )
    applied_versions: list[str] = []
    if "alembic_version" in inspector_tables:
        # Between 0032a and the 0040 merge a database records two heads; the RC one orders gates.
        applied_versions = [
            str(value) for value in connection.scalars(text("SELECT version_num FROM alembic_version"))
        ]
        schema = max(applied_versions) if applied_versions else None
    else:
        # Metadata-created databases can already carry the current benchmark shape without an
        # Alembic marker. Infer that shape from physical columns so operator state cannot be
        # silently treated as a legacy 0038 row. Partial additions are marked below and reject
        # compatibility rather than being projected.
        benchmark_columns_present = benchmark_run_columns & BENCHMARK_RUN_MIGRATION_COLUMNS
        schema = (
            BENCHMARK_RUN_SCHEMA
            if benchmark_columns_present
            else LAB_EXECUTION_SCHEMA
        )
    legacy_projects = isinstance(schema, str) and schema < PROJECT_SCHEMA
    unexpected_tables = sorted(
        inspector_tables
        - classified_tables()
        - CURRENT_TRUTH_TABLES
        - NON_FINGERPRINT_INFRASTRUCTURE_TABLES
    )
    for group, names in FINGERPRINT_GROUPS.items():
        if isinstance(schema, str) and schema < LAB_EXECUTION_SCHEMA:
            names = tuple(name for name in names if name not in LAB_EXECUTION_TABLES)
        if isinstance(schema, str) and schema < ALERT_NOTIFICATION_SCHEMA:
            names = tuple(name for name in names if name not in ALERT_NOTIFICATION_TABLES)
        if isinstance(schema, str) and schema < PORTFOLIO_SCHEMA:
            names = tuple(name for name in names if name not in PORTFOLIO_TABLES)
        if isinstance(schema, str) and schema < MODEL_CHANGE_SCHEMA:
            names = tuple(name for name in names if name not in MODEL_CHANGE_TABLES)
        if isinstance(schema, str) and schema < CREATIVE_SCHEMA:
            names = tuple(name for name in names if name not in CREATIVE_TABLES)
        elif isinstance(schema, str) and schema < CREATIVE_GOVERNANCE_SCHEMA:
            names = tuple(name for name in names if name not in CREATIVE_TABLES - {CREATIVE_ALLOCATION_TABLE})
        if isinstance(schema, str) and schema < SELECTED_COMPARISON_SCHEMA:
            names = tuple(name for name in names if name not in SELECTED_COMPARISON_TABLES)
        if isinstance(schema, str) and not (
            CREATIVE_CPU_SCHEMA in applied_versions or _cpu_branch_applied(schema)
        ):
            names = tuple(name for name in names if name not in CREATIVE_CPU_TABLES)
        if isinstance(schema, str) and schema < MODEL_UPDATE_SCHEMA:
            names = tuple(name for name in names if name not in MODEL_UPDATE_TABLES)
        if isinstance(schema, str) and schema < SECRET_SCHEMA:
            names = tuple(name for name in names if name not in SECRET_TABLES)
        if isinstance(schema, str) and schema < MANAGED_IDENTITY_SCHEMA:
            names = tuple(name for name in names if name not in MANAGED_IDENTITY_TABLES)
        if legacy_projects:
            names = tuple(name for name in names if name not in PROJECT_TABLES)
        if not names:
            continue
        group_hash = hashlib.sha256()
        group_rows = 0
        for name in sorted(names):
            table = Base.metadata.tables.get(name)
            if table is None or name not in inspector_tables:
                tables[name] = {"row_count": None, "digest": None, "status": "ABSENT"}
                group_hash.update(_canonical_row(("table", name, "ABSENT", None, None)))
                continue
            old_watch = name == "model_update_watches" and isinstance(schema, str) and schema < SELECTED_COMPARISON_SCHEMA
            old_lab = name == "serving_jobs" and isinstance(schema, str) and schema < LAB_EXECUTION_SCHEMA
            old_benchmark_runs = (
                name == "benchmark_runs"
                and isinstance(schema, str)
                and schema < BENCHMARK_RUN_SCHEMA
            )
            stale_benchmark_runs_schema = (
                old_benchmark_runs
                and bool(benchmark_run_columns & BENCHMARK_RUN_MIGRATION_COLUMNS)
            )
            incomplete_benchmark_runs = (
                name == "benchmark_runs"
                and isinstance(schema, str)
                and schema >= BENCHMARK_RUN_SCHEMA
                and not benchmark_run_columns >= BENCHMARK_RUN_MIGRATION_COLUMNS
            )
            if (
                old_watch
                or old_lab
                or old_benchmark_runs
                or incomplete_benchmark_runs
                or name == "capability_contracts"
            ):
                table = _actual_table(connection, name)
            old_generation = name == "capability_contracts" and "serving_generation" not in table.c
            exclude = (frozenset({"superseded_at"}) if legacy_projects and name == "service_credentials"
                       else MODEL_UPDATE_TRANSIENT_COLUMNS if name == "model_update_watches" and not old_watch
                       else SELECTED_COMPARISON_TRANSIENT_COLUMNS if name in SELECTED_COMPARISON_TABLES
                       else BENCHMARK_RUN_MIGRATION_COLUMNS
                       if old_benchmark_runs and not stale_benchmark_runs_schema
                       else frozenset())
            entry = _table_digest(connection, table, exclude=exclude,
                                  include_comparison_projection=name in SELECTED_COMPARISON_TABLES,
                                  include_creative_projection=name == CREATIVE_ALLOCATION_TABLE,
                                  include_watch_controls=old_watch,
                                  include_serving_generation=old_generation,
                                  include_alert_notification_projection=name in ALERT_NOTIFICATION_TABLES)
            if (
                name == "benchmark_runs"
                and isinstance(schema, str)
                and schema >= BENCHMARK_RUN_SCHEMA
                and not incomplete_benchmark_runs
            ):
                non_legacy_columns = (
                    table.c[column_name].is_not(None)
                    for column_name in (
                        "capability_deployment_id",
                        "target_snapshot",
                        "actor_subject",
                        "idempotency_key",
                        "request_fingerprint",
                        "failure_code",
                        "cancellation_requested_at",
                    )
                )
                non_legacy_predicate = or_(
                    *non_legacy_columns,
                    table.c.created_at.is_(None),
                    table.c.generation.is_(None),
                    table.c.generation != 1,
                )
                entry[BENCHMARK_RUN_SCHEMA_PROJECTION] = {
                    "base": _table_digest(
                        connection,
                        table,
                        exclude=BENCHMARK_RUN_MIGRATION_COLUMNS,
                    ),
                    "non_legacy_row_count": int(
                        connection.scalar(
                            select(func.count()).select_from(table).where(non_legacy_predicate)
                        )
                        or 0
                    ),
                }
            elif incomplete_benchmark_runs or stale_benchmark_runs_schema:
                entry[BENCHMARK_RUN_SCHEMA_OBSERVED] = True
            if name == "service_credentials" and not legacy_projects:
                entry["pre_onboarding"] = _table_digest(connection, table, exclude=frozenset({"superseded_at"}))
                entry["superseded_count"] = int(connection.scalar(select(func.count()).select_from(table).where(table.c.superseded_at.is_not(None))) or 0)
            if (
                name == "serving_jobs"
                and isinstance(schema, str)
                and schema >= LAB_EXECUTION_SCHEMA
                and "lab_execution_run_id" in table.c
            ):
                linked_jobs = list(
                    connection.execute(
                        select(table.c.id, table.c.lab_execution_run_id)
                        .where(table.c.lab_execution_run_id.is_not(None))
                        .order_by(table.c.id)
                    )
                )
                links = hashlib.sha256()
                for job_id, run_id in linked_jobs:
                    links.update(_canonical_row((job_id, run_id)))
                entry["lab_execution_projection"] = {
                    "base": _table_digest(
                        connection,
                        table,
                        exclude=frozenset({"lab_execution_run_id"}),
                    ),
                    "run_link_count": len(linked_jobs),
                    "run_link_digest": links.hexdigest(),
                }
            elif (
                name == "serving_jobs"
                and isinstance(schema, str)
                and schema < LAB_EXECUTION_SCHEMA
                and "lab_execution_run_id" in table.c
            ):
                entry["lab_execution_schema_observed"] = True
            if name == CREATIVE_CPU_ALLOCATION_TABLE:
                entry["restore_projection"] = _table_digest(
                    connection, table, transform=_creative_cpu_restore_row
                )
            tables[name] = entry
            group_rows += int(entry["row_count"] or 0)
            group_hash.update(
                _canonical_row(
                    (
                        "table",
                        name,
                        entry["status"],
                        entry["row_count"],
                        entry["digest"],
                        entry["redacted_columns"],
                    )
                )
            )
            for projection_key in (
                "restore_projection",
                "hub_controls_projection",
                "serving_generation_projection",
                "lab_execution_projection",
                "lab_execution_schema_observed",
                BENCHMARK_RUN_SCHEMA_PROJECTION,
                BENCHMARK_RUN_SCHEMA_OBSERVED,
            ):
                if projection_key in entry:
                    group_hash.update(_canonical_row((projection_key, entry[projection_key])))
        groups[group] = {
            "digest": group_hash.hexdigest(),
            "row_count": group_rows,
            "table_count": len(names),
        }
    overall = hashlib.sha256()
    for group in sorted(groups):
        overall.update(
            _canonical_row(
                (
                    "group",
                    group,
                    groups[group]["digest"],
                    groups[group]["row_count"],
                    groups[group]["table_count"],
                )
            )
        )
    for name in sorted(inspector_tables):
        overall.update(_canonical_row(("physical_table", name)))
    for name in unexpected_tables:
        overall.update(_canonical_row(("unexpected_table", name)))
    return {
        "version": FINGERPRINT_VERSION,
        "digest": overall.hexdigest(),
        "groups": groups,
        "tables": tables,
        "physical_tables": sorted(inspector_tables),
        "unexpected_tables": unexpected_tables,
        "excluded_current_truth_tables": sorted(CURRENT_TRUTH_TABLES),
        "row_total": sum(int(item["row_count"] or 0) for item in tables.values()),
    }


def fingerprint_session(session: Session) -> dict[str, Any]:
    return semantic_fingerprint(session.connection())


def diff_fingerprints(source: dict[str, Any], restored: dict[str, Any]) -> dict[str, Any]:
    source_tables: dict[str, Any] = source.get("tables", {})
    restored_tables: dict[str, Any] = restored.get("tables", {})
    identical: list[str] = []
    differences: list[dict[str, Any]] = []
    for name in sorted(set(source_tables) | set(restored_tables)):
        left = source_tables.get(name, {"digest": None, "row_count": None, "status": "ABSENT"})
        right = restored_tables.get(name, {"digest": None, "row_count": None, "status": "ABSENT"})
        if left.get("digest") == right.get("digest"):
            identical.append(name)
            continue
        differences.append(
            {
                "table": name,
                "source_rows": left.get("row_count"),
                "restored_rows": right.get("row_count"),
                "row_delta": _delta(left.get("row_count"), right.get("row_count")),
                "source_digest": left.get("digest"),
                "restored_digest": right.get("digest"),
            }
        )
    group_differences = sorted(
        group
        for group in set(source.get("groups", {})) | set(restored.get("groups", {}))
        if source.get("groups", {}).get(group, {}).get("digest")
        != restored.get("groups", {}).get(group, {}).get("digest")
    )
    return {
        "identical": source.get("digest") == restored.get("digest"),
        "source_version": source.get("version"),
        "restored_version": restored.get("version"),
        "version_match": source.get("version") == restored.get("version"),
        "source_digest": source.get("digest"),
        "restored_digest": restored.get("digest"),
        "source_physical_tables": source.get("physical_tables"),
        "restored_physical_tables": restored.get("physical_tables"),
        "physical_tables_match": source.get("physical_tables") == restored.get("physical_tables"),
        "identical_table_count": len(identical),
        "differing_groups": group_differences,
        "differences": differences,
    }


def _delta(left: Any, right: Any) -> int | None:
    if isinstance(left, int) and isinstance(right, int):
        return right - left
    return None
