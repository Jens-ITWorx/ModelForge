import { SecretSlotsPanel } from "./SecretSlotsPanel";
import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, Clock3, Eye, EyeOff, RefreshCw, Search, ShieldCheck } from "lucide-react";

import { api, type ConfigurationCatalog, type ConfigurationSetting } from "../lib/api";
import { ConfigurationEditor } from "./ConfigurationEditor";
import { ManagedIdentitiesPanel } from "./ManagedIdentitiesPanel";
import { configurationSourceText, configurationValidationText } from "./configurationValidation";

type SensitivityFilter = "all" | ConfigurationSetting["sensitivity"];

function displayValue(setting: ConfigurationSetting): string {
  if (setting.sensitivity === "secret") return setting.configured ? "Geconfigureerd · waarde verborgen" : "Niet geconfigureerd";
  if (setting.value === null) return setting.configured ? "Geconfigureerd · waarde niet beschikbaar" : "Niet geconfigureerd";
  if (typeof setting.value === "boolean") return setting.value ? "waar" : "onwaar";
  return String(setting.value);
}

const sensitivityLabels: Record<ConfigurationSetting["sensitivity"], string> = { public: "openbaar", internal: "intern", secret: "geheim" };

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
    catch (cause) { setError(cause instanceof Error ? cause.message : "Configuratiecatalogus niet beschikbaar"); }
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
    <section className="panel"><button className="standalone-action" type="button" aria-expanded={manageSecrets} onClick={() => setManageSecrets(!manageSecrets)}>{manageSecrets ? "Geheimbeheer sluiten" : "Geheimbeheer van het platform"}</button>{manageSecrets ? <SecretSlotsPanel role={role} /> : null}</section>
    {role === "admin" ? <section className="panel"><button className="standalone-action" type="button" aria-expanded={manageIdentities} onClick={() => setManageIdentities(!manageIdentities)}>{manageIdentities ? "Identiteitsbeheer sluiten" : "Operator-identiteiten beheren"}</button>{manageIdentities ? <ManagedIdentitiesPanel role={role} currentSubject={currentSubject} /> : null}</section> : null}
    <section className="operations-summary" aria-label="Configuratieoverzicht">
      <article className="panel"><ShieldCheck /><span className="eyebrow">Runtime-instellingen</span><h3>{summary.total}</h3><p>Getypeerde instellingen in het huidige proces-contract</p></article>
      <article className="panel"><EyeOff /><span className="eyebrow">Geheime waarden</span><h3>{summary.secrets}</h3><p>Enkel de geconfigureerde status wordt teruggegeven; waarden blijven verborgen</p></article>
      <article className="panel"><CheckCircle2 /><span className="eyebrow">Vereist in productie</span><h3>{summary.required}</h3><p>Bij het opstarten afgedwongen productievereisten</p></article>
      <article className="panel"><Clock3 /><span className="eyebrow">Herstart vereist</span><h3>{summary.restart}</h3><p>Er wordt geen wijziging aangenomen vóór bevestiging door het onderdeel</p></article>
    </section>

    <section className="panel">
      <div className="operations-section-title">
        <div><span className="eyebrow">Effectieve stand</span><h2>Configuratiecatalogus</h2><p>Waarden komen gezaghebbend van de backend. Geheim materiaal wordt nooit door dit endpoint teruggegeven.</p></div>
        <button className="standalone-action" onClick={() => void refresh()} disabled={loading}><RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Vernieuwen…" : "Vernieuwen"}</button>
      </div>
      <div className="hardware-toolbar">
        <label><span className="eyebrow">Zoeken</span><span className="search-input"><Search size={15} /><input aria-label="Configuratie doorzoeken" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Instelling, omgevingsvariabele, beschrijving…" /></span></label>
        <label><span className="eyebrow">Gevoeligheid</span><select aria-label="Configuratie filteren op gevoeligheid" value={sensitivity} onChange={(event) => setSensitivity(event.target.value as SensitivityFilter)}><option value="all">Alle</option><option value="public">Openbaar</option><option value="internal">Intern</option><option value="secret">Geheim</option></select></label>
      </div>
    </section>

    {error ? <div className="error-banner" role="alert"><strong>Configuratie niet beschikbaar</strong><span>{error}. Er worden geen standaardwaarden of gezonde status afgeleid.</span></div> : null}
    {!catalog && loading ? <div className="state-card"><span className="state-spinner" />Effectieve configuratie laden…</div> : null}
    {catalog && catalog.settings.some((setting) => setting.editable) ? <ConfigurationEditor catalog={catalog} onApplied={refresh} role={role} /> : null}
    {catalog ? <section className="operations-grid" aria-label="Configuratie-instellingen">
      {settings.map((setting) => <ConfigurationCard key={setting.key} setting={setting} settings={catalog.settings} />)}
      {!settings.length ? <div className="state-card"><Search size={18} />Geen configuratie-instellingen komen overeen met dit filter.</div> : null}
    </section> : null}
  </div>;
}

function ConfigurationCard({ setting, settings }: { setting: ConfigurationSetting; settings: ConfigurationSetting[] }) {
  const SecretIcon = setting.sensitivity === "secret" ? EyeOff : Eye;
  const validation = configurationValidationText(setting, settings);
  const defaultValue = setting.sensitivity === "secret" ? "Verborgen"
    : setting.default_value === null ? "Niet gemeld" : String(setting.default_value);
  return <article className="panel operation-card">
    <div><span className="eyebrow">{setting.scope === "control_plane" ? "ModelForge-server" : String(setting.scope).replaceAll("_", " ")}</span><span className={`status-chip ${chipClass(setting.sensitivity)}`}>{sensitivityLabels[setting.sensitivity]}</span></div>
    <h3>{setting.key}</h3>
    <code>{setting.environment_variable}</code>
    <p>{setting.description}</p>
    <div className="property-grid compact">
      <div className="property"><span>Effectieve waarde</span><strong><SecretIcon size={14} /> {displayValue(setting)}</strong></div>
      <div className="property"><span>Standaardwaarde</span><strong>{defaultValue}</strong></div>
      <div className="property"><span>Bron</span><strong>{configurationSourceText(setting.source)}</strong></div>
      <div className="property"><span>Toepassing</span><strong>{setting.application_mode === "restart_required" ? "herstart vereist" : "dynamisch"}</strong></div>
      <div className="property"><span>Productie</span><strong>{setting.required_in_production ? "vereist" : "optioneel"}</strong></div>
      <div className="property"><span>Bewerkbaarheid</span><strong>{setting.editable ? "bewerkbaar" : "alleen-lezen"}</strong></div>
      <div className="property"><span>Geconfigureerd</span><strong>{setting.configured ? "ja" : "nee"}</strong></div>
      {validation ? <div className="property configuration-validation-property"><span>Validatie</span><strong>{validation}</strong></div> : null}
    </div>
  </article>;
}
