import { useEffect, useRef, useState } from "react";
import { api, type ConfigurationCatalog, type ConfigurationProposal, type ConfigurationRevision } from "../lib/api";
import { configurationSourceText, configurationValidationText } from "./configurationValidation";
import { formatDateTime } from "../lib/format";

export function ConfigurationEditor({ catalog, onApplied, role = "admin" }: { catalog: ConfigurationCatalog; onApplied: () => Promise<void>; role?: "viewer" | "operator" | "admin" }) {
  const editable = catalog.settings.filter((setting) => setting.editable);
  const [draft, setDraft] = useState<Record<string, string | null>>({});
  const [proposal, setProposal] = useState<ConfigurationProposal | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [applied, setApplied] = useState<string | null>(null);
  const [history, setHistory] = useState<ConfigurationRevision[] | null>(null);
  const [exported, setExported] = useState("");
  const [imported, setImported] = useState("");
  const previewElement = useRef<HTMLElement>(null);

  useEffect(() => { setDraft({}); setProposal(null); setConfirmed(false); setHistory(null); }, [catalog.revision]);
  useEffect(() => { if (proposal) previewElement.current?.focus(); }, [proposal]);

  function invalidate() { setProposal(null); setConfirmed(false); setError(null); setApplied(null); }

  async function run(action: () => Promise<void>) {
    if (busy) return;
    setBusy(true); setError(null);
    try { await action(); }
    catch (cause) {
      setError(cause instanceof Error ? cause.message : "Configuratieactie mislukt");
      setProposal(null); setConfirmed(false);
    } finally { setBusy(false); }
  }

  async function preview() {
    invalidate();
    await run(async () => {
      const changes: Record<string, number | null> = {};
      for (const [key, raw] of Object.entries(draft)) {
        if (raw === null) changes[key] = null;
        else {
          if (!raw.trim() || !Number.isFinite(Number(raw))) throw new Error(`${key} vraagt een eindig getal`);
          changes[key] = Number(raw);
        }
      }
      const change = { expected_revision: catalog.revision, changes };
      setProposal({ change, preview: await api.configurationPreview(change) });
    });
  }

  async function apply() {
    if (!proposal || !confirmed) return;
    await run(async () => {
      const result = await api.configurationApply(proposal);
      setProposal(null); setConfirmed(false); setDraft({}); setHistory(null);
      setApplied(`Revisie ${result.revision} aanvaard voor nieuwe serving-aanvragen door ${result.acknowledged_by}.`);
      await onApplied();
    });
  }

  function acceptProposal(next: ConfigurationProposal) {
    setDraft({}); setConfirmed(false); setApplied(null); setProposal(next);
  }

  return <section className="panel configuration-editor" aria-label="Configuratie beheren">
    <div className="operations-section-title"><div><span className="eyebrow">Revisie {catalog.revision}</span><h2>Servinginstellingen wijzigen</h2><p>Bekijk eerst de impact en pas dan een gevalideerde momentopname toe voor nieuwe aanvragen. Deployment- en beveiligingsinstellingen blijven beheerd door de installatie.</p></div></div>
    {role !== "admin" ? <p role="status">{role === "viewer" ? "Viewer-toegang: bekijk instellingen, geschiedenis en exports. Een operator kan wijzigingen in voorvertoning bekijken." : "Operator-toegang: bekijk wijzigingen in voorvertoning en vraag een beheerder om ze toe te passen."}</p> : null}
    <fieldset disabled={busy || role === "viewer"} className="configuration-fields">
      <legend>Veilige overschrijvingen</legend>
      {editable.map((setting) => {
        const validation = configurationValidationText(setting, catalog.settings);
        return <div key={setting.key} className="configuration-field">
          <label htmlFor={`override-${setting.key}`}><strong>{setting.display_name || setting.key}</strong><span>{setting.description}</span></label>
          {validation ? <p id={`validation-editor-${setting.key}`} className="configuration-validation">{validation}</p> : null}
          <input id={`override-${setting.key}`} type="number" step={setting.data_type === "integer" ? 1 : "any"}
            min={typeof setting.validation_rules?.minimum === "number" ? setting.validation_rules.minimum : undefined}
            max={typeof setting.validation_rules?.maximum === "number" ? setting.validation_rules.maximum : undefined}
            aria-describedby={validation ? `validation-editor-${setting.key}` : undefined}
            value={draft[setting.key] === null ? "" : draft[setting.key] ?? String(setting.value ?? "")}
            placeholder={draft[setting.key] === null ? "Deployment-waarde gebruiken" : ""}
            onChange={(event) => { invalidate(); setDraft({ ...draft, [setting.key]: event.target.value }); }} />
          <button type="button" className="standalone-action" disabled={setting.source !== "operator_override" && draft[setting.key] === undefined}
            onClick={() => { invalidate(); setDraft({ ...draft, [setting.key]: null }); }}>Deployment-waarde gebruiken</button>
        </div>;
      })}
      <button type="button" className="standalone-action" disabled={!Object.keys(draft).length} onClick={() => void preview()}>Voorvertoning van wijzigingen</button>
    </fieldset>

    {error ? <div className="error-banner" role="alert">{error}. Vernieuw de catalogus voordat je een verouderd voorstel opnieuw probeert.</div> : null}
    {applied ? <p className="configuration-feedback" role="status">{applied}</p> : null}
    {busy ? <p role="status">Configuratie controleren…</p> : null}
    {proposal ? <section ref={previewElement} tabIndex={-1} className="configuration-preview" aria-label="Voorvertoning van configuratiewijziging">
      <h3>Voorgestelde revisie nakijken</h3><p>{proposal.preview.impact}</p>
      <dl className="configuration-diff">{proposal.preview.differences.map((difference) => <div key={difference.key}>
        <dt>{difference.key}</dt><dd>{difference.before} → <strong>{difference.after}</strong><span>{configurationSourceText(difference.source_before)} → {configurationSourceText(difference.source_after)}</span></dd>
      </div>)}</dl>
      <p>{proposal.preview.rollback}</p>
      <label className="configuration-confirm"><input type="checkbox" checked={confirmed} disabled={busy || role !== "admin"}
        onChange={(event) => setConfirmed(event.target.checked)} />Ik heb de impact nagekeken en keur deze wijziging goed.</label>
      <button className="standalone-action" disabled={busy || !confirmed || role !== "admin"} onClick={() => void apply()}>Nagekeken wijzigingen toepassen</button>
      <button className="standalone-action" disabled={busy} onClick={invalidate}>Voorstel verwerpen</button>
    </section> : null}

    <details className="configuration-transfer"><summary>Revisiegeschiedenis en terugdraaien</summary>
      <p>Een revisie herstellen maakt een nieuwe, geauditeerde revisie aan. De bestaande geschiedenis blijft bewaard.</p>
      <button className="standalone-action" disabled={busy} onClick={() => void run(async () => setHistory(await api.configurationHistory()))}>Revisiegeschiedenis laden</button>
      <button className="standalone-action" disabled={busy || role === "viewer" || !Object.keys(catalog.overrides).length} onClick={() => void run(async () => acceptProposal(await api.configurationRollbackPreview(0, catalog.revision)))}>Voorvertoning van deployment-standaardwaarden</button>
      {history?.length === 0 ? <p>Nog geen operatorrevisies.</p> : null}
      {history?.map((revision) => <article className="configuration-history" key={revision.revision}>
        <strong>Revisie {revision.revision}</strong><span>{revision.actor} · {formatDateTime(revision.created_at)}</span>
        <code>{revision.correlation_id}</code>
        <button className="standalone-action" disabled={busy || role === "viewer" || revision.revision === catalog.revision}
          onClick={() => void run(async () => acceptProposal(await api.configurationRollbackPreview(revision.revision, catalog.revision)))}>Voorvertoning van revisie {revision.revision}</button>
      </article>)}
    </details>
    <details className="configuration-transfer"><summary>Veilige overschrijvingen exporteren en importeren</summary>
      <p>Exports bevatten overdraagbare serving-overschrijvingen en namen van geheimslots. Toegangssleutels en verbindingsstrings zijn uitgesloten. Een import vervangt de set overschrijvingen na nazicht.</p>
      <button className="standalone-action" disabled={busy} onClick={() => void run(async () => setExported(JSON.stringify(await api.configurationExport(), null, 2)))}>Configuratie-export voorbereiden</button>
      {exported ? <label>Configuratie-export<textarea readOnly value={exported} rows={9} /></label> : null}
      <label htmlFor="configuration-import">Configuratie-import</label>
      <textarea id="configuration-import" rows={7} value={imported} disabled={busy || role === "viewer"} placeholder="Plak een ModelForge-configuratie-export"
        onChange={(event) => { invalidate(); setImported(event.target.value); }} />
      <button className="standalone-action" disabled={busy || role === "viewer" || !imported.trim()} onClick={() => void run(async () => {
        let document: unknown;
        try { document = JSON.parse(imported); } catch { throw new Error("De configuratie-import moet geldige JSON zijn"); }
        acceptProposal(await api.configurationImportPreview(document, catalog.revision));
      })}>Voorvertoning van import</button>
    </details>
  </section>;
}
