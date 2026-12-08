"""Immutable names for the PostgreSQL audit privilege boundary.

Migration 0024 owns the DDL. Runtime code keeps only the callable contract and catalog policy
names here; it never receives the owner/migration credential or an arbitrary privileged SQL path.
"""

from __future__ import annotations

AUDIT_OWNER_ROLE = "modelforge"
AUDIT_RUNTIME_ROLE = "modelforge_runtime"
AUDIT_FUNCTION_SCHEMA = "modelforge_audit"
AUDIT_APPEND_FUNCTION = "append_event_v2"
AUDIT_MUTATION_TRIGGER_FUNCTION = "enforce_owner_mutation"
AUDIT_EVENT_MUTATION_TRIGGER = "trg_modelforge_audit_events_owner"
AUDIT_EVENT_TRUNCATE_TRIGGER = "trg_modelforge_audit_events_truncate_owner"
AUDIT_HEAD_MUTATION_TRIGGER = "trg_modelforge_audit_head_owner"
AUDIT_HEAD_TRUNCATE_TRIGGER = "trg_modelforge_audit_head_truncate_owner"
AUDIT_FUNCTION_SEARCH_PATH = "pg_catalog"

# ``pg_proc.prosrc`` hashes for the exact migration-0024 function bodies. Production startup
# attests these as well as owner/grants/search_path: a same-signature replacement is not the
# canonical boundary. The static migration test derives both values from its immutable SQL so a
# body edit cannot silently drift this copy.
AUDIT_APPEND_BODY_SHA256 = "c9154911f1b1b70f77fe2642de156c98358cd0423f0c3e2a75bc4f1ee4409a86"
AUDIT_GUARD_BODY_SHA256 = "8af5fc31f3b2c729445baaae902eccd9cb3d70b257d0a19e6399f538ee43c6bf"

POSTGRES_APPEND_AUDIT_SQL = """
select event_id, sequence, event_hash, occurred_at
from modelforge_audit.append_event_v2(
    cast(:event_id as uuid), cast(:occurred_at as timestamptz),
    :correlation_id, :actor_type, :actor_id, :action, :resource_type,
    :resource_id, :outcome, cast(:details_json as jsonb),
    :expected_event_count, :expected_last_sequence, :expected_last_event_hash,
    :expected_hash_format, :expected_v2_start_sequence,
    :expected_legacy_prefix_count, :expected_legacy_prefix_seal
)
""".strip()
