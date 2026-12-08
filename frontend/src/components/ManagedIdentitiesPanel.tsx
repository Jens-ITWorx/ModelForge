import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, ApiError, operatorSessionDeadline, operatorSessionVersion } from "../lib/api";
import type { ManagedOperatorCatalog, ManagedOperatorChanged, ManagedOperatorIssued, ManagedOperatorRole } from "../types";

type Action = "issue" | "edit" | "rotate" | "revoke";
const date = (value: string | null) => value ? new Date(value).toLocaleString() : "not recorded";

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
    setError(`${code ? `${code}: ` : ""}${cause instanceof Error ? cause.message : "Identity operation failed"}`);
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
      setError("At least 120 seconds of verified key and Console session lifetime are required to save a replacement safely. If the Console lock is near, lock and unlock again before rotating. If the key itself is expiring, ask another administrator or use deployment recovery; unlocking cannot extend key expiry.");
      return;
    }
    if (action === "rotate" && rotatingSelf && Number(data.get("overlap_seconds")) < 120) {
      setError("Rotating this Console credential requires at least 120 seconds of overlap to save the replacement key safely.");
      return;
    }
    inFlight.current = true; setBusy(true); setRevealed(null); setError(null); setNotice(null);
    try {
      let result: ManagedOperatorChanged | ManagedOperatorIssued;
      if (action === "issue") {
        result = await api.issueManagedOperator({ slug: String(data.get("slug")), role: catalog.initialized ? data.get("role") as ManagedOperatorRole : "admin", expires_in_days, expected_revision: catalog.revision, reason });
      } else {
        if (!identity) throw new Error("Select an identity and refresh before making changes.");
        if (action === "rotate") result = await api.rotateManagedOperator(identity.slug, { expected_version: identity.version, expires_in_days, overlap_seconds: Number(data.get("overlap_seconds")), reason });
        else if (action === "revoke") result = await api.revokeManagedOperator(identity.slug, { expected_version: identity.version, confirm_subject: String(data.get("confirm_subject")), reason });
        else result = await api.updateManagedOperator(identity.slug, { expected_version: identity.version, role: data.get("role") as ManagedOperatorRole, enabled: data.get("enabled") === "on", reason });
      }
      if (!current()) return;
      setCatalog((previous) => previous ? { ...previous, initialized: true, revision: result.revision, identities: [...previous.identities.filter((item) => item.slug !== result.identity.slug), result.identity] } : previous);
      setNotice("Identity change accepted and audited.");
      if ("one_time_key" in result) {
        setRevealed(result);
        setNotice("Key issued and audited. Save it before refreshing or leaving this view.");
        form.reset();
        return;
      }
      form.reset();
      // Issued credentials use the response snapshot above: a follow-up authenticated read
      // could invalidate the current session before its replacement can be saved.
      try { const next = await api.managedOperators(); if (current()) setCatalog(next); }
      catch (cause) { if (current()) { setNotice("Change accepted. Refresh failed; inspect the error and refresh before another change."); failure(cause); } }
    } catch (cause) { failure(cause); }
    finally { inFlight.current = false; if (current()) setBusy(false); }
  }

  if (role !== "admin") return <section className="panel"><h2>Operator identities</h2><p>Administrator access is required to manage identities.</p></section>;
  if (locked) return <section className="panel"><p role="status">The Console session changed. Reopen identity management after unlocking.</p></section>;
  return <section className="panel onboarding-panel managed-identity-panel" aria-label="Manage operator identities">
    <div className="operations-section-title"><div><h2>Operator identities</h2><p>Manage named human access. Deployment credentials are configured separately.</p></div><button className="standalone-action" type="button" disabled={busy || revealed !== null} onClick={() => void refresh()}>Refresh identities</button></div>
    {busy ? <p role="status">Updating identity state…</p> : null}
    {error ? <p role="alert" className="error-banner">{error} Refresh the current state before retrying a conflict.</p> : null}
    {notice ? <p role="status">{notice}</p> : null}
    {revealed ? <section className="panel" aria-label="One-time operator key"><h3>Save this key now</h3><p>For {revealed.identity.subject}. Shown once, hidden after 60 seconds or your next action. Store it securely before leaving this view.</p>{(!currentSubject || currentSubject === revealed.identity.subject) ? <p>After saving, lock the Console and enter the new key in Operator API key to unlock before the previous key overlap ends.</p> : null}<textarea aria-label="One-time operator key" readOnly value={revealed.one_time_key} autoComplete="off" spellCheck={false} /><button className="standalone-action" type="button" onClick={() => setRevealed(null)}>I saved the key — hide</button></section> : null}
    {catalog ? <>
      <p>Registry revision {catalog.revision}. {catalog.initialized ? "Changes use the current identity version." : "Create an administrator first to initialize managed access."} The API protects the last administrator.</p>
      <fieldset className="onboarding-form" disabled={busy}><legend>Managed access</legend>
        <button className="standalone-action" type="button" onClick={() => choose("issue", "")}>Issue new identity</button>
        {catalog.identities.length ? <label>Managed identity<select value={selected} onChange={(event) => choose("edit", event.target.value)}><option value="">Select identity</option>{catalog.identities.map((item) => <option key={item.slug} value={item.slug}>{item.subject} · {item.role} · {item.enabled ? "enabled" : "disabled"}</option>)}</select></label> : <p>No managed identities yet.</p>}
        {identity ? <div className="lifecycle-actions"><button className="standalone-action" type="button" onClick={() => choose("edit")}>Edit access</button><button className="standalone-action" type="button" onClick={() => choose("rotate")}>Rotate key</button><button className="standalone-action" type="button" onClick={() => choose("revoke")}>Revoke credentials</button></div> : null}
      </fieldset>
      {identity ? <article className="panel"><h3>{identity.subject}</h3><p>Managed · {identity.role} · {identity.enabled ? "enabled" : "disabled"} · version {identity.version} · created {date(identity.created_at)}</p>
        <h4>Recent credentials</h4><p>Latest ten records. Plaintext cannot be retrieved.</p>
        {identity.credentials.map((credential) => <div key={credential.id}><code>{credential.id}</code><p>{credential.revoked_at ? "Revoked" : !credential.activated ? "Quarantined: administrator recovery rotation required" : credential.usable ? "Usable" : "Unavailable"} · expires {date(credential.expires_at)} · revoked {date(credential.revoked_at)} · superseded {date(credential.superseded_at)} · last used {date(credential.last_used_at)}</p></div>)}
      </article> : null}
      {action === "issue" || identity ? <form key={`${action}-${selected}-${identity?.version ?? catalog.revision}`} onSubmit={(event) => void submit(event)} onChange={() => setRevealed(null)} className="onboarding-form">
        <fieldset disabled={busy}><legend>{action === "issue" ? "Issue identity" : action === "edit" ? "Edit access" : action === "rotate" ? "Rotate credential" : "Revoke all credentials"}</legend>
          {action === "issue" ? <label>Identity slug<input name="slug" required pattern="[a-z][a-z0-9-]*" maxLength={63} autoComplete="off" /></label> : null}
          {action === "issue" || action === "edit" ? <label>Identity role<select name="role" defaultValue={action === "issue" ? catalog.initialized ? "viewer" : "admin" : identity?.role} disabled={action === "issue" && !catalog.initialized}><option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Administrator</option></select></label> : null}
          {action === "edit" ? <label className="managed-identity-toggle"><input type="checkbox" name="enabled" defaultChecked={identity?.enabled} />Identity enabled</label> : null}
          {action === "issue" || action === "rotate" ? <label>Key lifetime (days)<input name="expires_in_days" type="number" min={1} max={365} defaultValue={30} required /></label> : null}
          {action === "rotate" ? <><label>Previous key overlap (seconds)<input name="overlap_seconds" type="number" min={rotatingSelf ? 120 : 0} max={900} defaultValue={rotatingSelf ? 120 : 0} required /></label><p>{rotatingSelf ? "This may be your Console credential. Keep at least 120 seconds of overlap, save the new key, then lock and unlock with it. The key is visible for 60 seconds." : "Zero ends previous key access immediately. Allow overlap if the operator needs time to switch credentials."}</p></> : null}
          {action === "revoke" ? <><p>Revokes every credential for {identity?.subject}. Existing sessions will lose access on their next protected request.</p><label>Type {identity?.subject} to confirm<input name="confirm_subject" autoComplete="off" required pattern={identity?.subject} /></label></> : null}
          <label>Reason<textarea name="reason" required minLength={8} maxLength={500} /></label>
          <button className="standalone-action" type="submit">{action === "issue" ? "Issue one-time key" : action === "edit" ? "Save access" : action === "rotate" ? "Rotate and reveal key" : "Confirm credential revocation"}</button>
        </fieldset>
      </form> : null}
      <section aria-label="Deployment identities"><h3>Deployment identities</h3><p>Read-only configuration. Rotation and removal use the deployment process.</p>{catalog.deployment_identities.length ? catalog.deployment_identities.map((item) => <p key={item.credential_id}><strong>{item.subject}</strong> · deployment · {item.role} · <code>{item.credential_id}</code> · expires {date(item.expires_at)}</p>) : <p>No named deployment credentials reported.</p>}</section>
    </> : null}
  </section>;
}
