import type { ProjectHealth, ProjectRequirementView, ProjectWorkspaceView } from "../model-management-types";
import type { ServiceClient } from "../types";

export function projectHealth(project: ProjectWorkspaceView): ProjectHealth {
  if (!project.active) return "unavailable";
  if (!project.requirements.length) return "incomplete";
  if (project.requirements.some((item) => ["blocked", "unavailable", "failed"].includes(item.state.toLowerCase()))) return "blocked";
  if (project.requirements.some((item) => item.blockers.length || !item.deployment_id || !item.credential_ready)) return "attention";
  if (project.requirements.some((item) => !item.connectivity_checked_at || !item.capability_checked_at)) return "incomplete";
  return "healthy";
}

export function requirementAttention(requirement: ProjectRequirementView): boolean {
  return Boolean(requirement.blockers.length || !requirement.deployment_id || !requirement.credential_ready || !requirement.connectivity_checked_at || !requirement.capability_checked_at);
}

export function credentialHealth(client: ServiceClient): "connected" | "expiring" | "invalid" | "unchecked" {
  if (client.status !== "active" || client.credential_revoked_at) return "invalid";
  if (client.credential_expires_at) {
    const remaining = Date.parse(client.credential_expires_at) - Date.now();
    if (remaining <= 14 * 24 * 60 * 60 * 1000) return "expiring";
  }
  return client.last_used_at ? "connected" : "unchecked";
}

export const credentialHealthLabels = {
  connected: "Applicatie verbonden",
  expiring: "Sleutel verloopt binnenkort",
  invalid: "Geen geldige toegang",
  unchecked: "Verbinding niet recent gecontroleerd",
} as const;

export function modelUsageFromProjects(modelId: string, projects: ProjectWorkspaceView[]): string[] {
  return projects.filter((project) => project.requirements.some((requirement) => requirement.serving_model?.model_id === modelId)).map((project) => project.name);
}
