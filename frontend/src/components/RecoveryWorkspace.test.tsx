import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { RecoveryWorkspace } from "./RecoveryWorkspace";

interface Options {
  verified?: boolean;
  staleBackup?: boolean;
  failedBackup?: boolean;
  unprotected?: boolean;
  sufficientCapacity?: boolean;
}

function backupSet(options: Options) {
  const failed = options.failedBackup ?? false;
  return {
    id: "backup-1", backup_id: "m15-rehearsal-a",
    state: failed ? "FAILED" : options.verified ? "VERIFIED" : "CREATED",
    policy_key: "control-plane.database", policy_revision: 1, modelforge_version: "0.1.0",
    modelforge_commit: "f".repeat(40), schema_revision: "20260827_0021",
    environment_fingerprint: {}, database_identity: { major_version: 17, server_version: "17.11" },
    destination_root: "/data/backups", manifest_relative_path: "m15-rehearsal-a/manifest.json",
    manifest_sha256: "a".repeat(64), included_asset_classes: ["AUTHORITATIVE"],
    excluded_asset_classes: ["EPHEMERAL"], payload_bytes: 4_294_967_296, encrypted: true,
    encryption_algorithm: "AES-256-GCM", encryption_key_id: "modelforge-backup-key-1",
    verification_details: failed
      ? { verification: { checks: { manifest_hash: "MATCH" } } }
      : { verification: { checks: { manifest_hash: "MATCH", manifest_completeness: "COMPLETE", payload_hashes: "MATCH", archive_structure: "READABLE:412" } } },
    verified_at: options.verified ? "2026-08-27T09:00:00Z" : null,
    failure_code: failed ? "HASH_MISMATCH" : null,
    failure_reason: failed ? "database.dump payload hash does not match the manifest" : null,
    milestone: "m15-baseline", legal_hold: false,
    restore_eligible: options.verified === true && !failed,
    reason: "M15 disaster-recovery rehearsal", created_by: "operator",
    started_at: "2026-08-27T08:58:00Z", completed_at: "2026-08-27T08:59:00Z",
    expires_at: "2026-09-26T08:59:00Z", created_at: "2026-08-27T08:58:00Z",
    entries: [{ id: "entry-1", logical_asset_type: "control_plane_database", object_name: "database.dump.enc", relative_path: "m15-rehearsal-a/database.dump.enc", size_bytes: 4_294_967_296, sha256: "b".repeat(64), source_generation: "pg_dump:20260827_0021", schema_version: "20260827_0021", dependency_refs: {} }],
  };
}

function mockRecovery(options: Options = {}, includeSecondBackup = false): void {
  const resolved: Options = { ...options, verified: options.verified ?? true };
  const verified = resolved.verified === true;
  vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
    const url = String(input); let payload: unknown = [];
    if (url.includes("/recovery/dashboard")) payload = {
      observed_at: "2026-08-27T10:00:00Z", point_in_time_support: "NOT_SUPPORTED",
      latest_verified_backup_id: verified ? "m15-rehearsal-a" : null,
      latest_verified_backup_at: verified ? "2026-08-27T09:00:00Z" : null,
      latest_verified_backup_age_seconds: verified ? 3600 : null,
      latest_verified_schema_revision: verified ? "20260827_0021" : null,
      backup_states: verified ? { VERIFIED: 1 } : {}, verified_backup_count: verified ? 1 : 0,
      stale_backup: resolved.staleBackup ?? false, backup_staleness_threshold_seconds: 93600,
      last_restore_rehearsal_at: verified ? "2026-08-27T09:10:00Z" : null,
      last_restore_rehearsal_state: verified ? "READY" : null,
      observed_restore_seconds: verified ? 78.42 : null,
      observed_rpo_seconds: verified ? 612.5 : null,
      protected_asset_count: verified ? 14 : 13,
      unprotected_assets: resolved.unprotected ? ["postgres.modelforge"] : [],
      readiness: [
        { asset_key: "postgres.modelforge", asset_name: "ModelForge PostgreSQL database", asset_class: "AUTHORITATIVE", readiness: resolved.unprotected ? "UNPROTECTED" : "PROTECTED", policy_key: "control-plane.database", rpo_seconds: 86400, detail: resolved.unprotected ? "no verified backup exists yet" : "protected by verified backup m15-rehearsal-a" },
        { asset_key: "artifacts.huggingface", asset_name: "Hugging Face model artifacts", asset_class: "REBUILDABLE", readiness: "REHYDRATABLE", policy_key: "artifacts.rehydratable", rpo_seconds: null, detail: "exact-revision redownload into quarantine, verify, then promote" },
        { asset_key: "credentials.project", asset_name: "Project gateway credentials", asset_class: "SECRET", readiness: "ROTATION_REQUIRED", policy_key: "secrets.credentials", rpo_seconds: null, detail: "hashes restore as authoritative state; plaintext is unrecoverable" },
        { asset_key: "external.examplerag", asset_name: "ExampleRAG Qdrant collections and aliases", asset_class: "EXTERNAL", readiness: "EXTERNAL_DEPENDENCY", policy_key: "external.projects", rpo_seconds: null, detail: "owned by ExampleRAG; ModelForge recovery never writes to it" },
      ],
      coverage_ratio: resolved.unprotected ? 0.9286 : 1, estimated_protected_bytes: 4_294_967_296,
      estimated_rehydratable_bytes: 548_000_000, destination_capacity_bytes: 1_099_511_627_776,
      destination_free_bytes: 549_755_813_888,
    };
    else if (url.includes("/recovery/capacity")) payload = {
      bytes_to_copy: 4_294_967_296, bytes_manifest_only: 548_000_000,
      estimated_protected_bytes: 4_294_967_296, available_bytes: 549_755_813_888,
      capacity_bytes: 1_099_511_627_776, sufficient: resolved.sufficientCapacity ?? true,
      detail: (resolved.sufficientCapacity ?? true) ? "549755813888 bytes available for an estimated 13958643712 byte requirement" : "only 1024 bytes remain for an estimated 13958643712 byte requirement",
    };
    else if (url.includes("/recovery/retention/preview")) payload = {
      observed_at: "2026-09-23T12:00:00Z", policy_key: "control-plane.database", policy_revision: 3,
      minimum_verified_backups: 2, active_restore_in_progress: false,
      retained_backup_ids: ["m15-rehearsal-a", "m15-rehearsal-b"],
      expiring_backup_ids: ["m15-expired-a"],
      decisions: [
        { backup_id: "m15-rehearsal-a", current_state: "VERIFIED", decision: "RETAIN", reason: "MINIMUM_VERIFIED_BACKUPS", expires_at: "2026-09-01T10:00:00Z" },
        { backup_id: "m15-rehearsal-b", current_state: "VERIFIED", decision: "RETAIN", reason: "MINIMUM_VERIFIED_BACKUPS", expires_at: "2026-09-02T10:00:00Z" },
        { backup_id: "m15-expired-a", current_state: "FAILED", decision: "EXPIRE", reason: "RETENTION_ELIGIBLE", expires_at: "2026-08-01T10:00:00Z" },
      ],
    };
    else if (url.includes("/recovery/policies")) payload = [
      { id: "policy-1", key: "control-plane.database", name: "Control-plane PostgreSQL", revision: 1, asset_class: "AUTHORITATIVE", backup_method: "POSTGRES_LOGICAL_CUSTOM", retention_days: 30, minimum_verified_backups: 2, rpo_seconds: 86400, rto_target_seconds: 3600, restore_verification: "FULL_RESTORE", encryption_required: true, external_dependency: false, rehydration_allowed: false, secret_class: null, rationale: "Provenance, lifecycle, migration, approval and audit truth exist nowhere else.", active: true, fingerprint: "c".repeat(64), created_by: "modelforge", created_at: "2026-08-27T08:00:00Z" },
      { id: "policy-2", key: "runtime.ephemeral", name: "Queues, leases and runtime residency", revision: 1, asset_class: "EPHEMERAL", backup_method: "NOT_BACKED_UP", retention_days: 1, minimum_verified_backups: 1, rpo_seconds: null, rto_target_seconds: 300, restore_verification: "NOT_APPLICABLE", encryption_required: false, external_dependency: false, rehydration_allowed: false, secret_class: null, rationale: "Redis queues, GPU leases, residency and NVML telemetry describe the present, not history.", active: true, fingerprint: "d".repeat(64), created_by: "modelforge", created_at: "2026-08-27T08:00:00Z" },
    ];
    else if (url.includes("/recovery/assets")) payload = [
      { id: "asset-1", key: "postgres.modelforge", name: "ModelForge PostgreSQL database", asset_class: "AUTHORITATIVE", owner: "modelforge-control-plane", location: "postgres:5432/modelforge", backup_method: "POSTGRES_LOGICAL_CUSTOM", restore_method: "pg_restore of a verified custom-format dump into a fresh database", rebuild_method: null, rpo_seconds: 86400, readiness: "PROTECTED", dependencies: ["backup.destination"], notes: "Provenance, lifecycle, migration, approvals, audit and observability history.", policy_key: "control-plane.database", updated_at: "2026-08-27T08:00:00Z" },
      { id: "asset-2", key: "external.examplerag", name: "ExampleRAG Qdrant collections and aliases", asset_class: "EXTERNAL", owner: "examplerag", location: "ExampleRAG-owned Qdrant instance", backup_method: "NOT_BACKED_UP", restore_method: "owned by ExampleRAG; ModelForge recovery never writes to it", rebuild_method: "ExampleRAG reindex using a ModelForge capability", rpo_seconds: null, readiness: "EXTERNAL_DEPENDENCY", dependencies: [], notes: "A ModelForge restore must leave the production alias untouched.", policy_key: "external.projects", updated_at: "2026-08-27T08:00:00Z" },
    ];
    else if (url.includes("/recovery/backups")) {
      const first = backupSet(resolved);
      payload = includeSecondBackup ? [first, { ...first, id: "backup-2", backup_id: "m15-rehearsal-b" }] : [first];
    }
    else if (url.includes("/recovery/restore-plans")) payload = [{
      id: "plan-1", backup_set_id: "backup-1", backup_id: "m15-rehearsal-a", mode: "VALIDATION",
      state: "PREFLIGHT_PASSED", target_environment: "ISOLATED", target_label: "m15-isolated-restore",
      database_destination_redacted: "postgresql+psycopg://modelforge:***@postgres:5432/mf_restore",
      artifact_strategy: "MANIFEST_ONLY", secret_strategy: "RESTORE_HASHES", node_strategy: "NONE",
      expected_modelforge_version: null,
      preflight: { status: "PASS", checks: [{ check: "backup_verified", status: "PASS", detail: "backup state is VERIFIED" }, { check: "destination_isolation", status: "PASS", detail: "postgresql+psycopg://modelforge:***@postgres:5432/mf_restore" }], failure_codes: [] },
      validation_requirements: {}, fingerprint: "e".repeat(64),
      reason: "isolated M15 validation restore rehearsal", created_by: "operator",
      created_at: "2026-08-27T09:05:00Z",
    }];
    else if (url.includes("/recovery/restore-operations")) payload = [{
      id: "restore-1", plan_id: "plan-1", backup_set_id: "backup-1", backup_id: "m15-rehearsal-a",
      state: "READY", mode: "VALIDATION", attempt: 1, idempotency_key: "f".repeat(64),
      preflight_result: { status: "PASS" },
      phase_durations: { PREFLIGHT: 1.21, RESTORING_DATABASE: 61.4, VALIDATING: 12.8 },
      source_fingerprint: { digest: "1".repeat(64) }, restored_fingerprint: { digest: "1".repeat(64) },
      fingerprint_diff: { identical: true, identical_table_count: 112, differences: [] },
      validation_result: { table_count: 113, fingerprint_identical: true, differing_groups: [], observed_rpo_seconds: 612.5 },
      rpo_seconds: 612.5, rto_seconds: 78.42, failure_code: null, failure_reason: null,
      started_at: "2026-08-27T09:10:00Z", updated_at: "2026-08-27T09:11:20Z", ready_at: "2026-08-27T09:11:20Z",
    }];
    else if (url.includes("/recovery/artifact-recoveries")) payload = [{
      id: "artifact-1", restore_operation_id: null, artifact_set_id: "set-1",
      model_revision_id: "revision-1", recovery_class: "REHYDRATABLE", state: "RECOVERED",
      upstream_repository: "nomic-ai/nomic-embed-text-v1.5", upstream_commit_sha: "a".repeat(40),
      target_storage_root_id: "root-1", expected_files: [{ filename: "model.safetensors" }],
      verified_files: [{ filename: "model.safetensors" }], bytes_total: 548_000_000,
      bytes_recovered: 548_000_000, download_plan_id: null, artifact_job_id: null,
      lineage: { lineage_preserved: true }, duration_seconds: 96.3, failure_code: null,
      failure_reason: null, started_at: "2026-08-27T09:20:00Z", completed_at: "2026-08-27T09:21:36Z",
    }];
    return Promise.resolve(new Response(JSON.stringify(payload), { status: 200 }));
  }));
}

async function load(options: Options = {}, targetBackupId?: string, includeSecondBackup = false) {
  mockRecovery(options, includeSecondBackup);
  const view = render(<RecoveryWorkspace targetBackupId={targetBackupId} />);
  fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "operator-test" } });
  fireEvent.click(screen.getByRole("button", { name: "Herstel laden" }));
  await screen.findByRole("tab", { name: "Back-upsets" });
  return view;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("M15 recovery operator workspace", () => {
  it("shows the latest verified backup, its age, schema and measured RTO/RPO", async () => {
    await load();
    expect(await screen.findByText("m15-rehearsal-a")).toBeInTheDocument();
    expect(screen.getByText("20260827_0021")).toBeInTheDocument();
    expect(screen.getByText("78,4 s")).toBeInTheDocument();
    expect(screen.getByText(/10,2 min/)).toBeInTheDocument();
    expect(screen.getByText("Herstel naar een tijdstip: niet ondersteund")).toBeInTheDocument();
    expect(screen.getByText("Binnen het herstelbeleidsvenster")).toBeInTheDocument();
  });

  it("shows exact read-only retention decisions and clears them on a new refresh", async () => {
    await load();
    const applyButton = screen.getByRole("button", { name: "Bewaring toepassen" });
    expect(applyButton).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Bewaring voorvertonen" }));
    const preview = await screen.findByRole("region", { name: "Voorbeeld van bewaring" });
    expect(within(preview).getByText("m15-rehearsal-a")).toBeInTheDocument();
    expect(within(preview).getByText("m15-rehearsal-b")).toBeInTheDocument();
    expect(within(preview).getByText("m15-expired-a")).toBeInTheDocument();
    expect(within(preview).getByText(/Bij het toepassen van bewaring worden de actuele records en het beleid opnieuw berekend/)).toBeInTheDocument();
    expect(applyButton).toBeEnabled();

    const calls = vi.mocked(fetch).mock.calls;
    const previewCall = calls.find(([input]) => String(input).includes("/recovery/retention/preview"));
    expect(previewCall?.[1]?.method).not.toBe("POST");
    expect(calls.some(([input]) => String(input).includes("/recovery/retention/run"))).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "Herstel laden" }));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Voorbeeld van bewaring" })).not.toBeInTheDocument());
    expect(applyButton).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "Bewaring voorvertonen" }));
    await screen.findByRole("region", { name: "Voorbeeld van bewaring" });
    fireEvent.change(screen.getByLabelText("API-sleutel operator"), { target: { value: "replacement-token" } });
    await waitFor(() => expect(screen.queryByRole("region", { name: "Voorbeeld van bewaring" })).not.toBeInTheDocument());
    expect(applyButton).toBeDisabled();
  });

  it("never invents recovery figures when nothing has been backed up", async () => {
    await load({ verified: false, staleBackup: true, unprotected: true });
    expect(await screen.findByText("Geen")).toBeInTheDocument();
    expect(screen.getByText("De gezaghebbende status is momenteel onbeschermd.")).toBeInTheDocument();
    expect(screen.getAllByText("niet gemeten").length).toBeGreaterThan(0);
    expect(screen.getByText(/Onbeschermd: postgres.modelforge/)).toBeInTheDocument();
    expect(screen.getByText(/Verouderd ten opzichte van een beleidsvenster van 26\.0 u/)).toBeInTheDocument();
  });

  it("separates protected, rehydratable, rotation-required and external readiness", async () => {
    await load();
    await screen.findByText("ModelForge PostgreSQL database");
    expect(screen.getByText("PROTECTED")).toBeInTheDocument();
    expect(screen.getByText("REHYDRATABLE")).toBeInTheDocument();
    expect(screen.getByText("ROTATION REQUIRED")).toBeInTheDocument();
    expect(screen.getByText("EXTERNAL DEPENDENCY")).toBeInTheDocument();
    expect(screen.getByText(/owned by ExampleRAG; ModelForge recovery never writes to it/)).toBeInTheDocument();
  });

  it("shows a verified backup as restore eligible with its manifest and encryption identity", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Back-upsets" }));
    expect(await screen.findByText("VERIFIED")).toBeInTheDocument();
    expect(screen.getByText(/Kan worden hersteld/)).toBeInTheDocument();
    expect(screen.getByText("AES-256-GCM · modelforge-backup-key-1")).toBeInTheDocument();
    expect(screen.getByText("aaaaaaaaaaaa…")).toBeInTheDocument();
    expect(screen.getByText("4,00 GiB")).toBeInTheDocument();
  });

  it("shows a failed backup with its failure code and refuses to call it eligible", async () => {
    await load({ verified: false, failedBackup: true });
    fireEvent.click(screen.getByRole("tab", { name: "Back-upsets" }));
    expect(await screen.findByText("FAILED")).toBeInTheDocument();
    expect(screen.getByText(/Kan niet worden hersteld/)).toBeInTheDocument();
    expect(screen.getByText(/HASH_MISMATCH: database.dump payload hash does not match the manifest/)).toBeInTheDocument();
  });

  it("warns instead of proceeding when the backup destination lacks capacity", async () => {
    await load({ sufficientCapacity: false });
    fireEvent.click(screen.getByRole("tab", { name: "Back-upsets" }));
    expect(await screen.findByText("Onvoldoende capaciteit op de bestemming")).toBeInTheDocument();
    expect(screen.getAllByText(/only 1024 bytes remain/).length).toBeGreaterThan(0);
  });

  it("lists the individual verification checks that promoted a backup", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Verificatie" }));
    expect(await screen.findByText("manifest hash")).toBeInTheDocument();
    expect(screen.getByText("manifest completeness")).toBeInTheDocument();
    expect(screen.getByText("READABLE:412")).toBeInTheDocument();
    expect(screen.getByText("1 manifestobject")).toBeInTheDocument();
  });

  it("shows a restore plan with a redacted destination and its preflight checks", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Herstelplannen" }));
    expect(await screen.findByText("m15-isolated-restore")).toBeInTheDocument();
    expect(screen.getAllByText(/postgresql\+psycopg:\/\/modelforge:\*\*\*@postgres:5432\/mf_restore/).length).toBe(2);
    expect(screen.getByText("PREFLIGHT PASSED")).toBeInTheDocument();
    expect(screen.getByText("destination isolation")).toBeInTheDocument();
  });

  it("reports restore phase timing and the semantic fingerprint comparison", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Herstellingen" }));
    expect(await screen.findByText("READY")).toBeInTheDocument();
    expect(screen.getByText("identiek aan het back-uppunt")).toBeInTheDocument();
    expect(screen.getByText("61,40 s")).toBeInTheDocument();
    expect(screen.getByText("113")).toBeInTheDocument();
    expect(screen.getByText("geen")).toBeInTheDocument();
  });

  it("shows artifact recovery bound to an exact upstream revision", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Artifactherstel" }));
    expect(await screen.findByText("nomic-ai/nomic-embed-text-v1.5")).toBeInTheDocument();
    expect(screen.getByText(/Exacte revisie aaaaaaaaaaaa…/)).toBeInTheDocument();
    expect(screen.getByText("RECOVERED")).toBeInTheDocument();
  });

  it("shows versioned policies including the deliberately unbacked ephemeral class", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Beleidsregels" }));
    expect(await screen.findByText("Queues, leases and runtime residency")).toBeInTheDocument();
    expect(screen.getByText("NOT_BACKED_UP")).toBeInTheDocument();
    expect(screen.getByText("niet van toepassing")).toBeInTheDocument();
    expect(screen.getByText("30 dagen · 2 geverifieerd bewaren")).toBeInTheDocument();
  });

  it("shows the classified asset inventory with owners and external boundaries", async () => {
    await load();
    fireEvent.click(screen.getByRole("tab", { name: "Assets" }));
    expect(await screen.findByText("examplerag")).toBeInTheDocument();
    expect(screen.getByText("backup.destination")).toBeInTheDocument();
    expect(screen.getByText("niet herbouwbaar")).toBeInTheDocument();
  });

  it("keeps the operator credential out of the rendered document", async () => {
    await load();
    const input = screen.getByLabelText("API-sleutel operator") as HTMLInputElement;
    expect(input.type).toBe("password");
    expect(document.body.textContent).not.toContain("operator-test");
  });

  it("tracks backup target changes in the same mount and fails closed through a missing target", async () => {
    const view = await load({}, "backup-1", true);
    expect(screen.getByRole("tab", { name: "Back-upsets" })).toHaveAttribute("aria-selected", "true");
    expect(within(screen.getByRole("article", { name: "Back-upset backup-1" })).getByText("Snelsprongdoel")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: "Herstelgereedheid" }));
    view.rerender(<RecoveryWorkspace targetBackupId="backup-2" />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Back-upsets" })).toHaveAttribute("aria-selected", "true"));
    expect(within(screen.getByRole("article", { name: "Back-upset backup-2" })).getByText("Snelsprongdoel")).toBeInTheDocument();

    view.rerender(<RecoveryWorkspace targetBackupId="missing-backup" />);
    expect(await screen.findByRole("status")).toHaveTextContent(/Back-upset missing-backup staat niet in de geladen/i);
    expect(screen.queryByText("Snelsprongdoel")).not.toBeInTheDocument();

    view.rerender(<RecoveryWorkspace targetBackupId="backup-1" />);
    await waitFor(() => expect(screen.getByRole("tab", { name: "Back-upsets" })).toHaveAttribute("aria-selected", "true"));
    expect(within(screen.getByRole("article", { name: "Back-upset backup-1" })).getByText("Snelsprongdoel")).toBeInTheDocument();
  });

  it("does not select a different backup when a Quick Jump target is absent", async () => {
    await load({}, "missing-backup");
    expect(await screen.findByRole("status")).toHaveTextContent(/Back-upset missing-backup staat niet in de geladen/i);
    expect(screen.queryByText("Snelsprongdoel")).not.toBeInTheDocument();
  });
});
