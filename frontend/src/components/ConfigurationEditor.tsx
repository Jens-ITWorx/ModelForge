import { useEffect, useRef, useState } from "react";
import { api, type ConfigurationCatalog, type ConfigurationProposal, type ConfigurationRevision } from "../lib/api";
import { configurationSourceText, configurationValidationText } from "./configurationValidation";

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
      setError(cause instanceof Error ? cause.message : "Configuration operation failed");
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
          if (!raw.trim() || !Number.isFinite(Number(raw))) throw new Error(`${key} needs a finite number`);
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
      setApplied(`Revision ${result.revision} accepted for new serving requests by ${result.acknowledged_by}.`);
      await onApplied();
    });
  }

  function acceptProposal(next: ConfigurationProposal) {
    setDraft({}); setConfirmed(false); setApplied(null); setProposal(next);
  }

  return <section className="panel configuration-editor" aria-label="Manage configuration">
    <div className="operations-section-title"><div><span className="eyebrow">REVISION {catalog.revision}</span><h2>Change serving settings</h2><p>Preview the impact, then apply a validated snapshot for new requests. Deployment and security settings remain managed by the installation.</p></div></div>
    {role !== "admin" ? <p role="status">{role === "viewer" ? "Viewer access: inspect settings, history and exports. An operator can preview changes." : "Operator access: preview changes and ask an administrator to apply them."}</p> : null}
    <fieldset disabled={busy || role === "viewer"} className="configuration-fields">
      <legend>Safe overrides</legend>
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
            placeholder={draft[setting.key] === null ? "Use deployment value" : ""}
            onChange={(event) => { invalidate(); setDraft({ ...draft, [setting.key]: event.target.value }); }} />
          <button type="button" className="standalone-action" disabled={setting.source !== "operator_override" && draft[setting.key] === undefined}
            onClick={() => { invalidate(); setDraft({ ...draft, [setting.key]: null }); }}>Use deployment value</button>
        </div>;
      })}
      <button type="button" className="standalone-action" disabled={!Object.keys(draft).length} onClick={() => void preview()}>Preview changes</button>
    </fieldset>

    {error ? <div className="error-banner" role="alert">{error}. Refresh the catalog before retrying a stale proposal.</div> : null}
    {applied ? <p className="configuration-feedback" role="status">{applied}</p> : null}
    {busy ? <p role="status">Checking configuration…</p> : null}
    {proposal ? <section ref={previewElement} tabIndex={-1} className="configuration-preview" aria-label="Configuration change preview">
      <h3>Review proposed revision</h3><p>{proposal.preview.impact}</p>
      <dl className="configuration-diff">{proposal.preview.differences.map((difference) => <div key={difference.key}>
        <dt>{difference.key}</dt><dd>{difference.before} → <strong>{difference.after}</strong><span>{configurationSourceText(difference.source_before)} → {configurationSourceText(difference.source_after)}</span></dd>
      </div>)}</dl>
      <p>{proposal.preview.rollback}</p>
      <label className="configuration-confirm"><input type="checkbox" checked={confirmed} disabled={busy || role !== "admin"}
        onChange={(event) => setConfirmed(event.target.checked)} />I reviewed the impact and authorize this change.</label>
      <button className="standalone-action" disabled={busy || !confirmed || role !== "admin"} onClick={() => void apply()}>Apply reviewed changes</button>
      <button className="standalone-action" disabled={busy} onClick={invalidate}>Discard proposal</button>
    </section> : null}

    <details className="configuration-transfer"><summary>Revision history and rollback</summary>
      <p>Restoring a revision creates a new audited revision. Existing history is retained.</p>
      <button className="standalone-action" disabled={busy} onClick={() => void run(async () => setHistory(await api.configurationHistory()))}>Load revision history</button>
      <button className="standalone-action" disabled={busy || role === "viewer" || !Object.keys(catalog.overrides).length} onClick={() => void run(async () => acceptProposal(await api.configurationRollbackPreview(0, catalog.revision)))}>Preview deployment defaults</button>
      {history?.length === 0 ? <p>No operator revisions yet.</p> : null}
      {history?.map((revision) => <article className="configuration-history" key={revision.revision}>
        <strong>Revision {revision.revision}</strong><span>{revision.actor} · {new Date(revision.created_at).toLocaleString()}</span>
        <code>{revision.correlation_id}</code>
        <button className="standalone-action" disabled={busy || role === "viewer" || revision.revision === catalog.revision}
          onClick={() => void run(async () => acceptProposal(await api.configurationRollbackPreview(revision.revision, catalog.revision)))}>Preview revision {revision.revision}</button>
      </article>)}
    </details>
    <details className="configuration-transfer"><summary>Export and import safe overrides</summary>
      <p>Exports contain portable serving overrides and secret slot names. Credentials and connection strings are excluded. Import replaces the override set after review.</p>
      <button className="standalone-action" disabled={busy} onClick={() => void run(async () => setExported(JSON.stringify(await api.configurationExport(), null, 2)))}>Prepare configuration export</button>
      {exported ? <label>Configuration export<textarea readOnly value={exported} rows={9} /></label> : null}
      <label htmlFor="configuration-import">Configuration import</label>
      <textarea id="configuration-import" rows={7} value={imported} disabled={busy || role === "viewer"} placeholder="Paste a ModelForge configuration export"
        onChange={(event) => { invalidate(); setImported(event.target.value); }} />
      <button className="standalone-action" disabled={busy || role === "viewer" || !imported.trim()} onClick={() => void run(async () => {
        let document: unknown;
        try { document = JSON.parse(imported); } catch { throw new Error("The configuration import must be valid JSON"); }
        acceptProposal(await api.configurationImportPreview(document, catalog.revision));
      })}>Preview import</button>
    </details>
  </section>;
}
