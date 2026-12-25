import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, operatorSessionDeadline, operatorSessionVersion } from "../lib/api";
import type { ManagedOperatorCatalog, ManagedOperatorChanged, ManagedOperatorIssued, ManagedOperatorRole } from "../types";
import { formatDateTime } from "../lib/format";

type Action = "issue" | "edit" | "rotate" | "revoke";
const date = (value: string | null) => value ? formatDateTime(value) : "niet geregistreerd";

export function ManagedIdentitiesPanel({ role, currentSubject }: { role: ManagedOperatorRole; currentSubject?: string }) {
  const [catalog, setCatalog] = useState<ManagedOperatorCatalog | null>(null);
  const [selected, setSelected] = useState("");
  const [action, setAction] = useState<Action>("issue");
  const [busy, setBusy] = useState(false);
  const [locked, setLocked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [revealed, setRevealed] = useState<ManagedOperatorIssued | null>(null);
  const alive = useRef(false);
  const inFlight = useRef(false);
  const generation = useRef(operatorSessionVersion());
  const current = () => alive.current && generation.current === operatorSessionVersion();
  const identity = catalog?.identities.find((item) => item.slug === selected);
  const rotatingSelf = !currentSubject || currentSubject === identity?.subject;

  useEffect(() => {
    alive.current = true;
    generation.current = operatorSessionVersion();
    if (role === "admin") void refresh();
    const timer = setInterval(() => {
      if (generation.current !== operatorSessionVersion()) {
        setRevealed(null); setCatalog(null); setLocked(true);
      }
    }, 250);
    return () => { alive.current = false; clearInterval(timer); };
  }, [role]);
  useEffect(() => {
    if (!revealed) return;
    const timer = setTimeout(() => setRevealed(null), 60_000);
    return () => clearTimeout(timer);
  }, [revealed]);

  function failure(cause: unknown) {
    if (!current()) return;
    const code = cause instanceof ApiError ? cause.code : undefined;
    setError(`${code ? `${code}: ` : ""}${cause instanceof Error ? cause.message : "Identiteitsactie mislukt"}`);
  }
  async function refresh() {
    if (inFlight.current || role !== "admin" || locked) return;
    inFlight.current = true; setBusy(true); setRevealed(null); setError(null); setNotice(null);
    try {
      const next = await api.managedOperators();
      if (current()) setCatalog(next);
    } catch (cause) { failure(cause); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }
  function choose(next: Action, slug = selected) {
    setRevealed(null); setNotice(null); setError(null); setAction(next); setSelected(slug);
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current || !catalog || !current() || role !== "admin" || locked) return;
    const form = event.currentTarget;
    if (!form.checkValidity()) { form.reportValidity(); return; }
    const data = new FormData(form);
    const reason = String(data.get("reason") ?? "").trim();
    const expires_in_days = Number(data.get("expires_in_days"));
    if (action === "rotate" && rotatingSelf && operatorSessionDeadline() - Date.now() < 120_000) {
      setRevealed(null);
      setError("Er is minstens 120 seconden geverifieerde sleutel- en Consolesessieduur nodig om een vervangende sleutel veilig op te slaan. Staat de Consolevergrendeling bijna aan, vergrendel dan opnieuw en ontgrendel voor je roteert. Verloopt de sleutel zelf, vraag dan een andere beheerder of gebruik deployment-herstel; ontgrendelen kan de geldigheid van de sleutel niet verlengen.");
      return;
    }
    if (action === "rotate" && rotatingSelf && Number(data.get("overlap_seconds")) < 120) {
      setError("Voor het roteren van deze Console-toegangssleutel is minstens 120 seconden overlap nodig om de vervangende sleutel veilig op te slaan.");
      return;
    }
    inFlight.current = true; setBusy(true); setRevealed(null); setError(null); setNotice(null);
    try {
      let result: ManagedOperatorChanged | ManagedOperatorIssued;
      if (action === "issue") {
        result = await api.issueManagedOperator({ slug: String(data.get("slug")), role: catalog.initialized ? data.get("role") as ManagedOperatorRole : "admin", expires_in_days, expected_revision: catalog.revision, reason });
      } else {
        if (!identity) throw new Error("Kies een identiteit en vernieuw voordat je wijzigingen aanbrengt.");
        if (action === "rotate") result = await api.rotateManagedOperator(identity.slug, { expected_version: identity.version, expires_in_days, overlap_seconds: Number(data.get("overlap_seconds")), reason });
        else if (action === "revoke") result = await api.revokeManagedOperator(identity.slug, { expected_version: identity.version, confirm_subject: String(data.get("confirm_subject")), reason });
        else result = await api.updateManagedOperator(identity.slug, { expected_version: identity.version, role: data.get("role") as ManagedOperatorRole, enabled: data.get("enabled") === "on", reason });
      }
      if (!current()) return;
      setCatalog((previous) => previous ? { ...previous, initialized: true, revision: result.revision, identities: [...previous.identities.filter((item) => item.slug !== result.identity.slug), result.identity] } : previous);
      setNotice("Identiteitswijziging aanvaard en geauditeerd.");
      if ("one_time_key" in result) {
        setRevealed(result);
        setNotice("Sleutel uitgegeven en geauditeerd. Sla hem op voordat je vernieuwt of deze weergave verlaat.");
        form.reset();
        return;
      }
      form.reset();
      // Issued credentials use the response snapshot above: a follow-up authenticated read
      // could invalidate the current session before its replacement can be saved.
      try { const next = await api.managedOperators(); if (current()) setCatalog(next); }
      catch (cause) { if (current()) { setNotice("Wijziging aanvaard. Vernieuwen is mislukt; bekijk de fout en vernieuw voor je nog een wijziging doet."); failure(cause); } }
    } catch (cause) { failure(cause); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }

  if (role !== "admin") return <section className="panel"><h2>Operator-identiteiten</h2><p>Beheerderstoegang is vereist om identiteiten te beheren.</p></section>;
  if (locked) return <section className="panel"><p role="status">De Consolesessie is gewijzigd. Open het identiteitsbeheer opnieuw na het ontgrendelen.</p></section>;
  return <section className="panel onboarding-panel managed-identity-panel" aria-label="Operator-identiteiten beheren">
    <div className="operations-section-title"><div><h2>Operator-identiteiten</h2><p>Beheer benoemde menselijke toegang. Deployment-toegangssleutels worden apart geconfigureerd.</p></div><button className="standalone-action" type="button" disabled={busy || revealed !== null} onClick={() => void refresh()}>Identiteiten vernieuwen</button></div>
    {busy ? <p role="status">Identiteitsstatus bijwerken…</p> : null}
    {error ? <p role="alert" className="error-banner">{error} Vernieuw de huidige status voordat je een conflict opnieuw probeert.</p> : null}
    {notice ? <p role="status">{notice}</p> : null}
    {revealed ? <section className="panel" aria-label="Eenmalige operatorsleutel"><h3>Sla deze sleutel nu op</h3><p>Voor {revealed.identity.subject}. Eenmalig getoond en verborgen na 60 seconden of je volgende actie. Bewaar de sleutel veilig voor je deze weergave verlaat.</p>{(!currentSubject || currentSubject === revealed.identity.subject) ? <p>Vergrendel na het opslaan de Console en voer de nieuwe sleutel in bij Operator API key om te ontgrendelen voor de overlap van de vorige sleutel eindigt.</p> : null}<textarea aria-label="Eenmalige operatorsleutel" readOnly value={revealed.one_time_key} autoComplete="off" spellCheck={false} /><button className="standalone-action" type="button" onClick={() => setRevealed(null)}>Ik heb de sleutel opgeslagen — verbergen</button></section> : null}
    {catalog ? <>
      <p>Registerrevisie {catalog.revision}. {catalog.initialized ? "Wijzigingen gebruiken de huidige identiteitsversie." : "Maak eerst een beheerder aan om beheerde toegang te initialiseren."} De API beschermt de laatste beheerder.</p>
      <fieldset className="onboarding-form" disabled={busy}><legend>Beheerde toegang</legend>
        <button className="standalone-action" type="button" onClick={() => choose("issue", "")}>Nieuwe identiteit uitgeven</button>
        {catalog.identities.length ? <label>Beheerde identiteit<select value={selected} onChange={(event) => choose("edit", event.target.value)}><option value="">Kies identiteit</option>{catalog.identities.map((item) => <option key={item.slug} value={item.slug}>{item.subject} · {item.role} · {item.enabled ? "ingeschakeld" : "uitgeschakeld"}</option>)}</select></label> : <p>Nog geen beheerde identiteiten.</p>}
        {identity ? <div className="lifecycle-actions"><button className="standalone-action" type="button" onClick={() => choose("edit")}>Toegang bewerken</button><button className="standalone-action" type="button" onClick={() => choose("rotate")}>Sleutel roteren</button><button className="standalone-action" type="button" onClick={() => choose("revoke")}>Toegangssleutels intrekken</button></div> : null}
      </fieldset>
      {identity ? <article className="panel"><h3>{identity.subject}</h3><p>Beheerd · {identity.role} · {identity.enabled ? "ingeschakeld" : "uitgeschakeld"} · versie {identity.version} · aangemaakt {date(identity.created_at)}</p>
        <h4>Recente toegangssleutels</h4><p>Laatste tien records. De leesbare sleutel kan niet worden opgehaald.</p>
        {identity.credentials.map((credential) => <div key={credential.id}><code>{credential.id}</code><p>{credential.revoked_at ? "Ingetrokken" : !credential.activated ? "In quarantaine: herstelrotatie door een beheerder vereist" : credential.usable ? "Bruikbaar" : "Niet beschikbaar"} · verloopt {date(credential.expires_at)} · ingetrokken {date(credential.revoked_at)} · vervangen {date(credential.superseded_at)} · laatst gebruikt {date(credential.last_used_at)}</p></div>)}
      </article> : null}
      {action === "issue" || identity ? <form key={`${action}-${selected}-${identity?.version ?? catalog.revision}`} onSubmit={(event) => void submit(event)} onChange={() => setRevealed(null)} className="onboarding-form">
        <fieldset disabled={busy}><legend>{action === "issue" ? "Identiteit uitgeven" : action === "edit" ? "Toegang bewerken" : action === "rotate" ? "Toegangssleutel roteren" : "Alle toegangssleutels intrekken"}</legend>
          {action === "issue" ? <label>Identiteitscode<input name="slug" required pattern="[a-z][a-z0-9-]*" maxLength={63} autoComplete="off" /></label> : null}
          {action === "issue" || action === "edit" ? <label>Identiteitsrol<select name="role" defaultValue={action === "issue" ? catalog.initialized ? "viewer" : "admin" : identity?.role} disabled={action === "issue" && !catalog.initialized}><option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Beheerder</option></select></label> : null}
          {action === "edit" ? <label className="managed-identity-toggle"><input type="checkbox" name="enabled" defaultChecked={identity?.enabled} />Identiteit ingeschakeld</label> : null}
          {action === "issue" || action === "rotate" ? <label>Geldigheid van de sleutel (dagen)<input name="expires_in_days" type="number" min={1} max={365} defaultValue={30} required /></label> : null}
          {action === "rotate" ? <><label>Overlap van de vorige sleutel (seconden)<input name="overlap_seconds" type="number" min={rotatingSelf ? 120 : 0} max={900} defaultValue={rotatingSelf ? 120 : 0} required /></label><p>{rotatingSelf ? "Dit kan je Console-toegangssleutel zijn. Houd minstens 120 seconden overlap aan, sla de nieuwe sleutel op en vergrendel en ontgrendel dan met die sleutel. De sleutel is 60 seconden zichtbaar." : "Nul beëindigt de toegang van de vorige sleutel meteen. Laat overlap toe als de operator tijd nodig heeft om van sleutel te wisselen."}</p></> : null}
          {action === "revoke" ? <><p>Trekt elke toegangssleutel van {identity?.subject} in. Bestaande sessies verliezen toegang bij hun volgende beschermde aanvraag.</p><label>Typ {identity?.subject} om te bevestigen<input name="confirm_subject" autoComplete="off" required pattern={identity?.subject} /></label></> : null}
          <label>Reden<textarea name="reason" required minLength={8} maxLength={500} /></label>
          <button className="standalone-action" type="submit">{action === "issue" ? "Eenmalige sleutel uitgeven" : action === "edit" ? "Toegang opslaan" : action === "rotate" ? "Roteren en sleutel tonen" : "Intrekking van toegangssleutels bevestigen"}</button>
        </fieldset>
      </form> : null}
      <section aria-label="Deployment-identiteiten"><h3>Deployment-identiteiten</h3><p>Alleen-lezen configuratie. Rotatie en verwijdering verlopen via het deployment-proces.</p>{catalog.deployment_identities.length ? catalog.deployment_identities.map((item) => <p key={item.credential_id}><strong>{item.subject}</strong> · deployment · {item.role} · <code>{item.credential_id}</code> · verloopt {date(item.expires_at)}</p>) : <p>Geen benoemde deployment-toegangssleutels gemeld.</p>}</section>
    </> : null}
  </section>;
}
