import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { AlertTriangle, CheckCircle2, ChevronRight, Cpu, KeyRound, RefreshCw, Settings2, Sparkles } from "lucide-react";
import { api, operatorCredentialReference } from "../lib/api";
import { blockerLabel, capabilityLabel, capabilityPurpose, environmentLabel, shortIdentity, stateLabel } from "../lib/user-language";
import type { CredentialHistory, ProjectWorkspaceData, ServiceClientCreated } from "../types";
import { SafetyDialog } from "./SafetyDialog";
import { SelectedModelComparisonsPanel } from "./SelectedModelComparisonsPanel";
import { projectSnippets, sampleRequest } from "../lib/project-integration";
import { formatDateTime } from "../lib/format";

type Role = "viewer" | "operator" | "admin";
type ServingModel = {
  deployment_id: string; artifact_set_id: string; model_id: string; model_key: string;
  display_name: string; upstream_source: string; revision_id: string; upstream_revision: string;
  resolved_commit_sha: string; runtime_profile_id: string; compute_node_id: string;
  channel: string; production: boolean; artifact_availability: string;
};
type Requirement = ProjectWorkspaceData["requirements"][number] & { serving_model?: ServingModel | null };

const date = (value?: string | null) => value ? formatDateTime(value) : "Niet gecontroleerd";
const expiry = (days: number) => new Date(Date.now() + days * 86400_000).toISOString();

export function ProjectsWorkspace({ role }: { role: Role }) {
  const [projects, setProjects] = useState<ProjectWorkspaceData[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);
  const mounted = useRef(true);

  const load = useCallback(async () => {
    const next = await api.projectWorkspace();
    if (mounted.current) setProjects(next);
  }, []);

  useEffect(() => {
    mounted.current = true;
    void load().catch((reason: Error) => { if (mounted.current) setError(reason.message); })
      .finally(() => { if (mounted.current) setLoading(false); });
    return () => { mounted.current = false; };
  }, [load]);

  const project = projects.find((item) => item.key === selected) ?? projects[0];

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true); setError(null);
    try {
      const result = await api.createProject({
        key: data.get("key"), name: data.get("name"), description: data.get("description"),
        owner: data.get("owner"), environment: data.get("environment"),
        labels: String(data.get("labels") ?? "").split(",").map((item) => item.trim()).filter(Boolean),
      });
      await load();
      if (mounted.current) { setSelected(result.key); setCreating(false); }
    } catch (reason) { if (mounted.current) setError((reason as Error).message); }
    finally { if (mounted.current) setBusy(false); }
  }

  return <div className="projects-workspace simple-workspace">
    <section className="simple-intro">
      <div><span className="eyebrow">Projecten</span><h2>Welke modellen gebruikt elk project?</h2><p>Kies een project. Je ziet eerst alleen de modellen, hun functie en eventuele problemen. Technische instellingen blijven uit beeld tot je ze zelf opent.</p></div>
      <div className="onboarding-actions">
        <button className="secondary-action" disabled={busy || loading} onClick={() => { setError(null); void load().catch((reason: Error) => setError(reason.message)); }}><RefreshCw size={15} />Vernieuwen</button>
        {role !== "viewer" ? <button className="standalone-action" disabled={busy} onClick={() => setCreating(!creating)}>{creating ? "Annuleren" : "Project toevoegen"}</button> : null}
      </div>
    </section>

    {error ? <p className="error-banner" role="alert">{error}</p> : null}
    {creating ? <form onSubmit={(event) => void create(event)} className="panel onboarding-form simple-form">
      <fieldset disabled={busy}><legend>Nieuw project</legend>
        <label>Technische projectcode<input name="key" required pattern="[a-z][a-z0-9-]*" maxLength={128} placeholder="mijn-project" /></label>
        <label>Naam<input name="name" required maxLength={255} /></label>
        <label>Beschrijving<textarea name="description" required maxLength={2000} /></label>
        <label>Beheerder<input name="owner" required maxLength={128} /></label>
        <label>Omgeving<select name="environment" defaultValue="lab"><option value="lab">Test</option><option value="evaluation">Evaluatie</option><option value="shadow">Meedraaiende test</option><option value="production">Productie</option></select></label>
        <details><summary>Optioneel: labels</summary><label>Labels, gescheiden door komma's<input name="labels" maxLength={1000} /></label></details>
        <button className="standalone-action" type="submit">{busy ? "Project wordt toegevoegd…" : "Project toevoegen"}</button>
      </fieldset>
    </form> : null}

    {loading ? <div className="state-card"><span className="state-spinner" />Projecten laden…</div> : projects.length ? <section className="project-picker" aria-label="Project kiezen">
      {projects.map((item) => {
        const requirements = item.requirements as Requirement[];
        const attention = requirements.reduce((sum, requirement) => sum + requirement.blockers.length, 0);
        const models = new Set(requirements.map((requirement) => requirement.serving_model?.model_id).filter(Boolean)).size;
        return <button key={item.id} className={project?.id === item.id ? "project-choice selected" : "project-choice"} onClick={() => setSelected(item.key)} aria-pressed={project?.id === item.id}>
          <span><strong>{item.name}</strong><small>{environmentLabel(item.environment)} · {models} model{models === 1 ? "" : "len"}</small></span>
          <span className={`simple-status ${attention ? "warning" : "healthy"}`}>{attention ? `${attention} aandachtspunt${attention === 1 ? "" : "en"}` : "Alles in orde"}</span>
          <ChevronRight size={16} />
        </button>;
      })}
    </section> : <div className="state-card">Nog geen projecten. Voeg eerst een project toe.</div>}

    {project ? <ProjectDetail key={`${project.id}-${role}`} project={project} role={role} onChanged={load} /> : null}
  </div>;
}

function ProjectModelOverview({ project }: { project: ProjectWorkspaceData }) {
  const requirements = project.requirements as Requirement[];
  if (!requirements.length) return <div className="simple-empty"><AlertTriangle size={20} /><div><strong>Dit project gebruikt nog geen AI-taak</strong><p>Open “Technische koppeling” om de eerste taak toe te voegen.</p></div></div>;

  return <section className="simple-model-stack" aria-label="Modellen die dit project bedienen">
    {requirements.map((item) => {
      const serving = item.serving_model;
      const ready = item.state === "ready" && !item.blockers.length;
      return <article className={`simple-model-card ${ready ? "healthy" : "warning"}`} key={item.id}>
        <div className="simple-model-icon">{ready ? <CheckCircle2 size={20} /> : <Cpu size={20} />}</div>
        <div className="simple-model-main">
          <div className="simple-model-heading">
            <div><span className="eyebrow">{capabilityLabel(item.capability)}</span><h3>{serving?.display_name ?? "Nog geen actief model"}</h3></div>
            <span className={`simple-status ${ready ? "healthy" : "warning"}`}>{ready ? "Klaar voor gebruik" : "Aandacht nodig"}</span>
          </div>
          <p>{capabilityPurpose(item.capability)}</p>
          {item.blockers.length ? <div className="simple-problems"><strong>Wat moet er nog gebeuren?</strong><ul>{item.blockers.map((blocker) => <li key={blocker}>{blockerLabel(blocker)}</li>)}</ul></div> : <p className="simple-ok"><CheckCircle2 size={15} />Dit model is gekoppeld en recent gecontroleerd.</p>}
          <details className="technical-details"><summary>Technische details</summary>
            <dl className="simple-tech-grid">
              <div><dt>Modelbron</dt><dd>{serving?.upstream_source ?? "Niet beschikbaar"}</dd></div>
              <div><dt>Exacte versie</dt><dd>{shortIdentity(serving?.resolved_commit_sha)}</dd></div>
              <div><dt>Taakcode</dt><dd>{item.capability}</dd></div>
              <div><dt>Modelstatus</dt><dd>{stateLabel(item.deployment_health)}</dd></div>
              <div><dt>Modelbestanden</dt><dd>{stateLabel(serving?.artifact_availability)}</dd></div>
              <div><dt>Deployment</dt><dd>{shortIdentity(serving?.deployment_id)}</dd></div>
            </dl>
          </details>
        </div>
      </article>;
    })}
  </section>;
}

function ProjectDetail({ project, role, onChanged }: { project: ProjectWorkspaceData; role: Role; onChanged: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [revealed, setRevealed] = useState<ServiceClientCreated | null>(null);
  const [clientId, setClientId] = useState(project.clients[0]?.id ?? "");
  const [token, setToken] = useState("");
  const [history, setHistory] = useState<CredentialHistory[] | null>(null);
  const [revoking, setRevoking] = useState(false);
  const [confirmation, setConfirmation] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const [payload, setPayload] = useState("");
  const alive = useRef(true);

  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { if (!revealed) return; const timer = setTimeout(() => setRevealed(null), 60_000); return () => clearTimeout(timer); }, [revealed]);
  const client = project.clients.find((item) => item.id === clientId) ?? project.clients[0];
  const capability = client?.allowed_capabilities[0] ?? "rag.embedding@1";

  async function action(work: () => Promise<void>) {
    setBusy(true); setError(null); setMessage(null);
    try { await work(); if (alive.current) await onChanged(); }
    catch (reason) { if (alive.current) setError((reason as Error).message); }
    finally { if (alive.current) setBusy(false); }
  }
  async function bind(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const form = event.currentTarget; const data = new FormData(form);
    await action(async () => { await api.bindProject(project.key, { capability: data.get("capability"), migration_support: data.get("migration"), priority: data.get("priority") }); if (alive.current) form.reset(); });
  }
  async function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); const data = new FormData(event.currentTarget);
    const binding = project.requirements.find((item) => item.id === data.get("binding"));
    if (!binding) return;
    await action(async () => {
      const created = await api.createServiceClient({ name: data.get("name"), project_key: project.key, project_binding_id: binding.id, integration_environment: project.environment ?? "lab", purpose: data.get("purpose"), allowed_capabilities: [binding.capability], workload_priority: binding.priority, credential_expires_at: expiry(Number(data.get("days"))) }, operatorCredentialReference());
      if (alive.current) { setRevealed(created); setClientId(created.id); setToken(""); setHistory(null); }
    });
  }
  async function rotate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!client) return; const data = new FormData(event.currentTarget);
    await action(async () => {
      const result = await api.rotateProjectCredential(client.id, { expected_credential_id: client.credential_id, overlap_seconds: Number(data.get("overlap")), expires_at: expiry(Number(data.get("days"))) });
      if (alive.current) { setRevealed(result); setToken(""); setHistory(null); }
    });
  }

  const requirements = project.requirements as Requirement[];
  const modelCount = new Set(requirements.map((item) => item.serving_model?.model_id).filter(Boolean)).size;
  const attention = requirements.reduce((sum, item) => sum + item.blockers.length, 0);

  return <section className="project-simple-detail" aria-label={`${project.name} model management`}>
    <header className="project-simple-header">
      <div><span className="eyebrow">Geselecteerd project</span><h2>{project.name}</h2><p>{project.description}</p><small>{environmentLabel(project.environment)} · beheerder {project.owner ?? "niet ingesteld"}</small></div>
      <span className={`simple-status ${attention ? "warning" : "healthy"}`}>{attention ? "Aandacht nodig" : "Alles in orde"}</span>
    </header>

    <div className="simple-summary-row">
      <div><span>AI-taken</span><strong>{requirements.length}</strong><small>Wat dit project via AI doet</small></div>
      <div><span>Actieve modellen</span><strong>{modelCount}</strong><small>Concrete modellen achter die taken</small></div>
      <div><span>Aandacht</span><strong>{attention}</strong><small>{attention ? "Acties die nog nodig zijn" : "Geen actie nodig"}</small></div>
      <div><span>Applicatietoegang</span><strong>{project.clients.filter((item) => item.credential_id).length}</strong><small>Actieve toegangssleutels</small></div>
    </div>

    {error ? <p className="error-banner" role="alert">{error}</p> : null}
    {message ? <p className="simple-success" role="status">{message}</p> : null}
    {busy ? <p role="status">Wijziging wordt verwerkt…</p> : null}

    <section className="simple-section">
      <div className="simple-section-heading"><div><span className="eyebrow">Actieve modellen</span><h2>Dit gebruikt {project.name}</h2><p>Je project vraagt om een taak. ModelForge kiest en beheert het concrete model dat die taak uitvoert.</p></div></div>
      <ProjectModelOverview project={project} />
    </section>

    <details className="user-action-disclosure">
      <summary><span><Sparkles size={18} /><strong>Een model vergelijken of vervangen</strong><small>Gebruik dit alleen wanneer je een nieuw model wilt testen of activeren.</small></span><ChevronRight size={17} /></summary>
      <div className="disclosure-content"><SelectedModelComparisonsPanel project={project} role={role} /></div>
    </details>

    <details className="user-action-disclosure technical-disclosure">
      <summary><span><Settings2 size={18} /><strong>Technische koppeling en toegang</strong><small>AI-taken, applicatiesleutels en verbindingstests. Normaal hoef je dit niet dagelijks te gebruiken.</small></span><ChevronRight size={17} /></summary>
      <div className="disclosure-content technical-settings">
        <p className="simple-explanation">Een project praat met ModelForge via een vaste taak, bijvoorbeeld “Tekst zoeken”. Daardoor kun je later het model vervangen zonder de applicatiecode naar een nieuw modelpad te laten wijzen.</p>

        {role !== "viewer" ? <form className="onboarding-form" onSubmit={(event) => void bind(event)}><fieldset disabled={busy}><legend>AI-taak toevoegen</legend>
          <label>Wat moet AI voor dit project doen?<select name="capability"><option value="rag.embedding@1">Tekst zoeken</option><option value="rag.reranking@1">Zoekresultaten ordenen</option><option value="document.ocr@1">Tekst uit documenten lezen</option><option value="vision.embedding@1">Afbeeldingen begrijpen en zoeken</option><option value="speech.transcription@1">Spraak naar tekst</option></select></label>
          <details className="technical-details"><summary>Technische migratie-instellingen</summary>
            <label>Ondersteuning bij modelwissel<select name="migration"><option value="none">Geen speciale migratie</option><option value="reindex">Herindexeren is mogelijk</option><option value="schema">Schemamigratie is mogelijk</option></select></label>
            <label>Werkprioriteit<select name="priority"><option value="interactive">Interactief</option><option value="background">Achtergrond</option><option value="benchmark">Test / benchmark</option></select></label>
          </details>
          <button className="standalone-action" type="submit">Taak koppelen</button>
        </fieldset></form> : null}

        {role === "admin" && project.requirements.some((item) => !item.deprecated) ? <form className="onboarding-form" onSubmit={(event) => void issue(event)}><fieldset disabled={busy}><legend>Applicatietoegang aanmaken</legend>
          <label>AI-taak<select name="binding">{project.requirements.filter((item) => !item.deprecated).map((item) => <option key={item.id} value={item.id}>{capabilityLabel(item.capability)}</option>)}</select></label>
          <label>Naam van de applicatie<input name="name" required pattern="[a-z][a-z0-9-]*" maxLength={255} placeholder={`${project.key}-app`} /></label>
          <label>Waarvoor wordt deze toegang gebruikt?<input name="purpose" required minLength={3} maxLength={500} /></label>
          <label>Geldig voor<input name="days" type="number" min={1} max={365} defaultValue={30} required /></label>
          <button className="standalone-action" type="submit"><KeyRound size={15} />Toegangssleutel maken</button>
        </fieldset></form> : role !== "admin" ? <p>Alleen een beheerder kan applicatiesleutels aanmaken of wijzigen.</p> : null}

        {revealed ? <section className="configuration-preview" aria-label="Eenmalige toegangssleutel"><h3>Bewaar deze sleutel nu</h3><p>De sleutel wordt maar één keer getoond en verdwijnt hier na 60 seconden.</p><label>Nieuwe sleutel<textarea readOnly value={revealed.credential} autoComplete="off" spellCheck={false} /></label><button className="standalone-action" onClick={() => setRevealed(null)}>Sleutel is opgeslagen</button></section> : null}

        {project.clients.length ? <section className="technical-client-settings">
          <label>Applicatie<select value={client?.id ?? ""} disabled={busy} onChange={(event) => { setClientId(event.target.value); setToken(""); setPayload(""); setHistory(null); setRevealed(null); setMessage(null); setError(null); }}>{project.clients.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
          {client ? <>
            <p><strong>{client.name}</strong> · {client.allowed_capabilities.map(capabilityLabel).join(", ")} · {client.credential_id ? "toegang actief" : "toegang ingetrokken"}</p>
            <p>Geldig tot: {date(client.credential_expires_at)} · laatst gebruikt: {date(client.last_used_at)}</p>
            {role === "admin" ? <>
              <button className="standalone-action" disabled={busy} onClick={() => void action(async () => { const next = await api.credentialHistory(client.id); if (alive.current) setHistory(next); })}>Sleutelgeschiedenis bekijken</button>
              {history ? <ul className="onboarding-history">{history.map((item) => <li key={item.id}><code>{item.secret_prefix}…</code> · {item.revoked_at ? `ingetrokken ${date(item.revoked_at)}` : item.superseded_at ? `overlap eindigt ${date(item.expires_at)}` : `actief tot ${date(item.expires_at)}`} · laatst gebruikt {date(item.last_used_at)}</li>)}</ul> : null}
              {client.credential_id ? <form className="onboarding-form" onSubmit={(event) => void rotate(event)}><fieldset disabled={busy}><legend>Sleutel vervangen</legend><label>Oude sleutel<select name="overlap"><option value="0">Meteen uitschakelen</option><option value="900">Nog 15 minuten laten werken</option><option value="3600">Nog 1 uur laten werken</option><option value="86400">Nog 24 uur laten werken</option></select></label><label>Nieuwe sleutel geldig voor<input name="days" type="number" min={1} max={365} defaultValue={30} required /></label><button className="standalone-action" type="submit">Nieuwe sleutel maken</button><button className="standalone-action" type="button" onClick={() => { setConfirmation(""); setAcknowledged(false); setRevoking(true); }}>Alle sleutels intrekken</button></fieldset></form> : null}
            </> : null}
            <IntegrationExamples capability={capability} />
            {role !== "viewer" ? <fieldset className="onboarding-form" disabled={busy}><legend>Verbinding testen</legend><p>Plak tijdelijk de sleutel van deze applicatie om te controleren of ModelForge de aanvraag correct ontvangt.</p><label>Applicatiesleutel<input type="password" autoComplete="off" spellCheck={false} value={token} onChange={(event) => setToken(event.target.value)} /></label>
              <button className="standalone-action" disabled={!token} onClick={() => void action(async () => { const result = await api.checkProjectCredential(capability, token); if (result.client_id !== client.id) throw new Error("Deze sleutel hoort bij een andere applicatie."); if (alive.current) setMessage(`Verbinding werkt · ${result.correlation_id}`); })}>Alleen verbinding controleren</button>
              <details className="technical-details"><summary>Geavanceerde echte modeltest</summary><label>Testaanvraag (JSON)<textarea value={payload || sampleRequest(capability)} spellCheck={false} onChange={(event) => setPayload(event.target.value)} /></label><button className="standalone-action" disabled={!token} onClick={() => void action(async () => { const check = await api.checkProjectCredential(capability, token); if (check.client_id !== client.id) throw new Error("Deze sleutel hoort bij een andere applicatie."); await api.invokeProjectCapability(capability, token, JSON.parse(payload || sampleRequest(capability))); if (alive.current) { setToken(""); setMessage("Modeltest geslaagd. De nieuwe status is opgeslagen."); } })}>Echte modeltest uitvoeren</button></details>
              <button className="standalone-action" onClick={() => setToken("")}>Ingevoerde sleutel wissen</button>
            </fieldset> : null}
          </> : null}
        </section> : <p>Nog geen applicatietoegang. Een beheerder kan een sleutel aanmaken zodra er een AI-taak gekoppeld is.</p>}
      </div>
    </details>

    {revoking && client ? <SafetyDialog idPrefix="revoke-project-key" eyebrow="Projecttoegang" title="Alle sleutels voor deze applicatie intrekken?" subject={client.name} description="De applicatie kan daarna geen nieuwe aanvragen meer naar ModelForge sturen." facts={[{ label: "AI-taak", value: capabilityLabel(capability) }, { label: "Laatst gebruikt", value: date(client.last_used_at) }]} acknowledgement="Ik begrijp dat deze applicatie haar toegang verliest." confirmLabel="Sleutels intrekken" acknowledged={acknowledged && confirmation === client.name} onAcknowledgedChange={setAcknowledged} pending={busy} error={error} extra={<label>Typ de applicatienaam<input autoComplete="off" value={confirmation} onChange={(event) => setConfirmation(event.target.value)} /></label>} closeLabel="Dialoogvenster sluiten" onCancel={() => { if (!busy) setRevoking(false); }} onConfirm={() => void action(async () => { await api.revokeProjectCredential(client.id, { expected_credential_id: client.credential_id, confirmation }); if (alive.current) { setRevoking(false); setRevealed(null); setToken(""); setHistory(null); setMessage("Alle sleutels voor deze applicatie zijn ingetrokken."); } })} /> : null}
  </section>;
}

function IntegrationExamples({ capability }: { capability: string }) {
  return <details className="technical-details onboarding-examples"><summary>Voor ontwikkelaars: voorbeeldcode</summary><p>Gebruik deze voorbeelden alleen bij het koppelen van de applicatie. De concrete modelnaam hoort niet in je projectcode.</p>{Object.entries(projectSnippets(capability)).map(([language, snippet]) => <section key={language}><h3>{language}</h3><pre tabIndex={0}><code>{snippet}</code></pre></section>)}</details>;
}
