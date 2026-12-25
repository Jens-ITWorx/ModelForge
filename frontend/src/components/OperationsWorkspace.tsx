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
import { formatDecimal, formatDateTime } from "../lib/format";

type Tab = "selfcheck" | "overview" | "slos" | "alerts" | "gpu" | "allocations" | "capacity" | "incidents" | "history" | "troubleshooting" | "auditTimeline" | "updatePreflight";
const tabs: Array<{ key: Tab; label: string }> = [
  { key: "overview", label: "Overzicht" }, { key: "selfcheck", label: "Zelftest" }, { key: "slos", label: "SLO's" },
  { key: "alerts", label: "Meldingen" }, { key: "gpu", label: "GPU" },
  { key: "allocations", label: "Toewijzingen" },
  { key: "capacity", label: "Capaciteit" }, { key: "incidents", label: "Incidenten" },
  { key: "history", label: "Geschiedenis" }, { key: "troubleshooting", label: "Probleemoplossing" },
  { key: "auditTimeline", label: "Audit-tijdlijn" }, { key: "updatePreflight", label: "Voorcontrole update" },
];
const INCIDENT_PAGE_SIZE = 100;
interface OperationsData { overview: OperationsOverview | null; evaluations: SLOEvaluation[]; alerts: OperationalAlert[]; capacity: CapacitySnapshot[]; incidents: OperationalIncident[] }
const empty: OperationsData = { overview: null, evaluations: [], alerts: [], capacity: [], incidents: [] };
const unknownRead = <T,>(): OperationsCockpitRead<T> => ({ state: "unknown", reason: "not_loaded" });
function readEvidence<T>(request: Promise<T>): Promise<OperationsCockpitRead<T>> {
  return request.then((value): OperationsCockpitRead<T> => ({ state: "loaded", value }))
    .catch((): OperationsCockpitRead<T> => ({ state: "unknown", reason: "read_failed" }));
}

function date(value?: string | null): string { return value ? formatDateTime(value) : "—"; }
function bytes(value?: number | null): string { return value == null ? "onbekend" : `${formatDecimal(value / 1024 ** 3, 2)} GiB`; }
function ratio(value?: number | null): string { return value == null ? "onvoldoende gegevens" : `${formatDecimal(value * 100, 2)}%`; }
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
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Operationele status niet beschikbaar"); }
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
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Incidentgeschiedenis niet beschikbaar"); }
    finally { setLoadingMoreIncidents(false); }
  }
  async function run(action: () => Promise<unknown>, message: string) {
    setError(null); setNotice(null);
    try { await action(); setNotice(message); await refresh(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Operationele actie mislukt"); }
  }
  useEffect(() => { if (sessionCredential) void refresh(); }, [sessionCredential]);
  return <div className="operations-stack">
    {!sessionCredential ? <form className="panel operations-boundary" onSubmit={(event) => { event.preventDefault(); void refresh(); }}><LockKeyhole size={25} /><div><span className="eyebrow">Gemeten operaties</span><h2>SLO's, meldingen en begrensd capaciteitsbewijs</h2><p>De huidige status en het historische vertrouwen blijven gescheiden. De sleutel blijft in het geheugen en observability kan serving nooit blokkeren.</p></div><label htmlFor="operations-operator-key">API-sleutel operator</label><input id="operations-operator-key" name="operator-api-key" type="password" value={token} onChange={(event) => setToken(event.target.value)} autoComplete="off" /><button type="submit" disabled={!token || loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Operaties laden…" : "Operaties laden"}</button></form> : null}
    {error ? <div className="error-banner"><strong>Operationele weergave niet beschikbaar</strong><span>{error}. Er wordt geen gezonde status afgeleid.</span></div> : null}
    {notice ? <div className="lifecycle-notice"><CheckCircle2 size={16} />{notice}</div> : null}
    <TabList idPrefix="operations" label="Operationele weergaven" className="lifecycle-tabs operations-tabs" tabs={visibleTabs} active={tab} onSelect={setTab} />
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
    <article className="panel"><Gauge /><span className="eyebrow">Huidige gezondheid</span><h3>{current ? { HEALTHY: "In orde", DEGRADED: "Werkt beperkt", OBSERVABILITY_DEGRADED: "Meting onvolledig" }[current.status] : "Onbekend"}</h3><p>Waargenomen op {date(current?.observed_at)}</p></article>
    <article className="panel"><AlertTriangle /><span className="eyebrow">Kritiek actief</span><h3>{critical}</h3><p>{data.alerts.length} gelogde meldingen in totaal</p></article>
    <article className="panel"><Clock3 /><span className="eyebrow">Bewijslacunes</span><h3>{insufficient}</h3><p>{current?.history_available ? "Historische samples beschikbaar" : "Nog geen historisch vertrouwen"}</p></article>
  </section><section className="operations-grid"><HealthCards title="Capability-gezondheid" values={current?.capability_health ?? []} emptyText="Er is geen bewijs van capability-gezondheid beschikbaar." /><HealthCards title="Gezondheid van kritieke projecten" values={current?.project_health ?? []} emptyText="Er is geen bewijs van de gezondheid van kritieke projecten beschikbaar." /></section></>;
}

function SLOs({ evaluations, token, run }: { evaluations: SLOEvaluation[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void> }) {
  return <section><div className="operations-section-title"><div><span className="eyebrow">Beleid met versies</span><h2>Service-level objectives en foutbudgetten</h2></div><button disabled={!token} onClick={() => run(() => api.evaluateSlos(token), "Er is een nieuwe onveranderlijke SLO-evaluatiesnapshot vastgelegd.")}><Activity size={15} />Nu evalueren</button></div><div className="operations-grid">{evaluations.length ? evaluations.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.environment} · rev. {item.policy_revision}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state.replaceAll("_", " ")}</span></div><h3>{item.policy_key}</h3><p>{item.sli_key}</p><dl><dt>Waargenomen</dt><dd>{item.threshold_ms ? `${(item.observed_value == null ? undefined : formatDecimal(item.observed_value, 1)) ?? "—"} ms` : ratio(item.observed_value)}</dd><dt>Populatie</dt><dd>{item.sample_count} ({item.bad_count} slecht)</dd><dt>Foutbudget</dt><dd>{item.allowed_bad == null ? "LAB · geen productiebudget" : `nog ${(item.remaining_bad == null ? undefined : formatDecimal(item.remaining_bad, 2))} over`}</dd><dt>Burn kort / lang</dt><dd>{(item.short_burn_rate == null ? undefined : formatDecimal(item.short_burn_rate, 2)) ?? "—"} / {(item.long_burn_rate == null ? undefined : formatDecimal(item.long_burn_rate, 2)) ?? "—"}</dd></dl></article>) : <Empty text="Er zijn geen SLO-evaluaties. Voer een evaluatie uit; kleine populaties blijven uitdrukkelijk onvoldoende." />}</div></section>;
}

function Alerts({ alerts, token, run, targetAlertId }: { alerts: OperationalAlert[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void>; targetAlertId?: string | null }) {
  const selectedAlert = targetAlertId ? alerts.find((item) => item.id === targetAlertId) : undefined;
  return <section><div className="operations-section-title"><div><span className="eyebrow">Gededupliceerde levenscyclus</span><h2>In afwachting, actief, bevestigd, opgelost en onderdrukt</h2></div><button disabled={!token} onClick={() => run(() => api.evaluateOperationalAlerts(token), "Meldingsregels geëvalueerd tegen de huidige gezaghebbende status.")}><RefreshCw size={15} />Meldingen evalueren</button></div>
    {targetAlertId && !selectedAlert ? <p role="status">Melding {targetAlertId} staat niet in de geladen, begrensde meldingsindex. Er is geen andere melding geselecteerd.</p> : null}
    <div className="operations-grid">{alerts.length ? alerts.map((item) => <article className="panel operation-card" key={item.id} aria-label={`Melding ${item.id}`}>
      {item.id === targetAlertId ? <span className="eyebrow">Snelsprongdoel</span> : null}
      <div><span className="eyebrow">{item.severity} · {item.source}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.alert_type.replaceAll("_", " ")}</h3><p>{item.summary}</p><dl><dt>Onderwerp</dt><dd>{item.subject_type} · {item.subject_ref}</dd><dt>Eerste / laatste</dt><dd>{date(item.first_seen_at)} / {date(item.last_seen_at)}</dd><dt>Aantal keer</dt><dd>{item.occurrence_count}</dd></dl>{["PENDING", "FIRING"].includes(item.state) ? <button disabled={!token} onClick={() => run(() => api.acknowledgeOperationalAlert(item.id, "Acknowledged after operator review in Operations UI", token), "De bevestiging van de melding is gelogd voor audit.")}>Bevestigen</button> : null}</article>) : <Empty text="Er zijn geen operationele meldingen gelogd." />}</div>
  </section>;
}

function Capacity({ capacity, token, run }: { capacity: CapacitySnapshot[]; token: string; run: (action: () => Promise<unknown>, message: string) => Promise<void> }) {
  return <section><div className="operations-section-title"><div><span className="eyebrow">Begrensde snapshots</span><h2>Capaciteitsgeschiedenis en betrouwbaarheid</h2></div><button disabled={!token} onClick={() => run(() => api.collectCapacity(token), "Er is een capaciteitssnapshot verzameld uit bestaande telemetrie.")}><ServerCog size={15} />Snapshot verzamelen</button></div><CapacityTrends capacity={capacity} /><NodeCapacity capacity={capacity} /></section>;
}
function NodeCapacity({ capacity }: { capacity: CapacitySnapshot[] }) { const latest = latestPerNode(capacity); return <div className="operations-grid">{latest.length ? latest.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">Rekennode · {item.availability}</span><span className={`status-chip ${stateClass(item.availability)}`}>{formatDecimal(item.freshness_seconds, 1)}s oud</span></div><h3>{item.node_name}</h3><dl><dt>Beschikbaar systeemgeheugen (RAM)</dt><dd>{bytes(item.system_ram_available_bytes)}</dd><dt>Vrije opslag</dt><dd>{bytes(item.storage_free_bytes)}</dd><dt>Waargenomen</dt><dd>{date(item.observed_at)}</dd></dl></article>) : <Empty text="Er zijn geen capaciteitssnapshots; de huidige hardwarestatus wordt niet voorgesteld als historisch vertrouwen." />}</div>; }
function GpuCapacity({ capacity }: { capacity: CapacitySnapshot[] }) { const rows = latestPerNode(capacity).filter((item) => item.accelerator_id); return <div className="operations-grid">{rows.length ? rows.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">GPU · {item.pressure_state}</span><span className={`status-chip ${stateClass(item.availability)}`}>{item.availability}</span></div><h3>{item.node_name}</h3><dl><dt>Waargenomen gebruik</dt><dd>{bytes(item.gpu_observed_bytes)}</dd><dt>Beheerd resident</dt><dd>{bytes(item.gpu_managed_resident_bytes)}</dd><dt>Extern gebruik</dt><dd>{bytes(item.gpu_external_bytes)}</dd><dt>Gereserveerd / reserve</dt><dd>{bytes(item.gpu_leased_bytes)} / {bytes(item.gpu_reserve_bytes)}</dd><dt>Plaatsbaar</dt><dd>{bytes(item.gpu_schedulable_bytes)}</dd></dl></article>) : <Empty text="Er is geen bewijs van acceleratorcapaciteit beschikbaar." />}</div>; }
function latestPerNode(rows: CapacitySnapshot[]): CapacitySnapshot[] { const seen = new Set<string>(); return [...rows].sort((a, b) => b.observed_at.localeCompare(a.observed_at)).filter((item) => { const key = `${item.node_id}:${item.accelerator_id ?? "host"}`; if (seen.has(key)) return false; seen.add(key); return true; }); }
function CapacityTrends({ capacity }: { capacity: CapacitySnapshot[] }) {
  const groups = useMemo(() => { const result = new Map<string, CapacitySnapshot[]>(); for (const item of capacity) { const values = result.get(item.node_id) ?? []; values.push(item); result.set(item.node_id, values); } return [...result.values()].map((values) => values.sort((a, b) => a.observed_at.localeCompare(b.observed_at))); }, [capacity]);
  if (!groups.length || groups.every((items) => items.length < 3)) return <div className="state-card"><Clock3 size={18} />ONVOLDOENDE GEGEVENS · minstens drie opgeslagen samples zijn nodig voor een trendgrafiek.</div>;
  return <div className="operations-grid capacity-trends">{groups.map((items) => items.length < 3 ? <article className="panel" key={items[0].node_id}><span className="eyebrow">{items[0].node_name}</span><p>ONVOLDOENDE GEGEVENS · {items.length} opgeslagen sample{items.length === 1 ? "" : "s"}.</p></article> : <TrendChart key={items[0].node_id} items={items} />)}</div>;
}
function TrendChart({ items }: { items: CapacitySnapshot[] }) {
  const values = items.map((item) => item.gpu_schedulable_bytes ?? 0); const max = Math.max(...values, 1); const width = 320; const height = 90;
  const points = values.map((value, index) => `${(index / Math.max(1, values.length - 1)) * width},${height - (value / max) * height}`).join(" ");
  return <article className="panel operation-card"><div><span className="eyebrow">Opgeslagen GPU-ruimte</span><span className="status-chip">{items.length} samples</span></div><h3>{items[0].node_name}</h3><svg className="capacity-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Trend van plaatsbare GPU-capaciteit voor ${items[0].node_name}`}><polyline points={points} /></svg><small>{date(items[0].observed_at)} → {date(items.at(-1)?.observed_at)}</small></article>;
}

function Incidents({ incidents, haveMore, loadingMore, onLoadMore }: { incidents: OperationalIncident[]; haveMore: boolean; loadingMore: boolean; onLoadMore: () => void }) {
  return <><div className="operations-grid">{incidents.length ? incidents.map((item) => <article className="panel operation-card" key={item.id}><div><span className="eyebrow">{item.correlation}</span><span className={`status-chip ${stateClass(item.state)}`}>{item.state}</span></div><h3>{item.title}</h3><p>{item.root_subject_type} · {item.root_subject_ref}</p><small>{date(item.first_seen_at)} → {date(item.resolved_at)}</small></article>) : <Empty text="Er zijn geen gecorreleerde incidenten." />}</div>
    {haveMore ? <div className="operations-section-title"><p>De nieuwste {incidents.length} incidenten worden getoond.</p><button disabled={loadingMore} onClick={onLoadMore}><RefreshCw size={15} className={loadingMore ? "spin" : ""} />{loadingMore ? "Incidenten laden…" : "Oudere incidenten laden"}</button></div> : null}
  </>;
}
function HistoryView({ alerts, evaluations }: { alerts: OperationalAlert[]; evaluations: SLOEvaluation[] }) { const entries = [...alerts.map((item) => ({ at: item.last_seen_at, title: `${item.alert_type} · ${item.state}`, detail: item.summary })), ...evaluations.map((item) => ({ at: item.observed_at, title: `${item.policy_key} · ${item.state}`, detail: `${item.sample_count} geldige samples` }))].sort((a, b) => b.at.localeCompare(a.at)); return <div className="operations-timeline">{entries.length ? entries.map((item, index) => <article className="panel" key={`${item.at}-${index}`}><History size={16} /><div><strong>{item.title}</strong><p>{item.detail}</p><small>{date(item.at)}</small></div></article>) : <Empty text="Er is nog geen operationele geschiedenis." />}</div>; }
function HealthCards({ title, values, emptyText }: { title: string; values: Record<string, unknown>[]; emptyText: string }) {
  return <section><span className="eyebrow">{title}</span>{values.length ? values.map((item, index) => {
    const subject = String(item.capability ?? item.project ?? item.key ?? "Operationeel onderwerp");
    const facts = Object.entries(item).filter(([key]) => !["capability", "project", "key"].includes(key)).slice(0, 6);
    return <article className="panel operation-card" key={`${subject}-${index}`}><h3>{subject}</h3><dl>{facts.map(([key, value]) => <Fragment key={key}><dt>{key.replaceAll("_", " ")}</dt><dd>{value && typeof value === "object" ? JSON.stringify(value) : String(value ?? "onbekend")}</dd></Fragment>)}</dl><details><summary>Ruw bewijs</summary><pre>{JSON.stringify(item, null, 2)}</pre></details></article>;
  }) : <Empty text={emptyText} />}</section>;
}
function Empty({ text }: { text: string }) { return <div className="state-card"><Clock3 size={18} />{text}</div>; }
