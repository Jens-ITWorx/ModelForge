import type { PublicRelease } from "../lib/api";
import { compareBuildIdentity, shortBuildIdentity, type BuildStamp } from "../lib/build-identity";
import { formatDateTime } from "../lib/format";

export function BuildIdentitySummary({ web, api }: { web: BuildStamp; api: PublicRelease | null }) {
  const comparison = compareBuildIdentity(web, api);
  const label = comparison.state === "mismatch" ? "Buildmismatch" : comparison.state === "aligned" ? "Builds gelijk" : "Buildstatus";
  return <details className={`build-identity build-identity-${comparison.state}`}>
    <summary aria-label={`${label}: ${comparison.message}`}><span className="status-dot" />{label}</summary>
    <div className="build-identity-content">
      <p>{comparison.message}</p>
      <dl>
        <div><dt>Console</dt><dd>{web.version ? `v${web.version}` : "UNKNOWN"} · <code>{shortBuildIdentity(web.source_commit)}</code></dd></div>
        <div><dt>API</dt><dd>{api?.version ? `v${api.version}` : "UNKNOWN"} · <code>{shortBuildIdentity(api?.source_commit)}</code></dd></div>
        <div><dt>Releasekanaal</dt><dd>{api?.release_channel || "UNKNOWN"}</dd></div>
        <div><dt>Schema</dt><dd><code>{api?.compatibility?.schema_revision ?? "UNKNOWN"}</code></dd></div>
        <div><dt>Agentprotocol</dt><dd>{api?.compatibility?.agent_protocol_version ?? "UNKNOWN"}</dd></div>
        <div><dt>API-image digest (gerapporteerd)</dt><dd><code>{api?.image_digest ?? "UNKNOWN"}</code></dd></div>
      </dl>
      <section className="release-provenance" aria-label="Herkomst van de vier images">
        <div className="release-provenance-heading">
          <strong>Herkomst van de vier images</strong>
          <span className="status-chip unverified">UNKNOWN</span>
        </div>
        <p>De publieke versie-API levert geen exacte release-manifest, SBOM of herkomstbestand voor deze kandidaat. De gemelde API-digest is op zichzelf geen bewijs van de herkomst van alle vier images.</p>
        <dl>
          <div><dt>API-image digest</dt><dd><code>{api?.image_digest ?? "UNKNOWN"}</code></dd></div>
          <div><dt>Console-image digest</dt><dd>UNKNOWN</dd></div>
          <div><dt>Node Agent-image digest</dt><dd>UNKNOWN</dd></div>
          <div><dt>Runtime Worker-image digest</dt><dd>UNKNOWN</dd></div>
        </dl>
      </section>
      {web.built_at || api?.built_at ? <small>Console gebouwd: {web.built_at ? formatDateTime(web.built_at) : "onbekend"} · API gebouwd: {api?.built_at ? formatDateTime(api.built_at) : "onbekend"}</small> : null}
    </div>
  </details>;
}
