import { Fragment, useEffect, useMemo, useState } from "react";
import { Activity, AlertTriangle, CheckCircle2, Clock3, Gauge, History, LockKeyhole, RefreshCw, ServerCog } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { SelfCheckPanel } from "./SelfCheckPanel";
import { CreativeResourcePanel } from "./CreativeResourcePanel";
import { TroubleshootingPanel } from "./TroubleshootingPanel";
import { AuditTimelinePanel } from "./AuditTimelinePanel";
import { OperationsCockpit, type OperationsCockpitEvidence, type OperationsCockpitRead } from "./OperationsCockpit";
import { UpdatePreflightPanel } from "./UpdatePreflightPanel";
import { TabList, TabPanel } from "./TabList";
import type { CapacitySnapshot, OperationalAlert, OperationalIncident, OperationsOverview, SLOEvaluation } from "../types";

type Tab = "selfcheck" | "overview" | "slos" | "alerts" | "gpu" | "allocations" | "capacity" | "incidents" | "history" | "troubleshooting" | "auditTimeline" | "updatePreflight";
const tabs: Array<{ key: Tab; label: string }> = [
  { key: "overview", label: "Overview" }, { key: "selfcheck", label: "Self Check" }, { key: "slos", label: "SLOs" },
  { key: "alerts", label: "Alerts" }, { key: "gpu", label: "GPU" },
  { key: "allocations", label: "Allocations" },
  { key: "capacity", label: "Capacity" }, { key: "incidents", label: "Incidents" },
  { key: "history", label: "History" }, { key: "troubleshooting", label: "Troubleshooting" },
  { key: "auditTimeline", label: "Audit Timeline" }, { key: "updatePreflight", label: "Update preflight" },
];
const INCIDENT_PAGE_SIZE = 100;
interface OperationsData { overview: OperationsOverview | null; evaluations: SLOEvaluation[]; alerts: OperationalAlert[]; capacity: CapacitySnapshot[]; incidents: OperationalIncident[] }
const empty: OperationsData = { overview: null, evaluations: [], alerts: [], capacity: [], incidents: [] };
const unknownRead = <T,>(): OperationsCockpitRead<T> => ({ state: "unknown", reason: "not_loaded" });
function readEvidence<T>(request: Promise<T>): Promise<OperationsCockpitRead<T>> {
  return request.then((value): OperationsCockpitRead<T> => ({ state: "loaded", value }))
    .catch((): OperationsCockpitRead<T> => ({ state: "unknown", reason: "read_failed" }));
}

function date(value?: string | null): string { return value ? new Date(value).toLocaleString() : "—"; }
function bytes(value?: number | null): string { return value == null ? "unknown" : `${(value / 1024 ** 3).toFixed(2)} GiB`; }
function ratio(value?: number | null): string { return value == null ? "insufficient data" : `${(value * 100).toFixed(2)}%`; }
function stateClass(value: string): string { return value.toLowerCase().replaceAll("_", "-"); }

export function OperationsWorkspace({ targetAlertId, role = "viewer" }: { targetAlertId?: string | null; role?: "viewer" | "operator" | "admin" } = {}) {
  const sessionCredential = operatorCredentialReference();
  const [tab, setTab] = useState<Tab>(targetAlertId ? "alerts" : "overview");
  const [token, setToken] = useState(sessionCredential); const [data, setData] = useState<OperationsData>(empty);
  const [cockpitEvidence, setCockpitEvidence] = useState<OperationsCockpitEvidence>({ jobs: unknownRead(), selfCheck: unknownRead(), recovery: unknownRead(), activeLeases: unknownRead() });
  const [loading, setLoading] = useState(false); const [error, setError] = useState<string | null>(null);
  const [incidentsHaveMore, setIncidentsHaveMore] = useState(false);
  const [loadingMoreIncidents, setLoadingMoreIncidents] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const visibleTabs = role === "admin" ? tabs : tabs.filter((item) => item.key !== "updatePreflight");

  useEffect(() => { setTab(targetAlertId ? "alerts" : "overview"); }, [targetAlertId]);
  useEffect(() => { if (role !== "admin" && tab === "updatePreflight") setTab("overview"); }, [role, tab]);

  async function refresh() {
    if (!token) return; setLoading(true); setError(null);
    const capacityRequest = api.capacitySnapshots(token);
    const activeLeaseRequest = api.activeSchedulerLeases(token);
    const cockpitRequest = Promise.all([
      readEvidence(api.artifactJobs()),
      readEvidence(api.selfCheck(token)),
      readEvidence(api.recoveryDashboard(token)),
      readEvidence(activeLeaseRequest),
    ]).then(([jobs, selfCheck, recovery, activeLeases]) => setCockpitEvidence({ jobs, selfCheck, recovery, activeLeases }));
    try {
      const [overview, evaluations, alerts, capacity, incidents] = await Promise.all([
        api.operationsOverview(token), api.sloEvaluations(token), api.operationalAlerts(token),
        capacityRequest, api.operationalIncidents(token, INCIDENT_PAGE_SIZE, 0),
      ]);
      setData({ overview, evaluations, alerts, capacity, incidents });
      setIncidentsHaveMore(incidents.length === INCIDENT_PAGE_SIZE);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Operational state unavailable"); }
    finally { await cockpitRequest; setLoading(false); }
  }
  async function loadMoreIncidents() {
    if (!token || loadingMoreIncidents || loading) return;
    setLoadingMoreIncidents(true);
    setError(null);
    try {
      const next = await api.operationalIncidents(token, INCIDENT_PAGE_SIZE, data.incidents.length);
      setData((current) => ({ ...current, incidents: [...current.incidents, ...next] }));
      setIncidentsHaveMore(next.length === INCIDENT_PAGE_SIZE);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Incident history unavailable"); }
    finally { setLoadingMoreIncidents(false); }
  }
  async function run(action: () => Promise<unknown>, message: string) {
    setError(null); setNotice(null);
    try { await action(); setNotice(message); await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Operational action failed"); }
  }
  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);
  return <div className="operations-stack">
    {!sessionCredential ? <form className="panel operations-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><LockKeyhole size={25} /><div><span className="eyebrow">M14 · OPERATIONAL TRUTH</span><h2>SLOs, alerts and bounded capacity evidence</h2><p>Current state and historical confidence stay separate. The credential remains in memory and observability cannot gate serving.</p></div><label htmlFor="operations-operator-key">Operator API key</label><input id="operations-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Loading…" : "Load operations"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Operational view unavailable</strong><span>{error}. No healthy state is inferred.</span></div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="operations" label="Operations views" className="lifecycle-tabs operations-tabs" tabs={visibleTabs} active={tab} onSelect={setTab} />
    <TabPanel idPrefix="operations" active={tab}>
      {tab === "selfcheck" ? <SelfCheckPanel token={token} /> : null}
      {tab === "overview" ? <Overview data={data} cockpitEvidence={cockpitEvidence} /> : null}
      {tab === "slos" ? <SLOs evaluations={data.evaluations} token={token} run={run} /> : null}
      {tab === "alerts" ? <Alerts alerts={data.alerts} token={token} run={run} targetAlertId={targetAlertId} /> : null}
      {tab === "gpu" ? <GpuCapacity capacity={data.capacity} /> : null}
      {tab === "allocations" ? <CreativeResourcePanel token={token} /> : null}
      {tab === "capacity" ? <Capacity capacity={data.capacity} token={token} run={run} /> : null}
      {tab === "incidents" ? <Incidents incidents={data.incidents} haveMore={incidentsHaveMore} loadingMore={loadingMoreIncidents || loading} onLoadMore={() => void loadMoreIncidents()} /> : null}
      {tab === "history" ? <HistoryView alerts={data.alerts} evaluations={data.evaluations} /> : null}
      {tab === "troubleshooting" ? <TroubleshootingPanel token={token} /> : null}
      {tab === "auditTimeline" ? <AuditTimelinePanel token={token} /> : null}
      {tab === "updatePreflight" && role === "admin" ? <UpdatePreflightPanel token={token} /> : null}
    </TabPanel>
  </div>;
}

function Overview({ data, cockpitEvidence }: { data: OperationsData; cockpitEvidence: OperationsCockpitEvidence }) {
  const current = data.overview;
  const critical = data.alerts.filter((item) => item.severity === "CRITICAL" && ["PENDING", "FIRING", "ACKNOWLEDGED"].includes(item.state)).length;
  const insufficient = data.evaluations.filter((item) => item.state === "INSUFFICIENT_DATA" || item.state === "STALE").length;
  return <><OperationsCockpit evidence={cockpitEvidence} /><section className="operations-summary">
    <article className="panel"><Gauge /><span className="eyebrow">CURRENT HEALTH</span><h3>{current?.status ?? "UNKNOWN"}</h3><p>Observed {date(current?.observed_at)}</p></article>
    <article className="panel"><AlertTriangle /><span className="eyebrow">CRITICAL ACTIVE</span><h3>{critical}</h3><p>{data.alerts.length} total journaled alerts</p></article>
    <article className="panel"><Clock3 /><span className="eyebrow">EVIDENCE GAPS</span><h3>{insufficient}</h3><p>{current?.history_available ? "Historical samples available" : "No historical confidence yet"}</p></article>
  </section><section className="operations-grid"><HealthCards title="Capability health" values={current?.capability_health ?? []} emptyText="No capability health evidence is available." /><HealthCards title="Critical project health" values={current?.project_health ?? []} emptyText="No critical project health evidence is available." /></section></>;
}

function SLOs({ evaluations, token, run }: { evaluations: SLOEvaluation[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void> }) {
  return <section><div className="operations-section-title"><div><span className="eyebrow">VERSIONED POLICIES</span><h2>Service-level objectives and error budgets</h2></div><button disabled={!token} onClick={() => run(() => api.evaluateSlos(token), "A new immutable SLO evaluation snapshot was recorded.")}><Activity size={15} />Evaluate now</button></div><div className="operations-grid">{evaluations.length ? evaluations.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.environment} · REV {item.policy_revision}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state.replaceAll("_", " ")}</span></div><h3>{item.policy_key}</h3><p>{item.sli_key}</p><dl><dt>Observed</dt><dd>{item.threshold_ms ? `${item.observed_value?.toFixed(1) ?? "—"} ms` : ratio(item.observed_value)}</dd><dt>Population</dt><dd>{item.sample_count} ({item.bad_count} bad)</dd><dt>Error budget</dt><dd>{item.allowed_bad == null ? "LAB · no production budget" : `${item.remaining_bad?.toFixed(2)} remaining`}</dd><dt>Burn short / long</dt><dd>{item.short_burn_rate?.toFixed(2) ?? "—"} / {item.long_burn_rate?.toFixed(2) ?? "—"}</dd></dl></article>) : <Empty text="No SLO evaluations exist. Run an evaluation; low populations remain explicitly insufficient." />}</div></section>;
}

function Alerts({ alerts, token, run, targetAlertId }: { alerts: OperationalAlert[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void>; targetAlertId?: string | null }) {
  const selectedAlert = targetAlertId ? alerts.find((item) => item.id === targetAlertId) : undefined;
  return <section><div className="operations-section-title"><div><span className="eyebrow">DEDUPLICATED LIFECYCLE</span><h2>Pending, firing, acknowledged, resolved and suppressed</h2></div><button disabled={!token} onClick={() => run(() => api.evaluateOperationalAlerts(token), "Alert rules evaluated against current authoritative state.")}><RefreshCw size={15} />Evaluate alerts</button></div>
    {targetAlertId && !selectedAlert ? <p role="status">Alert {targetAlertId} was not found in the loaded bounded alert index. No other alert was selected.</p> : null}
    <div className="operations-grid">{alerts.length ? alerts.map((item) => <article className="panel operation-card" key={item.id} aria-label={`Alert ${item.id}`}>
      {item.id === targetAlertId ? <span className="eyebrow">QUICK JUMP TARGET</span> : null}
      <div><span className="eyebrow">{item.severity} · {item.source}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.alert_type.replaceAll("_", " ")}</h3><p>{item.summary}</p><dl><dt>Subject</dt><dd>{item.subject_type} · {item.subject_ref}</dd><dt>First / last</dt><dd>{date(item.first_seen_at)} / {date(item.last_seen_at)}</dd><dt>Occurrences</dt><dd>{item.occurrence_count}</dd></dl>{["PENDING", "FIRING"].includes(item.state) ? <button disabled={!token} onClick={() => run(() => api.acknowledgeOperationalAlert(item.id, "Acknowledged after operator review in Operations UI", token), "Alert acknowledgement was audited.")}>Acknowledge</button> : null}</article>) : <Empty text="No operational alerts have been journaled." />}</div>
  </section>;
}

function Capacity({ capacity, token, run }: { capacity: CapacitySnapshot[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void> }) {
  return <section><div className="operations-section-title"><div><span className="eyebrow">BOUNDED SNAPSHOTS</span><h2>Capacity history and confidence</h2></div><button disabled={!token} onClick={() => run(() => api.collectCapacity(token), "A capacity snapshot was collected from existing telemetry truth.")}><ServerCog size={15} />Collect snapshot</button></div><CapacityTrends capacity={capacity} /><NodeCapacity capacity={capacity} /></section>;
}
function NodeCapacity({ capacity }: { capacity: CapacitySnapshot[] }) { const latest = latestPerNode(capacity); return <div className="operations-grid">{latest.length ? latest.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">NODE · {item.availability}</span><span className={`status-chip ${stateClass(item.availability)}`}>{item.freshness_seconds.toFixed(1)}s old</span></div><h3>{item.node_name}</h3><dl><dt>System RAM available</dt><dd>{bytes(item.system_ram_available_bytes)}</dd><dt>Storage free</dt><dd>{bytes(item.storage_free_bytes)}</dd><dt>Observed</dt><dd>{date(item.observed_at)}</dd></dl></article>) : <Empty text="No capacity snapshots exist; current hardware state is not presented as historical confidence." />}</div>; }
function GpuCapacity({ capacity }: { capacity: CapacitySnapshot[] }) { const rows = latestPerNode(capacity).filter((item) => item.accelerator_id); return <div className="operations-grid">{rows.length ? rows.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">GPU · {item.pressure_state}</span><span className={`status-chip ${stateClass(item.availability)}`}>{item.availability}</span></div><h3>{item.node_name}</h3><dl><dt>Observed usage</dt><dd>{bytes(item.gpu_observed_bytes)}</dd><dt>Managed resident</dt><dd>{bytes(item.gpu_managed_resident_bytes)}</dd><dt>External usage</dt><dd>{bytes(item.gpu_external_bytes)}</dd><dt>Leased / reserve</dt><dd>{bytes(item.gpu_leased_bytes)} / {bytes(item.gpu_reserve_bytes)}</dd><dt>Schedulable</dt><dd>{bytes(item.gpu_schedulable_bytes)}</dd></dl></article>) : <Empty text="No accelerator capacity evidence is available." />}</div>; }
function latestPerNode(rows: CapacitySnapshot[]): CapacitySnapshot[] { const seen = new Set<string>(); return [...rows].sort((a, b) => b.observed_at.localeCompare(a.observed_at)).filter((item) => { const key = `${item.node_id}:${item.accelerator_id ?? "host"}`; if (seen.has(key)) return false; seen.add(key); return true; }); }
function CapacityTrends({ capacity }: { capacity: CapacitySnapshot[] }) {
  const groups = useMemo(() => { const result = new Map<string, CapacitySnapshot[]>(); for (const item of capacity) { const values = result.get(item.node_id) ?? []; values.push(item); result.set(item.node_id, values); } return [...result.values()].map((values) => values.sort((a, b) => a.observed_at.localeCompare(b.observed_at))); }, [capacity]);
  if (!groups.length || groups.every((items) => items.length < 3)) return <div className="state-card"><Clock3 size={18} />INSUFFICIENT_DATA · at least three persisted samples are required for a trend chart.</div>;
  return <div className="operations-grid capacity-trends">{groups.map((items) => items.length < 3 ? <article className="panel" key={items[0].node_id}><span className="eyebrow">{items[0].node_name}</span><p>INSUFFICIENT_DATA · {items.length} persisted sample{items.length === 1 ? "" : "s"}.</p></article> : <TrendChart key={items[0].node_id} items={items} />)}</div>;
}
function TrendChart({ items }: { items: CapacitySnapshot[] }) {
  const values = items.map((item) => item.gpu_schedulable_bytes ?? 0); const max = Math.max(...values, 1); const width = 320; const height = 90;
  const points = values.map((value, index) => `${(index / Math.max(1, values.length - 1)) * width},${height - (value / max) * height}`).join(" ");
  return <article className="panel operation-card"><div><span className="eyebrow">PERSISTED GPU HEADROOM</span><span className="status-chip">{items.length} samples</span></div><h3>{items[0].node_name}</h3><svg className="capacity-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${items[0].node_name} schedulable GPU capacity trend`}><polyline points={points} /></svg><small>{date(items[0].observed_at)} → {date(items.at(-1)?.observed_at)}</small></article>;
}

function Incidents({ incidents, haveMore, loadingMore, onLoadMore }: { incidents: OperationalIncident[]; haveMore: boolean; loadingMore: boolean; onLoadMore: () => void }) {
  return <><div className="operations-grid">{incidents.length ? incidents.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.correlation}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.title}</h3><p>{item.root_subject_type} · {item.root_subject_ref}</p><small>{date(item.first_seen_at)} → {date(item.resolved_at)}</small></article>) : <Empty text="No correlated incidents exist." />}</div>
    {haveMore ? <div className="operations-section-title"><p>Showing the newest {incidents.length} incidents.</p><button disabled={loadingMore} onClick={onLoadMore}><RefreshCw size={15} className={loadingMore ? "spin" : ""} />{loadingMore ? "Loading incidents…" : "Load older incidents"}</button></div> : null}
  </>;
}
function HistoryView({ alerts, evaluations }: { alerts: OperationalAlert[]; evaluations: SLOEvaluation[] }) { const entries = [...alerts.map((item) => ({ at: item.last_seen_at, title: `${item.alert_type} · ${item.state}`, detail: item.summary })), ...evaluations.map((item) => ({ at: item.observed_at, title: `${item.policy_key} · ${item.state}`, detail: `${item.sample_count} valid samples` }))].sort((a, b) => b.at.localeCompare(a.at)); return <div className="operations-timeline">{entries.length ? entries.map((item, index) => <article className="panel" key={`${item.at}-${index}`}><History size={16} /><div><strong>{item.title}</strong><p>{item.detail}</p><small>{date(item.at)}</small></div></article>) : <Empty text="No operational history exists yet." />}</div>; }
function HealthCards({ title, values, emptyText }: { title: string; values: Record<string, unknown>[]; emptyText: string }) {
  return <section><span className="eyebrow">{title}</span>{values.length ? values.map((item, index) => {
    const subject = String(item.capability ?? item.project ?? item.key ?? "Operational subject");
    const facts = Object.entries(item).filter(([key]) => !["capability", "project", "key"].includes(key)).slice(0, 6);
    return <article className="panel operation-card" key={`${subject}-${index}`}><h3>{subject}</h3><dl>{facts.map(([key, value]) => <Fragment key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{value && typeof value === "object" ? JSON.stringify(value) : String(value ?? "unknown")}</dd></Fragment>)}</dl><details><summary>Raw evidence</summary><pre>{JSON.stringify(item, null, 2)}</pre></details></article>;
  }) : <Empty text={emptyText} />}</section>;
}
function Empty({ text }: { text: string }) { return <div className="state-card"><Clock3 size={18} />{text}</div>; }
