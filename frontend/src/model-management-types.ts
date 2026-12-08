import type { ProjectWorkspaceData } from "./types";

export interface ServingModelIdentity {
  model_id: string;
  model_key: string;
  display_name: string;
  upstream_source: string;
  revision_id: string;
  upstream_revision: string;
  resolved_commit_sha: string;
  artifact_set_id: string;
  runtime_profile_id: string;
  compute_node_id: string;
  channel: string;
  production: boolean;
  artifact_availability: string;
}

export type ProjectRequirementView = ProjectWorkspaceData["requirements"][number] & {
  serving_model?: ServingModelIdentity | null;
};

export type ProjectWorkspaceView = Omit<ProjectWorkspaceData, "requirements"> & {
  requirements: ProjectRequirementView[];
};

export type ProjectHealth =
  | "healthy"
  | "attention"
  | "blocked"
  | "incomplete"
  | "unavailable";

export type ModelChangeStatus =
  | "searching"
  | "found"
  | "source_checked"
  | "downloaded"
  | "ready_to_test"
  | "tested"
  | "comparison_available"
  | "migration_required"
  | "ready_to_activate"
  | "active"
  | "checked"
  | "rolled_back"
  | "rejected";

export interface ModelChangeIdentity {
  model_id: string | null;
  display_name: string | null;
  revision_id: string | null;
  resolved_commit_sha: string | null;
  artifact_set_id: string | null;
  deployment_id: string | null;
}

export interface ModelChangeAcquisition {
  discovery_assessment_id: string | null;
  security_gate: string;
  license_gate: string;
  hardware_fit: string;
  storage_bytes: number | null;
  download_plan_id: string | null;
  artifact_job_id: string | null;
  download_status: string | null;
}

export interface ModelChangeImpact {
  affected_projects: string[];
  affected_project_count: number;
  application_change_required: boolean;
  migration_required: boolean;
  migration_kind: string;
  downtime_expected: boolean;
  rollback_available: boolean;
  blockers: string[];
}

export interface ModelChangeProgressStep {
  key: string;
  label: string;
  state: "done" | "current" | "upcoming" | "blocked";
}

export interface ModelChangeCase {
  id: string;
  project_binding_id: string;
  project_id: string;
  project_key: string;
  project_name: string;
  capability: string;
  status: ModelChangeStatus;
  stored_status: ModelChangeStatus;
  status_reason: string;
  version: number;
  current: ModelChangeIdentity;
  candidate: ModelChangeIdentity | null;
  acquisition: ModelChangeAcquisition;
  selected_comparison_id: string | null;
  migration_plan_id: string | null;
  lifecycle_plan_id: string | null;
  impact: ModelChangeImpact;
  next_action: string;
  progress: ModelChangeProgressStep[];
  created_by: string;
  updated_by: string;
  activated_at: string | null;
  checked_at: string | null;
  closed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ModelChangeList {
  items: ModelChangeCase[];
  total: number;
}
