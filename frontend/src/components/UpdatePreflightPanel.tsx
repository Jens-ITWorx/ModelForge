import { useCallback, useEffect, useState } from "react";
import { RefreshCw, ShieldAlert } from "lucide-react";

import { api } from "../lib/api";
import type { UpdateEvidence, UpdatePreflightReport } from "../types";

function fact(value: string | null | undefined): string {
  return value ?? "UNKNOWN";
}

function evidenceValue(item: UpdateEvidence): string {
  return item.status === "KNOWN" && item.value !== null ? String(item.value) : "UNKNOWN";
}

function evidenceReason(item: UpdateEvidence): string | null {
  return item.status === "UNKNOWN" ? item.reason : null;
}

export function UpdatePreflightPanel({ token }: { token: string }) {
  const [report, setReport] = useState<UpdatePreflightReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      setReport(await api.updatePreflight(token));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Update preflight could not be loaded.");
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => { void refresh(); }, [refresh]);

  return <section className="operations-stack" aria-labelledby="update-preflight-title">
    <div className="operations-section-title">
      <div><span className="eyebrow">READ-ONLY RELEASE CHECK</span><h2 id="update-preflight-title">ModelForge update preflight</h2>
        <p>Review the running release and the evidence available for a proposed update. This check does not fetch, install, or apply a release.</p>
      </div>
      <button disabled={!token || loading} onClick={() => void refresh()}>
        <RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Checking…" : report ? "Check again" : "Run check"}
      </button>
    </div>
    {!token ? <div className="error-banner" role="alert"><strong>Administrator access required</strong><span>Unlock an administrator session to review the update preflight.</span></div> : null}
    {error ? <div className="error-banner" role="alert"><strong>Update preflight unavailable</strong><span>{error}. Missing evidence remains UNKNOWN.</span></div> : null}
    {report ? <>
      <div className="panel" role="status"><strong>Plan status: {report.status}</strong><p>Observed {new Date(report.observed_at).toLocaleString()}. Fields without an approved release source stay UNKNOWN.</p></div>
      <section className="operations-grid" aria-label="Update preflight evidence">
        <article className="panel operation-card" aria-label="Current release">
          <div><span className="eyebrow">RUNNING BUILD</span><span className="status-chip observed">{report.current.channel}</span></div>
          <h3>{report.current.version}</h3>
          <dl><dt>Application schema target</dt><dd>{report.current.schema_revision}</dd><dt>Agent protocol</dt><dd>{report.current.agent_protocol_version}</dd></dl>
          <small>Reported by the running API build contract; the applied database revision is not read here.</small>
        </article>
        <article className="panel operation-card" aria-label="Approved release">
          <div><span className="eyebrow">APPROVED TARGET</span><span className="status-chip unverified">{report.approved.status}</span></div>
          <dl><dt>Version</dt><dd>{fact(report.approved.version)}</dd><dt>Release notes</dt><dd>{evidenceValue(report.approved.notes)}</dd><dt>Target schema</dt><dd>{evidenceValue(report.approved.schema_revision)}</dd></dl>
        </article>
        <article className="panel operation-card" aria-label="Update impact">
          <div><span className="eyebrow">COMPATIBILITY</span><span className="status-chip unverified">UNKNOWN</span></div>
          <dl><dt>Schema impact</dt><dd>{evidenceValue(report.impact.schema)}</dd><dt>Breaking impact</dt><dd>{evidenceValue(report.impact.breaking)}</dd></dl>
          <small>{evidenceReason(report.impact.schema) ?? evidenceReason(report.impact.breaking)}</small>
        </article>
        <article className="panel operation-card" aria-label="Backup requirement">
          <div><span className="eyebrow">RECOVERY</span><span className="status-chip unverified">UNKNOWN</span></div>
          <dl><dt>Backup required</dt><dd>{evidenceValue(report.backup.required)}</dd></dl>
          <small>{evidenceReason(report.backup.required)} Review verified backup evidence in Recovery before maintenance.</small>
        </article>
        <article className="panel operation-card" aria-label="Build provenance">
          <div><span className="eyebrow">CURRENT API BUILD PROVENANCE</span><span className={`status-chip ${report.provenance.current.status === "AVAILABLE" ? "observed" : "unverified"}`}>Current: {report.provenance.current.status}</span></div>
          <dl><dt>Source commit</dt><dd>{fact(report.provenance.current.source_commit)}</dd><dt>Built at</dt><dd>{fact(report.provenance.current.built_at)}</dd><dt>Image digest</dt><dd>{fact(report.provenance.current.image_digest)}</dd><dt>Approved artifact</dt><dd>{report.provenance.approved.status}</dd></dl>
        </article>
      </section>
      <div className="panel" role="note"><ShieldAlert size={18} /><strong>Any update remains human controlled.</strong><span>This preflight has no execution action. Confirm the approved release, impact, backup need, and provenance before an operator plans maintenance.</span></div>
    </> : !loading && !error ? <p role="status">Run the read-only check to see current release evidence.</p> : null}
  </section>;
}
