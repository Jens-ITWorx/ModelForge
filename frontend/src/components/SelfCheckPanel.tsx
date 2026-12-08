import { useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, Clock3, RefreshCw, ShieldCheck } from "lucide-react";

import { api, type SelfCheckReport, type SelfCheckStatus } from "../lib/api";

function statusLabel(status: SelfCheckStatus): string {
  return status === "pass" ? "PASS" : status === "warn" ? "WARN" : status === "fail" ? "FAIL" : "UNKNOWN";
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
    catch (cause) { setError(cause instanceof Error ? cause.message : "Self Check unavailable"); }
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
        <span className="eyebrow">PASSIVE DIAGNOSTICS</span>
        <h2>Platform Self Check</h2>
        <p>Only bounded, read-only checks run. No repair action or write probe is performed.</p>
        <section aria-label="Self Check probe scope and limits">
          <ul>
            <li>Node freshness reflects stored heartbeat data.</li>
            <li>The scheduler check reviews policy and accelerator inputs; it does not test actual placement.</li>
            <li>Backup status uses metadata; payload hashes are not rechecked.</li>
            <li>Storage roots are not write-probed.</li>
            <li>Credential checks inspect metadata and cannot establish token validity.</li>
          </ul>
          <p>UNKNOWN is not PASS: the probe could not establish evidence.</p>
        </section>
      </div>
      <button type="button" className="standalone-action" disabled={!token || running} onClick={() => void runSelfCheck()}>
        <RefreshCw size={15} className={running ? "spin" : ""} />{running ? "Checking…" : report ? "Run again" : "Run self-check"}
      </button>
    </div>

    {error ? <div className="error-banner" role="alert"><strong>Self Check unavailable</strong><span>{error}. {report ? `The displayed report from ${new Date(report.observed_at).toLocaleString()} was not updated.` : "No healthy state is inferred."}</span></div> : null}
    {!report && !running && !error ? <div className="state-card"><ShieldCheck size={18} />Self Check has not been run in this operator session.</div> : null}
    {running ? <div className="state-card" role="status" aria-live="polite"><span className="state-spinner" />Collecting bounded read-only diagnostics…</div> : null}

    {report ? <>
      <section className="operations-summary" aria-label="Self Check summary">
        <article className="panel"><ShieldCheck /><span className="eyebrow">OVERALL · {report.read_only ? "READ ONLY" : "READ-ONLY NOT CONFIRMED"}</span><h3>{report.overall.toUpperCase()}</h3><p>Observed {new Date(report.observed_at).toLocaleString()}</p></article>
        <article className="panel"><CheckCircle2 /><span className="eyebrow">PASS</span><h3>{counts.pass}</h3><p>Checks with positive observed evidence</p></article>
        <article className="panel"><AlertTriangle /><span className="eyebrow">WARN / FAIL</span><h3>{counts.warn + counts.fail}</h3><p>{counts.fail} blocking failure{counts.fail === 1 ? "" : "s"}</p></article>
        <article className="panel"><Clock3 /><span className="eyebrow">UNKNOWN</span><h3>{counts.unknown}</h3><p>Evidence the probe could not establish</p></article>
      </section>
      <section className="operations-grid" aria-label="Self Check results">
        {report.checks.map((check) => <article className="panel operation-card" key={check.key} aria-labelledby={`self-check-${check.key}-title`}>
          <div><span className="eyebrow">{check.key.replaceAll("_", " ")}</span><span className={`status-chip ${statusClass(check.status)}`}>{statusLabel(check.status)}</span></div>
          <h3 id={`self-check-${check.key}-title`}>{check.label}</h3>
          <p>{check.summary}</p>
          {check.detail ? <small>{check.detail}</small> : null}
          {Object.keys(check.evidence).length ? <details><summary>Evidence</summary><pre>{JSON.stringify(check.evidence, null, 2)}</pre></details> : null}
          <section aria-label={`Next action for ${check.label}`}>
            <span className="eyebrow">NEXT ACTION</span>
            <p><strong>{check.next_action.code.replaceAll("_", " ").toUpperCase()}</strong></p>
            <p>{check.next_action.summary}</p>
          </section>
        </article>)}
      </section>
    </> : null}
  </section>;
}
