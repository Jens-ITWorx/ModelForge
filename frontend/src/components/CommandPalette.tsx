import { useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowRight, Command, Cpu, DatabaseBackup, FolderKanban, Search, ServerCog, Siren, Sparkles, Wrench, X } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { capabilityLabel, modelChangeStatusLabel } from "../lib/user-language";
import type { ModelChangeCase, ProjectWorkspaceView } from "../model-management-types";
import type { NavItem, RouteKey } from "../navigation";
import type { BackupSet, CapabilityDeployment, MigrationPlan, ModelSummary, NodeState, OperationalAlert } from "../types";

type ResultGroup = "Schermen" | "Geavanceerd" | "Projecten" | "Modellen" | "Modelwijzigingen" | "Nodes" | "Deployments" | "Back-ups" | "Migraties" | "Waarschuwingen";
type SearchErrorSource = "projecten" | "modelwijzigingen" | "back-ups" | "waarschuwingen" | "migration plans";
type PaletteResult = { id: string; group: ResultGroup; label: string; description: string; route: RouteKey; deepLink?: string; icon: NavItem["icon"] };

function navigationResult(item: NavItem): PaletteResult {
  return { id: `route-${item.key}`, group: item.advanced ? "Geavanceerd" : "Schermen", label: item.label, description: item.shortDescription, route: item.key, deepLink: item.advanced ? `#/advanced/${item.key}` : undefined, icon: item.icon };
}
function includesSearch(value: string[], needle: string): boolean { return !needle || value.some((part) => part.toLocaleLowerCase().includes(needle)); }

export function CommandPalette({ open, navigation, models, nodes, deployments, canSearchAdminEntities, onClose, onNavigate }: {
  open: boolean; navigation: NavItem[]; models: ModelSummary[]; nodes: NodeState[]; deployments: CapabilityDeployment[];
  canSearchAdminEntities: boolean; onClose: () => void; onNavigate: (key: RouteKey, deepLink?: string) => void;
}) {
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const [projects, setProjects] = useState<ProjectWorkspaceView[]>([]);
  const [changes, setChanges] = useState<ModelChangeCase[]>([]);
  const [backups, setBackups] = useState<BackupSet[]>([]);
  const [alerts, setAlerts] = useState<OperationalAlert[]>([]);
  const [migrationPlans, setMigrationPlans] = useState<MigrationPlan[]>([]);
  const [searchErrors, setSearchErrors] = useState<SearchErrorSource[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const restoreFocusRef = useRef<HTMLElement | null>(null);
  const listboxId = useId();

  useEffect(() => {
    if (!open) return undefined;
    restoreFocusRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    setQuery(""); setActiveIndex(0); setSearchErrors([]); setProjects([]); setChanges([]); setBackups([]); setAlerts([]); setMigrationPlans([]);
    window.requestAnimationFrame(() => inputRef.current?.focus());
    let alive = true;
    const adminToken = canSearchAdminEntities ? operatorCredentialReference() : "";
    const coreSearches = Promise.allSettled([api.projectWorkspace(), api.modelChanges()]);
    const adminSearches = adminToken
      ? Promise.allSettled([api.backupSets(adminToken), api.operationalAlerts(adminToken), api.migrationPlans(adminToken, 100)])
      : Promise.resolve(null);
    void Promise.all([coreSearches, adminSearches]).then(([coreResults, adminResults]) => {
      if (!alive) return;
      const errors: SearchErrorSource[] = [];
      const [projectResult, changeResult] = coreResults;
      if (projectResult.status === "fulfilled") setProjects(projectResult.value);
      else errors.push("projecten");
      if (changeResult.status === "fulfilled") setChanges(changeResult.value.items);
      else errors.push("modelwijzigingen");
      if (adminResults) {
        const [backupResult, alertResult, migrationPlanResult] = adminResults;
        if (backupResult.status === "fulfilled") setBackups(backupResult.value);
        else errors.push("back-ups");
        if (alertResult.status === "fulfilled") setAlerts(alertResult.value);
        else errors.push("waarschuwingen");
        if (migrationPlanResult.status === "fulfilled") setMigrationPlans(migrationPlanResult.value);
        else errors.push("migration plans");
      }
      setSearchErrors(errors);
    });
    return () => { alive = false; restoreFocusRef.current?.focus(); };
  }, [canSearchAdminEntities, open]);
  useEffect(() => {
    if (!open) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
      if (event.key === "Tab") {
        const focusable = dialogRef.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])');
        if (!focusable?.length) return;
        const first = focusable[0]; const last = focusable[focusable.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
      }
    };
    window.addEventListener("keydown", onKeyDown); return () => window.removeEventListener("keydown", onKeyDown);
  }, [onClose, open]);

  const results = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    const routes = navigation.map(navigationResult).filter((item) => {
      const nav = navigation.find((candidate) => `route-${candidate.key}` === item.id)!;
      return includesSearch([item.label, item.description, ...nav.keywords], needle);
    });
    if (!needle) return routes;
    const projectResults = projects.filter((project) => includesSearch([project.name, project.key, project.description, project.owner ?? "", ...project.requirements.map((requirement) => capabilityLabel(requirement.capability)), ...project.requirements.map((requirement) => requirement.serving_model?.display_name ?? "")], needle)).slice(0, 6).map((project): PaletteResult => ({ id: `project-${project.id}`, group: "Projecten", label: project.name, description: `${project.requirements.length} AI-taak${project.requirements.length === 1 ? "" : "en"} · ${project.key}`, route: "projects", deepLink: `#/projects/${encodeURIComponent(project.key)}`, icon: FolderKanban }));
    const modelResults = models.filter((model) => includesSearch([model.display_name, model.key, model.upstream_source, model.description ?? ""], needle)).slice(0, 6).map((model): PaletteResult => ({ id: `model-${model.id}`, group: "Modellen", label: model.display_name, description: model.upstream_source, route: "models", deepLink: `#/models/${encodeURIComponent(model.id)}`, icon: Sparkles }));
    const changeResults = changes.filter((change) => includesSearch([change.project_name, change.project_key, capabilityLabel(change.capability), change.current.display_name ?? "", change.candidate?.display_name ?? "", modelChangeStatusLabel(change.status), change.next_action], needle)).slice(0, 6).map((change): PaletteResult => ({ id: `change-${change.id}`, group: "Modelwijzigingen", label: `${change.project_name} · ${capabilityLabel(change.capability)}`, description: `${modelChangeStatusLabel(change.status)} · ${change.next_action}`, route: "projects", deepLink: `#/changes/${encodeURIComponent(change.id)}`, icon: Wrench }));
    const nodeResults = nodes.filter((node) => includesSearch([
      node.id, node.identity_key, node.hostname, node.display_name, node.status, node.liveness, node.agent_health,
      node.os_name ?? "", node.architecture ?? "", node.environment ?? "", node.role ?? "",
      ...Object.entries(node.labels).flatMap(([key, value]) => [key, String(value)]),
      ...node.accelerators.flatMap((accelerator) => [accelerator.name, accelerator.vendor, accelerator.id]),
    ], needle)).slice(0, 6).map((node): PaletteResult => ({ id: `node-${node.id}`, group: "Nodes", label: node.display_name, description: `${node.hostname} · ${node.liveness} · ${node.status}`, route: "nodes", deepLink: `#/nodes/${encodeURIComponent(node.id)}`, icon: Cpu }));
    const deploymentResults = deployments.filter((deployment) => includesSearch([
      deployment.id, deployment.capability, deployment.deployment_candidate_id, deployment.artifact_set_id,
      deployment.runtime_profile_id, deployment.compute_node_id, deployment.accelerator_id, deployment.channel,
      deployment.status, deployment.health_status, deployment.production ? "production" : "lab",
    ], needle)).slice(0, 6).map((deployment): PaletteResult => ({ id: `deployment-${deployment.id}`, group: "Deployments", label: deployment.capability, description: `${deployment.status} · ${deployment.health_status} · node ${deployment.compute_node_id}`, route: "capabilities", deepLink: `#/advanced/capabilities?deployment=${encodeURIComponent(deployment.id)}`, icon: ServerCog }));
    const backupResults = backups.filter((backup) => includesSearch([
      backup.id, backup.backup_id, backup.state, backup.policy_key, backup.modelforge_version,
      backup.milestone ?? "", backup.reason, backup.failure_code ?? "", backup.failure_reason ?? "",
    ], needle)).slice(0, 6).map((backup): PaletteResult => ({ id: `backup-${backup.id}`, group: "Back-ups", label: backup.backup_id, description: `${backup.state} · ${backup.policy_key} · ModelForge ${backup.modelforge_version}`, route: "recovery", deepLink: `#/advanced/recovery?backup=${encodeURIComponent(backup.id)}`, icon: DatabaseBackup }));
    const matchingMigrationPlans = migrationPlans.filter((plan) => includesSearch([
      plan.id, plan.project_id, plan.project_binding_id, plan.capability_contract_id,
      plan.migration_class, plan.environment, plan.state, plan.adapter.key, plan.adapter.version,
      plan.source_data_target, plan.target_shadow_target, plan.source_space_ref, plan.target_space_id,
      plan.corpus_revision, plan.migration_policy_revision, plan.validation_policy_revision_id,
      plan.lifecycle_approval_id, plan.promotion_plan_id ?? "", plan.rollback_target_ref,
      plan.plan_fingerprint, plan.approval_fingerprint, plan.failure_code ?? "", plan.last_cursor ?? "",
    ], needle));
    const matchingMigrationPlanIds = new Set(matchingMigrationPlans.map((plan) => plan.id));
    const migrationResults = changes.filter((change) => (change.migration_plan_id || change.impact?.migration_required)
      && includesSearch([
        change.migration_plan_id ?? "", change.impact?.migration_kind ?? "",
        ...(change.impact?.migration_required ? ["migration", "migratie", "herindexering"] : []),
      ], needle)
      && !(change.migration_plan_id && matchingMigrationPlanIds.has(change.migration_plan_id))).slice(0, 6).map((change): PaletteResult => ({
      id: `migration-${change.id}`, group: "Migraties", label: `${change.project_name} · ${change.impact?.migration_kind ?? "Herindexering"}`,
      description: `${change.migration_plan_id ? `Plan ${change.migration_plan_id} · ` : ""}${change.next_action}`,
      route: "projects", deepLink: `#/changes/${encodeURIComponent(change.id)}`, icon: ServerCog,
    }));
    const migrationPlanResults = matchingMigrationPlans.slice(0, 6).map((plan): PaletteResult => ({
      id: `migration-plan-${plan.id}`, group: "Migraties", label: `Migration plan · ${plan.state}`,
      description: `${plan.migration_class} · ${plan.environment} · ${plan.source_data_target} → ${plan.target_shadow_target} · ${plan.id}`,
      route: "migrations", deepLink: `#/advanced/migrations?migration=${encodeURIComponent(plan.id)}`, icon: ServerCog,
    }));
    const alertResults = alerts.filter((alert) => includesSearch([
      alert.id, alert.alert_type, alert.severity, alert.state, alert.source, alert.subject_type, alert.subject_ref, alert.summary,
    ], needle)).slice(0, 6).map((alert): PaletteResult => ({
      id: `alert-${alert.id}`, group: "Waarschuwingen", label: `${alert.alert_type.replaceAll("_", " ")} · ${alert.severity}`,
      description: `${alert.state} · ${alert.summary} · ${alert.subject_type} ${alert.subject_ref}`,
      route: "operations", deepLink: `#/advanced/operations?alert=${encodeURIComponent(alert.id)}`, icon: Siren,
    }));
    return [...routes, ...projectResults, ...modelResults, ...changeResults, ...nodeResults, ...deploymentResults, ...backupResults, ...migrationResults, ...migrationPlanResults, ...alertResults];
  }, [alerts, backups, changes, deployments, migrationPlans, models, navigation, nodes, projects, query]);
  const groups = useMemo(() => (["Schermen", "Geavanceerd", "Projecten", "Modellen", "Modelwijzigingen", "Nodes", "Deployments", "Back-ups", "Migraties", "Waarschuwingen"] as ResultGroup[]).map((group) => ({ group, items: results.filter((item) => item.group === group) })).filter((entry) => entry.items.length), [results]);
  useEffect(() => { setActiveIndex(0); }, [query]);
  if (!open) return null;
  const select = (item: PaletteResult) => { onNavigate(item.route, item.deepLink); onClose(); };
  return <div className="command-scrim" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="command-dialog product-command-dialog" role="dialog" aria-modal="true" aria-label="Zoeken in ModelForge" ref={dialogRef}>
      <div className="command-input-row"><Search size={18} aria-hidden="true" /><input ref={inputRef} value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={(event) => { if (event.key === "ArrowDown") { event.preventDefault(); setActiveIndex((value) => Math.min(value + 1, results.length - 1)); } if (event.key === "ArrowUp") { event.preventDefault(); setActiveIndex((value) => Math.max(value - 1, 0)); } if (event.key === "Home") { event.preventDefault(); setActiveIndex(0); } if (event.key === "End") { event.preventDefault(); setActiveIndex(Math.max(0, results.length - 1)); } if (event.key === "Enter" && results[activeIndex]) select(results[activeIndex]); }} placeholder="Zoek project, model, node, deployment, back-up, alert of functie…" aria-label="Zoeken in ModelForge" role="combobox" aria-autocomplete="list" aria-expanded="true" aria-controls={listboxId} aria-activedescendant={results[activeIndex] ? `${listboxId}-${results[activeIndex].id}` : undefined} /><button onClick={onClose} aria-label="Zoeken sluiten"><X size={16} /></button></div>
      <div id={listboxId} className="command-results" role="listbox" aria-label="Zoekresultaten">{groups.map(({ group, items }) => <section className="command-result-group" key={group} aria-label={group}><h3>{group}</h3>{items.map((item) => { const index = results.indexOf(item); const Icon = item.icon; return <button id={`${listboxId}-${item.id}`} key={item.id} role="option" aria-selected={activeIndex === index} onMouseEnter={() => setActiveIndex(index)} onClick={() => select(item)}><span className="command-result-icon"><Icon size={17} /></span><span><strong>{item.label}</strong><small>{item.description}</small></span><ArrowRight size={15} aria-hidden="true" /></button>; })}</section>)}</div>
      {!groups.length ? <div className="command-empty" role="status" aria-live="polite" aria-atomic="true">Geen resultaat voor “{query}”.</div> : null}
      <div className="command-hint"><span><Command size={13} /> K om te openen</span><span role={searchErrors.length ? "status" : undefined}>{searchErrors.length ? `Zoeken in ${searchErrors.join(", ")} is tijdelijk niet beschikbaar · Enter om te kiezen · Esc om te sluiten` : "Enter om te kiezen · Esc om te sluiten"}</span></div>
    </div>
  </div>;
}
