import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw, ShieldAlert } from "lucide-react";

import { api, ApiError, operatorSessionVersion } from "../lib/api";
import type { UpdateEvidence, UpdatePreflightReport } from "../types";
import { formatDateTime } from "../lib/format";

function fact(value: string | null | undefined): string {
  return value ?? "Onbekend";
}

function evidenceValue(item: UpdateEvidence): string {
  return item.status === "KNOWN" && item.value !== null ? String(item.value) : "Onbekend";
}

function evidenceReason(item: UpdateEvidence): string | null {
  return item.status === "UNKNOWN" ? item.reason : null;
}

export function UpdatePreflightPanel({ token }: { token: string }) {
  const [identity, setIdentity] = useState({ token, revision: 0 });
  if (identity.token !== token) setIdentity({ token, revision: identity.revision + 1 });
  const sessionVersion = operatorSessionVersion();
  return <SessionPreflight key={String(sessionVersion) + ":" + String(identity.revision)} token={token} sessionVersion={sessionVersion} />;
}

function SessionPreflight({ token, sessionVersion }: { token: string; sessionVersion: number }) {
  const [report, setReport] = useState<UpdatePreflightReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const sequence = useRef(0);
  const refresh = useCallback(async () => {
    if (!token) return;
    const request = ++sequence.current;
    const current = () => sequence.current === request && operatorSessionVersion() === sessionVersion;
    setLoading(true);
    setError(null);
    try {
      const next = await api.updatePreflight(token);
      if (current()) setReport(next);
    } catch (cause) {
      if (!current()) return;
      if (cause instanceof ApiError && (cause.status === 401 || cause.status === 403)) setReport(null);
      setError(cause instanceof Error ? cause.message : "De voorcontrole van de update kon niet worden geladen.");
    } finally {
      if (current()) setLoading(false);
    }
  }, [token, sessionVersion]);

  useEffect(() => {
    void refresh();
    return () => { sequence.current += 1; };
  }, [refresh]);

  return <section className="operations-stack" aria-labelledby="update-preflight-title">
    <div className="operations-section-title">
      <div><span className="eyebrow">Releasecontrole (alleen lezen)</span><h2 id="update-preflight-title">Voorcontrole van de ModelForge-update</h2>
        <p>Bekijk de draaiende release en het beschikbare bewijs voor een voorgestelde update. Deze controle haalt geen release op en installeert of past er geen toe.</p>
      </div>
      <button disabled={!token || loading} onClick={() => void refresh()}>
        <RefreshCw size={15} className={loading ? "spin" : ""} />{loading ? "Controleren…" : report ? "Opnieuw controleren" : "Controle uitvoeren"}
      </button>
    </div>
    {!token ? <div className="error-banner" role="alert"><strong>Beheerderstoegang vereist</strong><span>Ontgrendel een beheerderssessie om de voorcontrole van de update te bekijken.</span></div> : null}
    {error ? <div className="error-banner" role="alert"><strong>Voorcontrole update niet beschikbaar</strong><span>{error}. Ontbrekend bewijs blijft Onbekend.</span></div> : null}
    {report ? <>
      <div className="panel" role="status"><strong>{error ? "Verouderd bewijs van de voorcontrole" : loading ? "Controle loopt; vorig bewijs zichtbaar" : "Planstatus: " + report.status}</strong><p>Waargenomen op {formatDateTime(report.observed_at)}. Velden zonder goedgekeurde releasebron blijven Onbekend.</p></div>
      <section className="operations-grid" aria-label="Bewijs voorcontrole update">
        <article className="panel operation-card" aria-label="Huidige release">
          <div><span className="eyebrow">Draaiende build</span><span className="status-chip observed">{report.current.channel}</span></div>
          <h3>{report.current.version}</h3>
          <dl><dt>Doelschema van de applicatie</dt><dd>{report.current.schema_revision}</dd><dt>Agentprotocol</dt><dd>{report.current.agent_protocol_version}</dd></dl>
          <small>Gerapporteerd door het buildcontract van de draaiende API; de toegepaste databaserevisie wordt hier niet uitgelezen.</small>
        </article>
        <article className="panel operation-card" aria-label="Goedgekeurde release">
          <div><span className="eyebrow">Goedgekeurd doel</span><span className="status-chip unverified">{report.approved.status}</span></div>
          <dl><dt>Versie</dt><dd>{fact(report.approved.version)}</dd><dt>Releasenotes</dt><dd>{evidenceValue(report.approved.notes)}</dd><dt>Doelschema</dt><dd>{evidenceValue(report.approved.schema_revision)}</dd></dl>
        </article>
        <article className="panel operation-card" aria-label="Impact van de update">
          <div><span className="eyebrow">Compatibiliteit</span><span className="status-chip unverified">Onbekend</span></div>
          <dl><dt>Impact op schema</dt><dd>{evidenceValue(report.impact.schema)}</dd><dt>Brekende impact</dt><dd>{evidenceValue(report.impact.breaking)}</dd></dl>
          <small>{evidenceReason(report.impact.schema) ?? evidenceReason(report.impact.breaking)}</small>
        </article>
        <article className="panel operation-card" aria-label="Back-upvereiste">
          <div><span className="eyebrow">Herstel</span><span className="status-chip unverified">Onbekend</span></div>
          <dl><dt>Back-up vereist</dt><dd>{evidenceValue(report.backup.required)}</dd></dl>
          <small>{evidenceReason(report.backup.required)} Bekijk het geverifieerde back-upbewijs onder Herstel vóór het onderhoud.</small>
        </article>
        <article className="panel operation-card" aria-label="Buildherkomst">
          <div><span className="eyebrow">Herkomst huidige API-build</span><span className={`status-chip ${report.provenance.current.status === "AVAILABLE" ? "observed" : "unverified"}`}>Huidig: {report.provenance.current.status}</span></div>
          <dl><dt>Bron-commit</dt><dd>{fact(report.provenance.current.source_commit)}</dd><dt>Gebouwd op</dt><dd>{fact(report.provenance.current.built_at)}</dd><dt>Image-digest</dt><dd>{fact(report.provenance.current.image_digest)}</dd><dt>Goedgekeurd artifact</dt><dd>{report.provenance.approved.status}</dd></dl>
        </article>
      </section>
      <div className="panel" role="note"><ShieldAlert size={18} /><strong>Elke update blijft onder menselijke controle.</strong><span>Deze voorcontrole heeft geen uitvoeractie. Bevestig de goedgekeurde release, de impact, de back-upbehoefte en de herkomst voordat een operator onderhoud inplant.</span></div>
    </> : !loading && !error ? <p role="status">Voer de controle (alleen lezen) uit om het bewijs over de huidige release te zien.</p> : null}
  </section>;
}
