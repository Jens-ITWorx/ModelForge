-- Runtime privileges from the 1.2.4 and 1.3 RC migration trees.
-- Apply in a transaction on a provisioned, isolated restore target.
set local search_path = pg_catalog, public;

do $preflight$
begin
    if session_user <> 'modelforge' or current_user <> session_user
       or (select count(*) from pg_roles where rolname in ('modelforge', 'modelforge_runtime')
           and rolcanlogin and not (rolsuper or rolcreatedb or rolcreaterole or rolreplication
                                    or rolbypassrls)) <> 2
       or (select rolinherit from pg_roles where rolname = 'modelforge_runtime')
       or exists (select from pg_auth_members where member in
                  ('modelforge'::regrole, 'modelforge_runtime'::regrole))
       or (select count(*) from public.alembic_version) <> 1
       or (select version_num from public.alembic_version) not in ('20260909_0032a','20261118_0040')
    then
        raise exception 'restore requires the provisioned non-admin roles and a qualified restore schema';
    end if;
    execute format('revoke create, temporary on database %I from public, modelforge_runtime',
                   current_database());
end
$preflight$;

revoke all on schema modelforge_audit from public;
revoke create on schema public, modelforge_audit from public, modelforge_runtime;
grant usage on schema public, modelforge_audit to modelforge_runtime;
revoke all on all tables in schema public from public, modelforge_runtime;
revoke all on all sequences in schema public from public, modelforge_runtime;
revoke execute on all functions in schema public, modelforge_audit from public, modelforge_runtime;

-- These grants match the canonical migrations on both supported release lines.
-- Restrict new rights to package-owned relation names, never arbitrary backup objects.
grant select, usage on sequence
    public.audit_chain_heads_singleton_id_seq, public.audit_events_sequence_seq,
    public.configuration_revisions_revision_seq, public.configuration_state_id_seq,
    public.managed_operator_state_singleton_id_seq,
    public.platform_secret_activations_singleton_id_seq,
    public.platform_secret_state_singleton_id_seq
    to modelforge_runtime;

grant delete, insert, select, update on table
    public.accelerator_telemetry_latest, public.accelerators, public.advisor_policies,
    public.advisor_recommendations, public.alembic_version, public.alert_history_events,
    public.alert_rule_revisions, public.artifact_inspections, public.artifact_job_attempts,
    public.artifact_jobs, public.artifact_location_removal_records, public.artifact_locations,
    public.artifact_recovery_operations, public.artifact_set_members, public.artifact_sets,
    public.backup_manifest_entries, public.backup_sets, public.benchmark_suites,
    public.capabilities, public.capability_contracts, public.capability_deployments,
    public.capability_evaluation_runs, public.capability_evaluation_suites,
    public.capability_experiment_routes, public.capability_resource_envelopes,
    public.capacity_aggregates, public.capacity_snapshots, public.co_residency_evidence,
    public.compute_nodes, public.configuration_state, public.deployment_candidates,
    public.deployments, public.derived_artifact_sources, public.derived_artifacts,
    public.discovery_candidate_assessments, public.download_plan_files, public.download_plans,
    public.embedding_migrations, public.embedding_spaces, public.evaluation_case_results,
    public.evaluation_cases, public.evaluation_comparisons, public.evaluation_runs,
    public.evaluation_suite_revisions, public.evaluation_suites, public.execution_approvals,
    public.experiments, public.external_creative_action_attestations,
    public.external_creative_allocations, public.external_creative_cpu_allocations,
    public.external_creative_cpu_completions, public.external_creative_cpu_pools,
    public.external_creative_cpu_resources, public.external_creative_profile_observations,
    public.external_creative_resources, public.gateway_requests, public.gpu_leases,
    public.hardware_inventory_runs, public.host_telemetry_latest,
    public.incident_timeline_events, public.lifecycle_approval_evidence,
    public.lifecycle_approval_requests, public.lifecycle_canary_runs,
    public.lifecycle_cleanup_plans, public.lifecycle_events, public.lifecycle_operations,
    public.lifecycle_policy_revisions, public.lifecycle_promotion_plans,
    public.lifecycle_retention_records, public.lifecycle_rollback_snapshots,
    public.lifecycle_subjects, public.maintenance_windows,
    public.managed_operator_credential_activations, public.migration_batch_checkpoints,
    public.migration_cutover_operations, public.migration_events, public.migration_plans,
    public.migration_rollback_snapshots, public.migration_shadow_sessions,
    public.migration_validation_policy_revisions, public.migration_validation_snapshots,
    public.migrations, public.model_artifacts, public.model_comparisons,
    public.model_revisions, public.models, public.node_credentials,
    public.node_decommission_operations, public.node_enrollments, public.operational_alerts,
    public.operational_incidents, public.placement_plans, public.platform_secret_activations,
    public.platform_secret_tests, public.production_execution_approvals,
    public.project_bindings, public.project_evaluation_bindings, public.project_fit_evidence,
    public.projects, public.promotions, public.recommendations, public.recovery_asset_records,
    public.recovery_policy_revisions, public.reranking_case_results,
    public.reranking_evaluation_runs, public.residency_allocations, public.resource_envelopes,
    public.restore_operation_events, public.restore_operations, public.restore_plans,
    public.retention_policy_revisions, public.retrieval_candidate_pools,
    public.retrieval_pipeline_identities, public.runtime_compatibility_assessments,
    public.runtime_environments, public.runtime_probe_metrics, public.runtime_probes,
    public.runtime_profiles, public.scheduler_accelerator_states, public.scheduler_evictions,
    public.scheduler_policy_revisions, public.service_clients, public.service_credentials,
    public.service_level_indicators, public.serving_gpu_leases, public.serving_jobs,
    public.slo_evaluations, public.slo_policy_revisions, public.storage_roots,
    public.storage_volume_states, public.upstream_files, public.upstream_snapshots
    to modelforge_runtime;

grant insert, select on table
    public.configuration_revisions, public.platform_secret_versions, public.project_onboarding
    to modelforge_runtime;

grant insert, select, update on table
    public.managed_operator_credentials, public.managed_operator_identities,
    public.managed_operator_state
    to modelforge_runtime;

grant select on table
    public.audit_chain_heads, public.audit_events
    to modelforge_runtime;

grant select, update on table
    public.platform_secret_state
    to modelforge_runtime;

do $release_grants$
begin
    if (select version_num from public.alembic_version) = '20260909_0032a' then
        grant delete, insert, select, update on table
            public.benchmark_runs, public.model_update_notices, public.model_update_watches
            to modelforge_runtime;

    else
        grant delete, insert, select, update on table
            public.alert_notification_deliveries, public.model_change_cases,
            public.portfolio_reconciliation_runs, public.portfolio_repository_observations
            to modelforge_runtime;

        grant insert, select, update on table
            public.benchmark_runs, public.lab_execution_runs, public.model_update_notices,
            public.model_update_watches, public.selected_model_comparisons
            to modelforge_runtime;

    end if;
end
$release_grants$;

grant update (revoked_at) on public.platform_secret_versions to modelforge_runtime;
grant execute on function modelforge_audit.append_event_v2(
    uuid, timestamptz, text, text, text, text, text, text, text, jsonb,
    bigint, bigint, text, text, bigint, bigint, text
) to modelforge_runtime;

alter default privileges for role modelforge in schema public
    grant select, insert, update, delete on tables to modelforge_runtime;
alter default privileges for role modelforge in schema public
    grant usage, select on sequences to modelforge_runtime;
alter default privileges for role modelforge in schema public
    revoke execute on functions from public;
