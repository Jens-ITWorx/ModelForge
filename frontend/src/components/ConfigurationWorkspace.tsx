import { SecretSlotsPanel } from "./SecretSlotsPanel";
import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, Clock3, Eye, EyeOff, RefreshCw, Search, ShieldCheck } from "lucide-react";

import { api, type ConfigurationCatalog, type ConfigurationSetting } from "../lib/api";
import { ConfigurationEditor } from "./ConfigurationEditor";
import { ManagedIdentitiesPanel } from "./ManagedIdentitiesPanel";
import { configurationSourceText, configurationValidationText } from "./configurationValidation";

type SensitivityFilter = "all" | ConfigurationSetting["sensitivity"];

function displayValue(setting: ConfigurationSetting): string {
  if (setting.sensitivity === "secret") return setting.configured ? "Configured · value hidden" : "Not configured";
  if (setting.value === null) return setting.configured ? "Configured · value unavailable" : "Not configured";
  if (typeof setting.value === "boolean") return setting.value ? "true" : "false";
  return String(setting.value);
}

function chipClass(value: string): string {
  return value.toLowerCase().replaceAll("_", "-");
}

export function ConfigurationWorkspace({ role = "admin", currentSubject }: { role?: "viewer" | "operator" | "admin"; currentSubject?: string }) {
  const [manageSecrets, setManageSecrets] = useState(false);
  const [manageIdentities, setManageIdentities] = useState(false);
  const [catalog, setCatalog] = useState<ConfigurationCatalog | null>(null);
  const [query, setQuery] = useState("");
  const [sensitivity, setSensitivity] = useState<SensitivityFilter>("all");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function refresh() {
    if (loading) return;
    setLoading(true);
    setError(null);
    try { setCatalog(await api.configurationSettings()); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Configuration catalog unavailable"); }
    finally { setLoading(false); }
  }

  useEffect(() => { void refresh(); }, []);

  const settings = useMemo(() => {
    if (!catalog) return [];
    const needle = query.trim().toLowerCase();
    return catalog.settings.filter((setting) => {
      if (sensitivity !== "all" && setting.sensitivity !== sensitivity) return false;
      if (!needle) return true;
      return [setting.key, setting.environment_variable, setting.description, setting.scope]
        .some((value) => value.toLowerCase().includes(needle));
    });
  }, [catalog, query, sensitivity]);

  const summary = useMemo(() => {
    const all = catalog?.settings ?? [];
    return {
      total: all.length,
      secrets: all.filter((item) => item.sensitivity === "secret").length,
      required: all.filter((item) => item.required_in_production).length,
      restart: all.filter((item) => item.application_mode === "restart_required").length,
    };
  }, [catalog]);

  return <div className="operations-stack">
    <section className="panel"><button className="standalone-action" type="button" aria-expanded={manageSecrets} onClick={() => setManageSecrets(!manageSecrets)}>{manageSecrets ? "Close secret management" : "Platform secret management"}</button>{manageSecrets ? <SecretSlotsPanel role={role} /> : null}</section>
    {role === "admin" ? <section className="panel"><button className="standalone-action" type="button" aria-expanded={manageIdentities} onClick={() => setManageIdentities(!manageIdentities)}>{manageIdentities ? "Close identity management" : "Manage operator identities"}</button>{manageIdentities ? <ManagedIdentitiesPanel role={role} currentSubject={currentSubject} /> : null}</section> : null}
    <section className="operations-summary" aria-label="Configuration summary">
      <article className="panel"><ShieldCheck /><span className="eyebrow">RUNTIME SETTINGS</span><h3>{summary.total}</h3><p>Typed settings in the current process contract</p></article>
      <article className="panel"><EyeOff /><span className="eyebrow">SECRET VALUES</span><h3>{summary.secrets}</h3><p>Only configured state is returned; values stay hidden</p></article>
      <article className="panel"><CheckCircle2 /><span className="eyebrow">PRODUCTION REQUIRED</span><h3>{summary.required}</h3><p>Startup-enforced production requirements</p></article>
      <article className="panel"><Clock3 /><span className="eyebrow">RESTART REQUIRED</span><h3>{summary.restart}</h3><p>No change is implied before component acknowledgement</p></article>
    </section>

    <section className="panel">
      <div className="operations-section-title">
        <div><span className="eyebrow">EFFECTIVE STATE</span><h2>Configuration catalog</h2><p>Values are backend-authoritative. Secret material is never returned by this endpoint.</p></div>
        <button className="standalone-action" onClick={() => void refresh()} disabled={loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Refreshing…" : "Refresh"}</button>
      </div>
      <div className="hardware-toolbar">
        <label><span className="eyebrow">SEARCH</span><span className="search-input"><Search size={15} /><input aria-label="Search configuration" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Setting, environment variable, description…" /></span></label>
        <label><span className="eyebrow">SENSITIVITY</span><select aria-label="Filter configuration sensitivity" value={sensitivity} onChange={(event) => setSensitivity(event.target.value as SensitivityFilter)}><option value="all">All</option><option value="public">Public</option><option value="internal">Internal</option><option value="secret">Secret</option></select></label>
      </div>
    </section>

    {error ? <div className="error-banner" role="alert"><strong>Configuration unavailable</strong><span>{error}. No defaults or healthy state are being inferred.</span></div> : null}
    {!catalog && loading ? <div className="state-card"><span className="state-spinner" />Loading effective configuration…</div> : null}
    {catalog && catalog.settings.some((setting) => setting.editable) ? <ConfigurationEditor catalog={catalog} onApplied={refresh} role={role} /> : null}
    {catalog ? <section className="operations-grid" aria-label="Configuration settings">
      {settings.map((setting) => <ConfigurationCard key={setting.key} setting={setting} settings={catalog.settings} />)}
      {!settings.length ? <div className="state-card"><Search size={18} />No configuration settings match this filter.</div> : null}
    </section> : null}
  </div>;
}

function ConfigurationCard({ setting, settings }: { setting: ConfigurationSetting; settings: ConfigurationSetting[] }) {
  const SecretIcon = setting.sensitivity === "secret" ? EyeOff : Eye;
  const validation = configurationValidationText(setting, settings);
  const defaultValue = setting.sensitivity === "secret" ? "Hidden"
    : setting.default_value === null ? "Not reported" : String(setting.default_value);
  return <article className="panel operation-card">
    <div><span className="eyebrow">{setting.scope.replaceAll("_", " ")}</span><span className={`status-chip ${chipClass(setting.sensitivity)}`}>{setting.sensitivity}</span></div>
    <h3>{setting.key}</h3>
    <code>{setting.environment_variable}</code>
    <p>{setting.description}</p>
    <div className="property-grid compact">
      <div className="property"><span>Effective value</span><strong><SecretIcon size={14} /> {displayValue(setting)}</strong></div>
      <div className="property"><span>Default value</span><strong>{defaultValue}</strong></div>
      <div className="property"><span>Source</span><strong>{configurationSourceText(setting.source)}</strong></div>
      <div className="property"><span>Application</span><strong>{setting.application_mode.replaceAll("_", " ")}</strong></div>
      <div className="property"><span>Production</span><strong>{setting.required_in_production ? "required" : "optional"}</strong></div>
      <div className="property"><span>Editability</span><strong>{setting.editable ? "editable" : "read only"}</strong></div>
      <div className="property"><span>Configured</span><strong>{setting.configured ? "yes" : "no"}</strong></div>
      {validation ? <div className="property configuration-validation-property"><span>Validation</span><strong>{validation}</strong></div> : null}
    </div>
  </article>;
}
