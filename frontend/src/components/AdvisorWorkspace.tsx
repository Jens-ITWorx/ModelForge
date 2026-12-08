import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Database, Lightbulb } from "lucide-react";

import { api } from "../lib/api";
import type { AdvisorRecommendation } from "../types";

export function AdvisorWorkspace() {
  const [items, setItems] = useState<AdvisorRecommendation[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.recommendations()
      .then(setItems)
      .catch((cause: unknown) => setError(
        cause instanceof Error ? cause.message : "Advisor evidence could not be loaded",
      ))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="state-card"><span className="state-spinner" />Loading Advisor evidence…</div>;
  return <div className="evaluation-stack">
    <article className="panel evaluation-boundary"><Lightbulb size={24} /><div>
      <span className="eyebrow">M7 · DETERMINISTIC ADVISOR</span><h2>Project recommendations</h2>
      <p>Local project evidence outranks vendor claims. Hard gates can block aggregate improvements; no recommendation promotes automatically.</p>
    </div></article>
    {error ? <div className="error-banner"><strong>Advisor unavailable</strong><span>{error}</span></div> : null}
    {!items.length ? <div className="state-card"><Database size={18} />No evidence-backed recommendation is recorded.</div> :
      <section className="advisor-grid">{items.map((item) => <RecommendationCard key={item.id} item={item} />)}</section>}
  </div>;
}

function RecommendationCard({ item }: { item: AdvisorRecommendation }) {
  const eligible = item.verdict === "PROMOTION_ELIGIBLE";
  return <article className="panel advisor-card">
    <div className="evaluation-title">{eligible ? <CheckCircle2 size={20} /> : <AlertTriangle size={20} />}
      <div><span className="eyebrow">EVIDENCE {item.evidence_level} · {item.confidence} CONFIDENCE</span>
        <h3>{item.candidate_key}</h3></div><span className={`status-chip ${item.verdict.toLowerCase()}`}>{item.verdict.replaceAll("_", " ")}</span>
    </div>
    <dl className="evaluation-facts"><div><dt>Current space</dt><dd>{item.current_embedding_space}</dd></div>
      <div><dt>Candidate space</dt><dd>{item.candidate_embedding_space ?? "unknown"}</dd></div>
      <div><dt>Status</dt><dd>{item.status}</dd></div><div><dt>Generated</dt><dd>{new Date(item.generated_at).toLocaleString()}</dd></div></dl>
    <div className="advisor-evidence"><section><strong>Key improvements</strong>
      {item.key_improvements.length ? <ul>{item.key_improvements.map((value) => <li key={value}>{value}</li>)}</ul> : <p>No qualifying metric improvement.</p>}
    </section><section><strong>Hard blockers</strong>
      {item.blockers.length ? <ul>{item.blockers.map((value) => <li key={value}>{value.replaceAll("_", " ")}</li>)}</ul> : <p>None.</p>}
    </section></div>
    <details><summary>Evidence and migration impact</summary><pre>{JSON.stringify({
      quality_deltas: item.quality_deltas,
      latency_deltas: item.latency_deltas,
      resource_deltas: item.resource_deltas,
      migration_impact: item.migration_impact,
      security_state: item.security_state,
      policy: item.policy_snapshot,
    }, null, 2)}</pre></details>
    <p><AlertTriangle size={15} /> Production action: none.</p>
  </article>;
}
