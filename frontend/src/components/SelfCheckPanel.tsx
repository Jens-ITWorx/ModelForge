import { useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock3, RefreshCw, ShieldCheck } from "lucide-react";

import { api, type SelfCheckReport, type SelfCheckStatus } from "../lib/api";
import { formatDateTime } from "../lib/format";

function statusLabel(status: SelfCheckStatus): string {
  return status === "pass" ? "In orde" : status === "warn" ? "Waarschuwing" : status === "fail" ? "Mislukt" : "Onbekend";
}

function statusClass(status: SelfCheckStatus): string {
  return status === "pass" ? "ready" : status === "warn" ? "stale" : status === "fail" ? "error" : "unknown";
}

export function SelfCheckPanel({ token }: { token: string }) {
  const [report, setReport] = useState<SelfCheckReport | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function runSelfCheck() {
    if (!token || running) return;
    setRunning(true);
    setError(null);
    try { setReport(await api.selfCheck(token)); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Zelftest niet beschikbaar"); }
    finally { setRunning(false); }
  }

  const counts = useMemo(() => {
    const values = report?.checks ?? [];
    return {
      pass: values.filter((item) => item.status === "pass").length,
      warn: values.filter((item) => item.status === "warn").length,
      fail: values.filter((item) => item.status === "fail").length,
      unknown: values.filter((item) => item.status === "unknown").length,
    };
  }, [report]);

  return <section aria-busy={running}>
    <div className="operations-section-title">
      <div>
        <span className="eyebrow">Passieve diagnose</span>
        <h2>Zelftest van het platform</h2>
        <p>Er draaien enkel begrensde controles die alleen lezen. Er wordt geen herstelactie of schrijfprobe uitgevoerd.</p>
        <section aria-label="Bereik en grenzen van de zelftest">
          <ul>
            <li>De actualiteit van rekennodes weerspiegelt opgeslagen heartbeatgegevens.</li>
            <li>De schedulercontrole beoordeelt beleid en acceleratorinvoer; ze test de feitelijke plaatsing niet.</li>
            <li>De back-upstatus gebruikt metadata; payloadhashes worden niet opnieuw gecontroleerd.</li>
            <li>Opslagroots worden niet met een schrijfprobe getest.</li>
            <li>Controles van toegangsgegevens bekijken metadata en kunnen de geldigheid van een token niet vaststellen.</li>
          </ul>
          <p>Onbekend is niet In orde: de probe kon geen bewijs vaststellen.</p>
        </section>
      </div>
      <button type="button" className="standalone-action" disabled={!token || running} onClick={() => void runSelfCheck()}>
        <RefreshCw size={15} className={running ? "spin" : ""} />{running ? "Controleren…" : report ? "Opnieuw uitvoeren" : "Zelftest uitvoeren"}
      </button>
    </div>

    {error ? <div className="error-banner" role="alert"><strong>Zelftest niet beschikbaar</strong><span>{error}. {report ? `Het getoonde rapport van ${formatDateTime(report.observed_at)} is niet bijgewerkt.` : "Er wordt geen gezonde status afgeleid."}</span></div> : null}
    {!report && !running && !error ? <div className="state-card"><ShieldCheck size={18} />De zelftest is in deze operatorsessie nog niet uitgevoerd.</div> : null}
    {running ? <div className="state-card" role="status" aria-live="polite"><span className="state-spinner" />Begrensde diagnose (alleen lezen) verzamelen…</div> : null}

    {report ? <>
      <section className="operations-summary" aria-label="Samenvatting zelftest">
        <article className="panel"><ShieldCheck /><span className="eyebrow">Totaal · {report.read_only ? "alleen lezen" : "alleen lezen niet bevestigd"}</span><h3>{report.overall.toUpperCase()}</h3><p>Waargenomen op {formatDateTime(report.observed_at)}</p></article>
        <article className="panel"><CheckCircle2 /><span className="eyebrow">In orde</span><h3>{counts.pass}</h3><p>Controles met positief waargenomen bewijs</p></article>
        <article className="panel"><AlertTriangle /><span className="eyebrow">Waarschuwing / mislukt</span><h3>{counts.warn + counts.fail}</h3><p>{counts.fail} blokkerende fout{counts.fail === 1 ? "" : "en"}</p></article>
        <article className="panel"><Clock3 /><span className="eyebrow">Onbekend</span><h3>{counts.unknown}</h3><p>Bewijs dat de probe niet kon vaststellen</p></article>
      </section>
      <section className="operations-grid" aria-label="Resultaten zelftest">
        {report.checks.map((check) => <article className="panel operation-card" key={check.key} aria-labelledby={`self-check-${check.key}-title`}>
          <div><span className="eyebrow">{check.key.replaceAll("_", " ")}</span><span className={`status-chip ${statusClass(check.status)}`}>{statusLabel(check.status)}</span></div>
          <h3 id={`self-check-${check.key}-title`}>{check.label}</h3>
          <p>{check.summary}</p>
          {check.detail ? <small>{check.detail}</small> : null}
          {Object.keys(check.evidence).length ? <details><summary>Bewijs</summary><pre>{JSON.stringify(check.evidence, null, 2)}</pre></details> : null}
          <section aria-label={`Volgende actie voor ${check.label}`}>
            <span className="eyebrow">Volgende actie</span>
            <p><strong>{check.next_action.code.replaceAll("_", " ").toUpperCase()}</strong></p>
            <p>{check.next_action.summary}</p>
          </section>
        </article>)}
      </section>
    </> : null}
  </section>;
}
