import { useEffect, useRef, useState, type FormEvent } from "react";
import { Bell, CheckCircle2, ChevronRight, RefreshCw, Settings2 } from "lucide-react";
import { api, operatorCredentialReference, operatorSessionDeadline, operatorSessionVersion } from "../lib/api";
import type { ModelRevision, ModelSummary, ModelUpdateMonitor, ModelUpdateNotice, ModelUpdateWatch } from "../types";
import { formatDateTime } from "../lib/format";
import { userErrorMessage } from "../lib/user-language";

const date = (value: string | null) => value ? formatDateTime(value) : "Nog niet gecontroleerd";

export function ModelUpdatesPanel({ models, onReviewCandidate }: { models: ModelSummary[]; onReviewCandidate?: (notice: ModelUpdateNotice) => void }) {
  const [watches, setWatches] = useState<ModelUpdateWatch[]>([]);
  const [notices, setNotices] = useState<ModelUpdateNotice[]>([]);
  const [monitor, setMonitor] = useState<ModelUpdateMonitor | null>(null);
  const [editing, setEditing] = useState<ModelUpdateWatch | null>(null);
  const [trackingRevisions, setTrackingRevisions] = useState<ModelRevision[]>([]);
  const [trackingBaseline, setTrackingBaseline] = useState("");
  const [trackingReason, setTrackingReason] = useState("");
  const [trackingLoading, setTrackingLoading] = useState(false);
  const editGeneration = useRef(0);
  const [moreWatches, setMoreWatches] = useState(false);
  const [moreNotices, setMoreNotices] = useState(false);
  const [watchOffset, setWatchOffset] = useState(100);
  const [noticeOffset, setNoticeOffset] = useState(100);
  const [role, setRole] = useState<string | null>(null);
  const [modelId, setModelId] = useState("");
  const [revisions, setRevisions] = useState<ModelRevision[]>([]);
  const [baselineId, setBaselineId] = useState("");
  const [upstreamRef, setUpstreamRef] = useState("main");
  const [loadingRevisions, setLoadingRevisions] = useState(false);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const alive = useRef(false);
  const session = useRef(operatorSessionVersion());
  const selection = useRef(0);
  const inFlight = useRef(false);
  const current = () => alive.current && session.current === operatorSessionVersion();
  const canWrite = role === "operator" || role === "admin";
  const baseline = revisions.find((revision) => revision.id === baselineId && revision.model_id === modelId);
  // Names come from the loaded list; a model outside it is looked up once, never shown as a raw id.
  const [extraNames, setExtraNames] = useState<Record<string, string | null>>({});
  const modelName = (id: string) => models.find((model) => model.id === id)?.display_name ?? extraNames[id] ?? "Onbekend model";
  useEffect(() => {
    const missing = [...new Set([...notices.map((notice) => notice.model_id), ...watches.map((watch) => watch.model_id)])]
      .filter((id) => !models.some((model) => model.id === id) && !(id in extraNames));
    if (!missing.length) return;
    let cancelled = false;
    setExtraNames((previous) => ({ ...previous, ...Object.fromEntries(missing.map((id) => [id, null])) }));
    void Promise.all(missing.map((id) => api.model(id).then((model) => [id, model.display_name] as const, () => [id, null] as const)))
      .then((entries) => { if (!cancelled) setExtraNames((previous) => ({ ...previous, ...Object.fromEntries(entries) })); });
    return () => { cancelled = true; };
  }, [notices, watches, models, extraNames]);

  useEffect(() => {
    alive.current = true;
    session.current = operatorSessionVersion();
    let cancelled = false;
    void Promise.all([
      api.verifyOperatorCredential(operatorCredentialReference()),
      api.modelUpdateWatches(), api.modelUpdateNotices(), api.modelUpdateMonitor().catch(() => null),
    ]).then(([identity, nextWatches, nextNotices, nextMonitor]) => {
      if (!cancelled && current()) {
        setRole(identity.role); setWatches(nextWatches); setNotices(nextNotices);
        setMoreWatches(nextWatches.length === 100); setMoreNotices(nextNotices.length === 100);
        setWatchOffset(100); setNoticeOffset(100); setMonitor(nextMonitor);
      }
    }).catch((cause: unknown) => {
      if (!cancelled && current()) setError(userErrorMessage(cause, "Updates konden niet geladen worden."));
    }).finally(() => { if (!cancelled && current()) setLoading(false); });
    return () => { cancelled = true; alive.current = false; selection.current += 1; };
  }, []);

  async function editWatch(watch: ModelUpdateWatch) {
    if (!current() || !canWrite || inFlight.current) return;
    const generation = ++editGeneration.current;
    setEditing(watch); setTrackingRevisions([]); setTrackingBaseline(""); setTrackingReason("");
    setTrackingLoading(true); setError(null); setMessage(null);
    try {
      const page = await api.revisions(watch.model_id);
      if (current() && editGeneration.current === generation) setTrackingRevisions(page.items.filter((revision) => revision.model_id === watch.model_id));
    } catch (cause) {
      if (current() && editGeneration.current === generation) setError(cause instanceof Error ? cause.message : "Modelversies konden niet geladen worden.");
    } finally { if (current() && editGeneration.current === generation) setTrackingLoading(false); }
  }

  function changeTracking(changeBaseline: boolean) {
    if (!editing || !trackingReason.trim()) return;
    const nextRevision = trackingRevisions.find((revision) => revision.id === trackingBaseline && revision.model_id === editing.model_id);
    if (changeBaseline && (!nextRevision || nextRevision.id === editing.baseline_revision_id)) return;
    const watch = editing;
    const body = { expected_version: watch.version, expected_baseline_revision_id: watch.baseline_revision_id,
      baseline_revision_id: changeBaseline ? nextRevision!.id : watch.baseline_revision_id,
      enabled: changeBaseline ? watch.enabled : !watch.enabled, reason: trackingReason.trim() };
    void run(async () => {
      await api.changeModelUpdateWatch(watch.id, body);
      if (current()) { editGeneration.current += 1; setEditing(null); }
      return changeBaseline ? "Vergelijkingspunt aangepast. Het actieve model is niet gewijzigd."
        : body.enabled ? "Updatecontrole opnieuw ingeschakeld." : "Updatecontrole gepauzeerd.";
    });
  }

  async function refreshInbox() {
    if (!current() || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setMessage(null);
    editGeneration.current += 1; setEditing(null);
    try {
      const [nextWatches, nextNotices, nextMonitor] = await Promise.all([
        api.modelUpdateWatches(), api.modelUpdateNotices(), api.modelUpdateMonitor().catch(() => null),
      ]);
      if (current()) {
        setWatches(nextWatches); setNotices(nextNotices); setMonitor(nextMonitor);
        setWatchOffset(100); setNoticeOffset(100);
        setMoreWatches(nextWatches.length === 100); setMoreNotices(nextNotices.length === 100);
      }
    } catch (cause) { if (current()) setError(cause instanceof Error ? cause.message : "Updates vernieuwen is mislukt."); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }

  async function chooseModel(id: string) {
    const version = ++selection.current;
    setModelId(id); setRevisions([]); setBaselineId(""); setError(null); setMessage(null);
    setLoadingRevisions(Boolean(id));
    if (!id) return;
    try {
      const page = await api.revisions(id);
      if (current() && version === selection.current) setRevisions(page.items.filter((revision) => revision.model_id === id));
    } catch (cause) {
      if (current() && version === selection.current) setError(cause instanceof Error ? cause.message : "Modelversies konden niet geladen worden.");
    } finally { if (current() && version === selection.current) setLoadingRevisions(false); }
  }

  async function run(action: () => Promise<string>) {
    if (!current() || !canWrite || Date.now() >= operatorSessionDeadline() || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null); setMessage(null);
    try {
      const result = await action();
      if (!current()) return;
      const [nextWatches, nextNotices] = await Promise.all([api.modelUpdateWatches(), api.modelUpdateNotices()]);
      if (current()) {
        setWatches(nextWatches); setNotices(nextNotices); setMessage(result);
        setMoreWatches(nextWatches.length === 100); setMoreNotices(nextNotices.length === 100);
        setWatchOffset(100); setNoticeOffset(100);
      }
    } catch (cause) { if (current()) setError(cause instanceof Error ? cause.message : "Updatebewerking is mislukt."); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }

  async function loadMore(kind: "watches" | "notices") {
    if (!current() || inFlight.current) return;
    inFlight.current = true; setBusy(true); setError(null);
    try {
      if (kind === "watches") {
        const next = await api.modelUpdateWatches(watchOffset);
        if (current()) {
          setWatches((previous) => [...previous, ...next.filter((item) => !previous.some((old) => old.id === item.id))]);
          setMoreWatches(next.length === 100 && watchOffset < 10000); setWatchOffset(watchOffset + 100);
        }
      } else {
        const next = await api.modelUpdateNotices(noticeOffset);
        if (current()) {
          setNotices((previous) => [...previous, ...next.filter((item) => !previous.some((old) => old.id === item.id))]);
          setMoreNotices(next.length === 100 && noticeOffset < 10000); setNoticeOffset(noticeOffset + 100);
        }
      }
    } catch (cause) { if (current()) setError(cause instanceof Error ? cause.message : "Meer updates konden niet geladen worden."); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }

  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!baseline || !upstreamRef.trim() || !models.some((model) => model.id === modelId && model.source_type === "huggingface")) return;
    const body = { model_id: modelId, upstream_ref: upstreamRef.trim(), baseline_revision_id: baseline.id };
    void run(async () => { await api.createModelUpdateWatch(body); return "Updatecontrole opgeslagen."; });
  }

  const newNotices = notices.filter((notice) => notice.status === "new");
  const enabledWatches = watches.filter((watch) => watch.enabled);

  return <section className="panel model-update-inbox simple-update-inbox" aria-labelledby="model-updates-title">
    <div className="panel-header"><div><h2 id="model-updates-title" className="visually-hidden">Modelupdates</h2><p>ModelForge kan controleren of er voor je gekozen modellen een andere upstream-versie beschikbaar is. Een gevonden versie wordt <strong>nooit automatisch gedownload of actief gemaakt</strong>.</p></div><button className="icon-action" disabled={loading || busy} onClick={() => void refreshInbox()} aria-label="Updates vernieuwen"><RefreshCw size={16} className={busy ? "spin" : ""} /></button></div>
    <div className="update-inbox-summary">
      <div><Bell size={18} /><span><strong>{newNotices.length}</strong><small>nieuwe update{newNotices.length === 1 ? "" : "s"}</small></span></div>
      <div><CheckCircle2 size={18} /><span><strong>{enabledWatches.length}</strong><small>model{enabledWatches.length === 1 ? "" : "len"} gevolgd</small></span></div>
      <div><RefreshCw size={18} /><span><strong>{monitor?.enabled ? "Automatisch" : "Handmatig"}</strong><small>{monitor?.enabled ? `ongeveer elke ${Math.max(1, monitor.check_interval_seconds / 3600)} uur` : "controle wanneer jij dat vraagt"}</small></span></div>
    </div>

    {loading ? <div className="list-skeleton" role="status" aria-label="Updates laden">{[0, 1].map((item) => <span key={item} aria-hidden="true" />)}</div> : null}
    {error ? <div className="error-banner" role="alert"><strong>Updates niet geladen</strong><span>{error}</span><button onClick={() => void refreshInbox()}>Opnieuw proberen</button></div> : null}
    {message ? <p className="simple-success" role="status">{message}</p> : null}

    <div className="simple-update-list">
      {!loading && !error && !newNotices.length ? <div className="simple-empty"><CheckCircle2 size={20} /><div><strong>Geen nieuwe modelupdates</strong><p>Er staat momenteel niets klaar om te bekijken.</p></div></div> : null}
      {notices.map((notice) => <article key={notice.id} className={`simple-update-card ${notice.status === "new" ? "new" : "dismissed"}`} aria-label={`Modelupdate ${modelName(notice.model_id)}`}>
        <div><span className="eyebrow">{notice.status === "new" ? "Nieuwe versie gevonden" : "Afgehandeld"}</span><h3>{modelName(notice.model_id)}</h3><p>Gevonden op {date(notice.discovered_at)}. Dit zegt alleen dat de bron gewijzigd is; kwaliteit en geschiktheid moeten nog getest worden.</p></div>
        <div className="onboarding-actions">{onReviewCandidate ? <button className="standalone-action" disabled={busy} onClick={() => { if (current()) onReviewCandidate(notice); }}>Update bekijken <ChevronRight size={14} /></button> : null}{notice.status === "new" ? <button className="secondary-action" disabled={!canWrite || busy} onClick={() => void run(async () => { await api.dismissModelUpdateNotice(notice.id); return "Update uit de inbox verwijderd. Het actieve model is ongewijzigd."; })}>Niet tonen</button> : null}</div>
        <details className="technical-details"><summary>Technische versiegegevens</summary><dl className="simple-tech-grid"><div><dt>Huidig vergelijkingspunt</dt><dd><code>{notice.baseline_commit_sha}</code></dd></div><div><dt>Gevonden versie</dt><dd><code>{notice.candidate_commit_sha}</code></dd></div><div><dt>Modelversierecord</dt><dd><code>{notice.candidate_revision_id}</code></dd></div></dl></details>
      </article>)}
      {moreNotices ? <button className="secondary-action" disabled={busy} onClick={() => void loadMore("notices")}>Meer updates laden</button> : null}
    </div>

    <details className="user-action-disclosure technical-disclosure">
      <summary><span><Settings2 size={18} /><strong>Updatecontrole beheren</strong><small>Kies welke modellen gevolgd worden en welk exact vergelijkingspunt wordt gebruikt.</small></span><ChevronRight size={17} /></summary>
      <div className="disclosure-content technical-settings">
        {!loading && !canWrite ? <p>Je hebt operator- of beheerderstoegang nodig om updatecontrole te wijzigen.</p> : null}
        <form onSubmit={create}><fieldset disabled={!canWrite || busy || loading}><legend>Model volgen</legend>
          <label>Model<select value={modelId} onChange={(event) => void chooseModel(event.target.value)} required><option value="">Kies een model</option>{models.filter((model) => model.source_type === "huggingface").map((model) => <option key={model.id} value={model.id}>{model.display_name} · updatecontrole</option>)}</select></label>
          <label>Huidige vergelijkingsversie<select value={baselineId} onChange={(event) => setBaselineId(event.target.value)} disabled={!modelId || loadingRevisions} required><option value="">{loadingRevisions ? "Versies laden…" : "Kies een exacte versie"}</option>{revisions.map((revision) => <option key={revision.id} value={revision.id}>{revision.upstream_revision} · {revision.resolved_commit_sha}</option>)}</select></label>
          {modelId && !loadingRevisions && !revisions.length ? <p>Controleer eerst de bron van dit model zodat ModelForge een exacte versie kan vastleggen.</p> : null}
          <label>Upstream branch/tag om te controleren<input value={upstreamRef} onChange={(event) => setUpstreamRef(event.target.value)} required maxLength={255} /></label>
          <button disabled={!baseline || !upstreamRef.trim() || busy}>Updatecontrole opslaan</button>
        </fieldset></form>

        <h3>Gevolgde modellen</h3>
        {!loading && !watches.length ? <p>Nog geen modellen ingesteld voor updatecontrole.</p> : null}
        {watches.map((watch) => <article key={watch.id} aria-label={`Updatecontrole ${modelName(watch.model_id)} ${watch.upstream_ref}`}>
          <h4>{modelName(watch.model_id)}</h4><p>{watch.enabled ? "Controle actief" : "Controle gepauzeerd"} · laatst gecontroleerd {date(watch.last_checked_at)}</p>
          {watch.last_error_code ? <p role="status">Laatste controle mislukte: {watch.last_error_code}</p> : null}
          <button disabled={!canWrite || busy || !watch.enabled} onClick={() => void run(async () => { const result = await api.checkModelUpdateWatch(watch.id); return result.last_error_code ? "Controle mislukt. Bekijk de fout en probeer later opnieuw." : "Updatecontrole voltooid."; })}>Nu controleren</button>
          <button disabled={!canWrite || busy} onClick={() => void editWatch(watch)}>Instellingen wijzigen</button>
          {editing?.id === watch.id ? <fieldset disabled={!canWrite || busy}><legend>Updatecontrole wijzigen</legend><p>De actieve modelroute wordt hiermee niet gewijzigd.</p><label>Reden voor wijziging<input value={trackingReason} onChange={(event) => setTrackingReason(event.target.value)} maxLength={500} required /></label><button disabled={!trackingReason.trim()} onClick={() => changeTracking(false)}>{editing.enabled ? "Controle pauzeren" : "Controle hervatten"}</button><label>Nieuw vergelijkingspunt<select value={trackingBaseline} disabled={trackingLoading} onChange={(event) => setTrackingBaseline(event.target.value)}><option value="">{trackingLoading ? "Versies laden…" : "Kies expliciet een exacte versie"}</option>{trackingRevisions.map((revision) => <option key={revision.id} value={revision.id}>{revision.upstream_revision} · {revision.resolved_commit_sha}</option>)}</select></label><button disabled={trackingLoading || !trackingReason.trim() || !trackingBaseline || trackingBaseline === editing.baseline_revision_id} onClick={() => changeTracking(true)}>Vergelijkingspunt aanpassen</button><button onClick={() => { editGeneration.current += 1; setEditing(null); }}>Annuleren</button></fieldset> : null}
          <details className="technical-details"><summary>Technische identiteit van de controle</summary><p>Upstream-ref: <code>{watch.upstream_ref}</code> · controleversie {watch.version}</p><p>Vergelijkingspunt: <code>{watch.baseline_commit_sha}</code></p></details>
        </article>)}
        {moreWatches ? <button disabled={busy} onClick={() => void loadMore("watches")}>Meer gevolgde modellen laden</button> : null}
      </div>
    </details>
  </section>;
}
