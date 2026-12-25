import { useEffect, useMemo, useState } from "react";
import { ArrowLeft, ArrowRight, CheckCircle2, Copy, KeyRound, Link2, Sparkles } from "lucide-react";

import { api, operatorCredentialReference } from "../lib/api";
import { capabilityLabel, environmentLabel } from "../lib/user-language";
import type { ProjectWorkspaceView } from "../model-management-types";
import type { ServiceClientCreated } from "../types";

type ContractLike = { capability: string; version?: number; contract_version?: number; deprecated_at?: string | null };
type Environment = "lab" | "shadow" | "evaluation" | "production";

const fallbackTasks = ["rag.embedding@1", "rag.reranking@1", "document.ocr@1", "vision.embedding@1", "speech.transcription@1"];

export function ProjectOnboardingWizard({ onClose, onCompleted }: { onClose: () => void; onCompleted: (project: ProjectWorkspaceView) => void }) {
  const [step, setStep] = useState(1);
  const [contracts, setContracts] = useState<string[]>(fallbackTasks);
  const [name, setName] = useState("");
  const [key, setKey] = useState("");
  const [description, setDescription] = useState("");
  const [owner, setOwner] = useState("ModelForge gebruiker");
  const [environment, setEnvironment] = useState<Environment>("lab");
  const [capability, setCapability] = useState("rag.embedding@1");
  const [project, setProject] = useState<ProjectWorkspaceView | null>(null);
  const [credential, setCredential] = useState<ServiceClientCreated | null>(null);
  const [connectionChecked, setConnectionChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void api.capabilityContracts().then((items) => {
      const values = (items as unknown as ContractLike[]).filter((item) => !item.deprecated_at).map((item) => `${item.capability}@${item.version ?? item.contract_version ?? 1}`);
      if (values.length) { setContracts(values); setCapability((current) => values.includes(current) ? current : values[0]); }
    }).catch(() => undefined);
  }, []);

  const requirement = project?.requirements.find((item) => item.capability === capability) ?? null;
  const serving = requirement?.serving_model ?? null;
  const modelReady = Boolean(serving && requirement?.deployment_id);
  const steps = ["Projectgegevens", "AI-taak", "Actief model", "Applicatietoegang", "Verbinding testen", "Klaar"];

  function normalizeKey(value: string): string { return value.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 80); }
  function nextFromDetails() {
    if (!name.trim() || !key.trim() || !description.trim() || !owner.trim()) { setError("Vul projectnaam, sleutel, beschrijving en eigenaar in."); return; }
    setError(null); setStep(2);
  }

  async function createAndBind() {
    if (busy) return;
    setBusy(true); setError(null);
    try {
      const created = await api.createProject({ key, name: name.trim(), description: description.trim(), owner: owner.trim(), environment, labels: [] });
      const bound = await api.bindProject(created.key, { capability, migration_support: capability.startsWith("rag.embedding@") ? "reindex" : "none", priority: "interactive" });
      setProject(bound); setStep(3);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Project aanmaken is mislukt."); }
    finally { setBusy(false); }
  }

  async function createAccess() {
    if (!project || !requirement || busy) return;
    setBusy(true); setError(null);
    try {
      const expiresAt = new Date(Date.now() + 90 * 24 * 60 * 60 * 1000).toISOString();
      const result = await api.createServiceClient({
        name: `${project.key}-${capability.split("@", 1)[0].replaceAll(".", "-")}`.slice(0, 255),
        allowed_capabilities: [capability], requests_per_minute: 60, max_concurrent_requests: 1,
        workload_priority: environment === "production" ? "production" : "interactive",
        project_key: project.key, project_binding_id: requirement.id, integration_environment: environment,
        purpose: `${project.name} gebruikt ${capabilityLabel(capability)} via ModelForge`, credential_expires_at: expiresAt,
      }, operatorCredentialReference());
      setCredential(result); setStep(4);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Applicatietoegang instellen is mislukt."); }
    finally { setBusy(false); }
  }

  async function testConnection() {
    if (!credential || busy) return;
    setBusy(true); setError(null);
    try { await api.checkProjectCredential(capability, credential.credential); setConnectionChecked(true); setStep(6); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "De verbinding kon niet worden gecontroleerd."); }
    finally { setBusy(false); }
  }

  return <div className="wizard-backdrop" role="presentation"><section className="project-wizard" role="dialog" aria-modal="true" aria-labelledby="project-wizard-title">
    <header><div><span className="eyebrow">Nieuw project</span><h2 id="project-wizard-title">Project instellen</h2><p>ModelForge configureert de technische details met veilige defaults; jij kiest wat het project nodig heeft.</p></div><button className="quiet-action" onClick={onClose}>Sluiten</button></header>
    <ol className="wizard-steps" aria-label="Voortgang">{steps.map((label, index) => <li key={label} className={index + 1 < step ? "done" : index + 1 === step ? "current" : "upcoming"}><span>{index + 1 < step ? <CheckCircle2 size={14} /> : index + 1}</span><small>{label}</small></li>)}</ol>
    {error ? <div className="error-banner" role="alert"><strong>Deze stap kon niet worden voltooid</strong><span>{error}</span></div> : null}

    {step === 1 ? <div className="wizard-body"><h3>1. Projectgegevens</h3><div className="wizard-form-grid"><label>Projectnaam<input value={name} onChange={(event) => { setName(event.target.value); if (!project) setKey(normalizeKey(event.target.value)); }} placeholder="ExampleRAG" /></label><label>Projectcode<input value={key} onChange={(event) => setKey(normalizeKey(event.target.value))} placeholder="examplerag" /></label><label className="wide">Beschrijving<textarea value={description} onChange={(event) => setDescription(event.target.value)} placeholder="Wat doet dit project en waarvoor gebruikt het AI?" /></label><label>Eigenaar<input value={owner} onChange={(event) => setOwner(event.target.value)} /></label><label>Omgeving<select value={environment} onChange={(event) => setEnvironment(event.target.value as Environment)}><option value="lab">Lab</option><option value="shadow">Shadow</option><option value="evaluation">Evaluatie</option><option value="production">Productie</option></select></label></div><div className="wizard-actions"><button className="primary-action" onClick={nextFromDetails}>Volgende <ArrowRight size={15} /></button></div></div> : null}

    {step === 2 ? <div className="wizard-body"><h3>2. Welke AI-taak gebruikt het project?</h3><p>Kies de taak, niet een hardcoded modelpad. Daardoor kan ModelForge later veilig van model wisselen zonder de applicatie onnodig te wijzigen.</p><div className="wizard-task-options">{contracts.map((value) => <button key={value} className={capability === value ? "selected" : ""} onClick={() => setCapability(value)}><Sparkles size={17} /><span><strong>{capabilityLabel(value)}</strong><small>Technische taak-ID wordt door ModelForge beheerd.</small></span></button>)}</div><div className="wizard-actions"><button className="quiet-action" onClick={() => setStep(1)}><ArrowLeft size={14} />Terug</button><button className="primary-action" onClick={() => void createAndBind()} disabled={busy}>{busy ? "Instellen…" : "Project en AI-taak instellen"}<ArrowRight size={15} /></button></div></div> : null}

    {step === 3 ? <div className="wizard-body"><h3>3. Actief model</h3>{modelReady ? <div className="wizard-result ok"><CheckCircle2 size={19} /><div><strong>{serving?.display_name}</strong><p>Dit is momenteel het stabiele model voor {capabilityLabel(capability)}. Het project bindt aan de AI-taak, niet aan deze modelnaam.</p></div></div> : <div className="wizard-result warning"><Sparkles size={19} /><div><strong>Nog geen bruikbaar stabiel model beschikbaar</strong><p>Het project is aangemaakt, maar blijft duidelijk “niet volledig ingesteld” totdat compute, opslag en een stabiele deployment beschikbaar zijn. Er wordt geen fake model geselecteerd.</p></div></div>}<dl className="wizard-summary"><div><dt>Project</dt><dd>{project?.name}</dd></div><div><dt>Omgeving</dt><dd>{environmentLabel(project?.environment)}</dd></div><div><dt>AI-taak</dt><dd>{capabilityLabel(capability)}</dd></div></dl><div className="wizard-actions"><button className="primary-action" onClick={() => void createAccess()} disabled={busy || !requirement}>{busy ? "Toegang maken…" : "Applicatietoegang instellen"}<ArrowRight size={15} /></button></div></div> : null}

    {step === 4 ? <div className="wizard-body"><h3>4. Applicatietoegang</h3>{credential ? <><div className="one-time-secret"><KeyRound size={18} /><div><strong>Kopieer deze sleutel nu</strong><p>Deze projectgebonden toegangssleutel wordt maar één keer volledig getoond.</p></div></div><div className="secret-copy-row"><code>{credential.credential}</code><button onClick={() => void navigator.clipboard.writeText(credential.credential)}><Copy size={14} />Kopiëren</button></div><p>Gebruik deze sleutel in {project?.name}. De toegang is beperkt tot {capabilityLabel(capability)} en verloopt automatisch.</p></> : null}<div className="wizard-actions"><button className="primary-action" onClick={() => setStep(5)}>Naar verbindingstest <ArrowRight size={15} /></button></div></div> : null}

    {step === 5 ? <div className="wizard-body"><h3>5. Verbinding testen</h3><div className="wizard-result"><Link2 size={19} /><div><strong>Controleer de gatewaykoppeling</strong><p>ModelForge verifieert dat deze exacte projecttoegangssleutel toegang heeft tot de gekozen AI-taak. Dit activeert of wijzigt geen model.</p></div></div><div className="wizard-actions"><button className="primary-action" onClick={() => void testConnection()} disabled={busy || !credential}>{busy ? "Controleren…" : "Verbinding controleren"}<ArrowRight size={15} /></button></div></div> : null}

    {step === 6 ? <div className="wizard-body"><h3>6. Klaar</h3><div className="wizard-result ok"><CheckCircle2 size={21} /><div><strong>{project?.name} is ingesteld</strong><p>{connectionChecked ? "De projecttoegangssleutel en gatewayverbinding zijn gecontroleerd." : "Het project is opgeslagen."} {modelReady ? `${serving?.display_name} voert ${capabilityLabel(capability)} momenteel uit.` : "Er moet nog een stabiel model worden klaargezet voordat de taak volledig werkt."}</p></div></div><div className="wizard-actions"><button className="primary-action" onClick={() => { if (project) onCompleted(project); }}>Project openen <ArrowRight size={15} /></button></div></div> : null}
  </section></div>;
}
