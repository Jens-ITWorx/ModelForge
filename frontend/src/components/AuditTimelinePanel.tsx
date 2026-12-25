import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { api } from "../lib/api";
import type { AuditTimelineEvent, AuditTimelineQuery } from "../types";
import { formatDateTime } from "../lib/format";

const PAGE_SIZE = 50;
const MAX_TIME_RANGE_MS = 366 * 24 * 60 * 60 * 1000;
const emptyQuery: AuditTimelineQuery = { limit: PAGE_SIZE };

interface Filters {
  principal: string; action: string; resource: string; outcome: string;
  occurred_after: string; occurred_before: string; correlation_id: string;
}

const emptyFilters: Filters = {
  principal: "", action: "", resource: "", outcome: "",
  occurred_after: "", occurred_before: "", correlation_id: "",
};

function toQuery(filters: Filters): { query?: AuditTimelineQuery; error?: string } {
  const query: AuditTimelineQuery = { limit: PAGE_SIZE };
  for (const key of ["principal", "action", "resource", "outcome", "correlation_id"] as const) {
    const value = filters[key].trim();
    if (value) query[key] = value;
  }

  const after = filters.occurred_after;
  const before = filters.occurred_before;
  if (Boolean(after) !== Boolean(before)) return { error: "Geef beide tijdsgrenzen op om de audit-tijdlijn te doorzoeken." };
  if (after && before) {
    const afterMs = new Date(after).getTime();
    const beforeMs = new Date(before).getTime();
    if (!Number.isFinite(afterMs) || !Number.isFinite(beforeMs)) return { error: "Geef geldige tijdsgrenzen op." };
    if (afterMs >= beforeMs) return { error: "De starttijd moet vóór de eindtijd liggen." };
    if (beforeMs - afterMs > MAX_TIME_RANGE_MS) return { error: "Het tijdsbereik mag niet meer dan 366 dagen bedragen." };
    query.occurred_after = new Date(afterMs).toISOString();
    query.occurred_before = new Date(beforeMs).toISOString();
  }
  return { query };
}

function mergeEvents(previous: AuditTimelineEvent[], incoming: AuditTimelineEvent[]): AuditTimelineEvent[] {
  const seen = new Set(previous.map((event) => event.id));
  return [...previous, ...incoming.filter((event) => !seen.has(event.id))];
}

export function AuditTimelinePanel({ token }: { token: string }) {
  const [access, setAccess] = useState<"checking" | "admin" | "denied" | "missing">("checking");
  const [filters, setFilters] = useState<Filters>(emptyFilters);
  const [query, setQuery] = useState<AuditTimelineQuery>(emptyQuery);
  const [events, setEvents] = useState<AuditTimelineEvent[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [validationError, setValidationError] = useState<string | null>(null);
  const requestGeneration = useRef(0);
  const retryRequest = useRef<{ query: AuditTimelineQuery; cursor: string | undefined; append: boolean }>({ query: emptyQuery, cursor: undefined, append: false });

  const load = useCallback(async (requestedQuery: AuditTimelineQuery, cursor: string | undefined, append: boolean, verifyRole: boolean) => {
    retryRequest.current = { query: requestedQuery, cursor, append };
    const generation = ++requestGeneration.current;
    if (!token) {
      setAccess("missing");
      setLoading(false);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      if (verifyRole) {
        const identity = await api.verifyOperatorCredential(token);
        if (generation !== requestGeneration.current) return;
        if (identity.role !== "admin") {
          setAccess("denied");
          setEvents([]);
          setNextCursor(null);
          return;
        }
        setAccess("admin");
      }
      const result = await api.auditTimeline({ ...requestedQuery, ...(cursor ? { cursor } : {}) }, token);
      if (generation !== requestGeneration.current) return;
      setEvents((previous) => append ? mergeEvents(previous, result.events) : result.events);
      setNextCursor(result.next_cursor);
    } catch {
      if (generation === requestGeneration.current) setError("Auditgebeurtenissen konden niet worden geladen.");
    } finally {
      if (generation === requestGeneration.current) setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    setEvents([]);
    setNextCursor(null);
    setError(null);
    setValidationError(null);
    setQuery(emptyQuery);
    setFilters(emptyFilters);
    setAccess(token ? "checking" : "missing");
    void load(emptyQuery, undefined, false, true);
    return () => { requestGeneration.current += 1; };
  }, [load, token]);

  function updateFilter(key: keyof Filters, value: string): void {
    setFilters((previous) => ({ ...previous, [key]: value }));
  }

  function search(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    const result = toQuery(filters);
    setValidationError(result.error ?? null);
    if (!result.query) return;
    setQuery(result.query);
    setEvents([]);
    setNextCursor(null);
    void load(result.query, undefined, false, false);
  }

  return <section className="operations-stack" aria-labelledby="audit-timeline-title">
    <div className="operations-section-title">
      <div><span className="eyebrow">Beheerder · alleen-lezen</span><h2 id="audit-timeline-title">Audit-tijdlijn</h2></div>
    </div>
    {error ? <div className="error-banner" role="alert"><span>{error}</span><button type="button" onClick={() => { const request = retryRequest.current; void load(request.query, request.cursor, request.append, true); }}>Opnieuw proberen</button></div> : null}
    {access === "checking" && loading ? <p role="status">Auditgebeurtenissen laden…</p> : null}
    {access === "missing" ? <div className="state-card">Een beheerderssessie is vereist om auditgebeurtenissen te bekijken.</div> : null}
    {access === "denied" ? <div className="state-card">Beheerderstoegang is vereist om auditgebeurtenissen te bekijken.</div> : null}

    {access === "admin" ? <>
      <form className="panel operations-grid" onSubmit={search} aria-label="Filters voor de audit-tijdlijn">
        <label>Uitvoerder<input type="search" value={filters.principal} maxLength={255} onChange={(event) => updateFilter("principal", event.target.value)} /></label>
        <label>Actie<input type="search" value={filters.action} maxLength={128} onChange={(event) => updateFilter("action", event.target.value)} /></label>
        <label>Resource<input type="search" value={filters.resource} maxLength={128} onChange={(event) => updateFilter("resource", event.target.value)} /></label>
        <label>Resultaat<input type="search" value={filters.outcome} maxLength={32} onChange={(event) => updateFilter("outcome", event.target.value)} /></label>
        <label>Opgetreden na<input type="datetime-local" value={filters.occurred_after} onChange={(event) => updateFilter("occurred_after", event.target.value)} /></label>
        <label>Opgetreden vóór<input type="datetime-local" value={filters.occurred_before} onChange={(event) => updateFilter("occurred_before", event.target.value)} /></label>
        <label>Correlatie-ID<input type="search" value={filters.correlation_id} maxLength={64} onChange={(event) => updateFilter("correlation_id", event.target.value)} /></label>
        <button type="submit" disabled={loading}>Audit-tijdlijn doorzoeken</button>
      </form>
      {validationError ? <p role="alert">{validationError}</p> : null}
      {loading ? <p role="status">Auditgebeurtenissen laden…</p> : null}
      {!loading && !error && events.length === 0 ? <div className="state-card">Geen auditgebeurtenissen komen overeen met deze filters.</div> : null}
      {events.length > 0 ? <div className="panel operations-table-wrap">
        <table>
          <caption>Auditgebeurtenissen</caption>
          <thead><tr><th scope="col">Tijdstip</th><th scope="col">Uitvoerder</th><th scope="col">Actie</th><th scope="col">Resource</th><th scope="col">Resultaat</th><th scope="col">Correlatie-ID</th></tr></thead>
          <tbody>{events.map((item) => <tr key={item.id}>
            <td><time dateTime={item.occurred_at}>{formatDateTime(item.occurred_at)}</time></td>
            <td>{item.actor_type} · {item.actor_id}</td>
            <td>{item.action}</td>
            <td>{item.resource_type ?? "—"}{item.resource_id ? ` · ${item.resource_id}` : ""}</td>
            <td>{item.outcome}</td>
            <td>{item.correlation_id ?? "—"}</td>
          </tr>)}</tbody>
        </table>
      </div> : null}
      {nextCursor && !loading ? <button type="button" onClick={() => void load(query, nextCursor, true, false)}>Volgende pagina laden</button> : null}
    </> : null}
  </section>;
}
