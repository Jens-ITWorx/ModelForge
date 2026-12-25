import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, operatorSessionVersion } from "../lib/api";
import type { ManagedOperatorRole, SecretSlotCatalog, SecretSlotMutation } from "../types";
import { formatDateTime } from "../lib/format";

export function SecretSlotsPanel({ role }: { role: ManagedOperatorRole }) {
  const [catalog, setCatalog] = useState<SecretSlotCatalog | null>(null);
  const [busy, setBusy] = useState(false);
  const [locked, setLocked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState("");
  const [now, setNow] = useState(Date.now());
  const alive = useRef(false);
  const generation = useRef(operatorSessionVersion());
  const inFlight = useRef(false);
  const token = useRef<HTMLInputElement>(null);
  const current = () => alive.current && generation.current === operatorSessionVersion();
  const clearToken = () => { if (token.current) token.current.value = ""; };
  function failure(cause: unknown) {
    if (current()) setError(`${cause instanceof ApiError ? `${cause.code ?? "REQUEST_FAILED"}: ` : ""}${cause instanceof Error ? cause.message : "Geheimactie mislukt"}. Vernieuw de metadata voordat je het opnieuw probeert.`);
  }
  async function refresh() {
    if (inFlight.current || !current()) return;
    clearToken(); inFlight.current = true; setBusy(true); setError(null); setNotice(null);
    try { const next = await api.secretSlots(); if (current()) { setCatalog(next); setSelected(String(next.slot.candidate_version ?? "")); } }
    catch (cause) { failure(cause); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }
  useEffect(() => {
    alive.current = true; generation.current = operatorSessionVersion();
    void refresh();
    const timer = setInterval(() => {
      setNow(Date.now());
      if (!current()) { clearToken(); setLocked(true); setCatalog(null); }
    }, 250);
    return () => { clearToken(); alive.current = false; clearInterval(timer); };
  }, []);
  const slot = catalog?.slot;
  const candidate = slot?.versions.find((item) => String(item.version) === selected);
  const recentPass = candidate?.test_status === "passed" && candidate.tested_at !== null && now - Date.parse(candidate.tested_at) >= 0 && now - Date.parse(candidate.tested_at) < 300_000;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const value = token.current?.value ?? "";
    clearToken();
    if (!slot || !current() || inFlight.current || role !== "admin" || !slot.root_key_available) return;
    const action = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") as SecretSlotMutation["action"] | null;
    if (!action) return;
    const base = { expected_revision: slot.revision, reason: String(data.get("reason") ?? "").trim() };
    if (base.reason.length < 8) { setError("Geef een reden van minstens acht tekens op, zonder geheime gegevens."); return; }
    if (action === "revoke" && data.get("confirm_slot") !== slot.slot) { setError("Typ huggingface_control_plane om de intrekking te bevestigen."); return; }
    if ((action === "test" || action === "activate") && (!candidate || candidate.revoked_at || candidate.version !== slot.candidate_version)) { setError("Kies de huidige kandidaatversie."); return; }
    if (action === "activate" && !recentPass) { setError("Test deze kandidaat binnen vijf minuten succesvol voor de activatie."); return; }
    const body: SecretSlotMutation = action === "set" ? { ...base, action, value } : action === "revoke" ? { ...base, action, confirm_slot: slot.slot } : { ...base, action, version: Number(selected) };
    inFlight.current = true; setBusy(true); setError(null); setNotice(null);
    try {
      const next = await api.mutateSecretSlot(body);
      if (!current()) return;
      setCatalog((previous) => previous ? { ...previous, slot: next } : null);
      setSelected(String(next.candidate_version ?? ""));
      const tested = next.versions.find((item) => item.version === Number(selected));
      if (action === "test" && tested?.test_status !== "passed") setError(`Providertest mislukt: ${tested?.test_code ?? "geen geslaagd resultaat"}. Dit geeft geen toestemming voor activatie.`);
      else setNotice(action === "test" ? "Authenticatietest van het token geslaagd. Repositorytoegang en node-downloads zijn niet getest." : `${action === "set" ? "Kandidaat opgeslagen; test en activeer ze voor gebruik" : action === "activate" ? "Geactiveerd voor nieuwe aanvragen van de ModelForge-server" : "Alle beheerde versies ingetrokken"}. Wijziging geauditeerd.`);
    } catch (cause) { failure(cause); }
    finally { clearToken(); inFlight.current = false; if (current()) setBusy(false); }
  }
  if (locked) return <section className="panel"><p role="status">De Consolesessie is gewijzigd. Open het geheimbeheer opnieuw na het ontgrendelen.</p></section>;
  return <section className="panel onboarding-panel" aria-label="Geheimslots van het platform">
    <div className="operations-section-title"><h2>Geheimslots van het platform</h2><button className="standalone-action" disabled={busy} onClick={() => void refresh()}>Geheimmetadata vernieuwen</button></div>
    <p>Alleen Hugging Face-ontdekking en repositorymetadata via de ModelForge-server. De toegangssleutels voor node-downloads worden apart uitgerold.</p>
    {error && <p role="alert" className="error-banner">{error}</p>}{notice && <p role="status">{notice}</p>}{busy && <p role="status">Geheimstatus laden…</p>}
    {slot && <><p>Bron: {slot.source} · Status: {slot.state} · Revisie: {slot.revision} · Actieve versie: {slot.active_version ?? "geen"}</p>
      <p>De eerste instelling schakelt over naar beheerde modus en blokkeert ontdekking tot de activatie. Er is geen terugvaloptie naar deployment-toegangssleutels. Een bestaande actieve versie blijft werken tijdens de rotatie.</p>
      {!slot.root_key_available && <p role="status">De root-encryptiesleutel moet extern worden ingericht voordat beheerde schrijfacties mogelijk zijn. Hij kan niet via deze Console worden opgegeven.</p>}
      <ul>{slot.versions.map((version) => <li key={version.version}>Versie {version.version} · {version.revoked_at ? "ingetrokken" : version.test_status} · Sleutel-ID: {version.key_id} · Test: {version.tested_at ? formatDateTime(version.tested_at) : "niet geregistreerd"}{version.test_code ? ` · ${version.test_code}` : ""}</li>)}</ul>
      {role === "admin" ? <form onSubmit={(event) => void submit(event)} noValidate><fieldset className="onboarding-form" disabled={busy || !slot.root_key_available}>
        <legend>Hugging Face-token van de ModelForge-server beheren</legend>
        <label>Nieuw token<input ref={token} type="password" autoComplete="new-password" aria-label="Nieuw Hugging Face-token" /></label>
        <p>Alleen schrijven. Het token wordt gewist bij elke verzending, vernieuwing, vergrendeling of navigatie; het kan niet worden getoond of geëxporteerd.</p>
        <label>Kandidaatversie<select aria-label="Kandidaatversie van het geheim" value={selected} onChange={(event) => { clearToken(); setSelected(event.target.value); }}><option value="">Kies kandidaat</option>{slot.versions.map((version) => <option key={version.version} value={version.version} disabled={!!version.revoked_at || version.version !== slot.candidate_version}>Versie {version.version}{version.version !== slot.candidate_version ? " (historisch)" : ""}</option>)}</select></label>
        <label>Reden<input name="reason" aria-label="Reden voor wijziging van het geheim" maxLength={500} /></label>
        <button className="standalone-action" type="submit" value="set">Kandidaattoken opslaan</button>
        <button className="standalone-action" type="submit" value="test" disabled={!candidate || !!candidate.revoked_at}>Kandidaat testen</button>
        <button className="standalone-action" type="submit" value="activate" disabled={!recentPass || !!candidate?.revoked_at}>Kandidaat activeren</button>
        <label>Slot bevestigen om in te trekken<input name="confirm_slot" aria-label="Intrekking van het geheim bevestigen" placeholder="huggingface_control_plane" /></label>
        <button className="standalone-action" type="submit" value="revoke">Alle beheerde versies intrekken</button>
      </fieldset></form> : <p>Viewer- en operatortoegang is alleen-lezen. Een beheerder is vereist om geheimen te wijzigen.</p>}
      <h3>Door de deployment beheerde geheimen</h3><ul>{catalog.deployment_secrets.map((item) => <li key={item.key}>{item.key}: {item.configured ? "geconfigureerd" : "niet geconfigureerd"} · {item.consumer} · herstart vereist · alleen-lezen</li>)}</ul>
    </>}
  </section>;
}
