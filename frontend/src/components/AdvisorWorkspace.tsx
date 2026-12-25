import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Database, Lightbulb } from "lucide-react";

import { api } from "../lib/api";
import type { AdvisorRecommendation } from "../types";
import { formatDateTime } from "../lib/format";
import { comparisonVerdictLabel } from "../lib/user-language";

const CONFIDENCE_LABELS: Record<AdvisorRecommendation["confidence"], string> = { HIGH: "HOOG", MEDIUM: "MIDDEL", LOW: "LAAG" };
function confidenceLabel(value: AdvisorRecommendation["confidence"]): string { return CONFIDENCE_LABELS[value] ?? value; }

export function AdvisorWorkspace() {
  const [items, setItems] = useState<AdvisorRecommendation[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.recommendations()
      .then(setItems)
      .catch((cause: unknown) => setError(
        cause instanceof Error ? cause.message : "Adviesbewijs kon niet geladen worden",
      ))
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="state-card"><span className="state-spinner" />Adviesbewijs laden…</div>;
  return <div className="evaluation-stack">
    <article className="panel evaluation-boundary"><Lightbulb size={24} /><div>
      <span className="eyebrow">Deterministisch advies</span><h2>Projectadvies</h2>
      <p>Lokaal projectbewijs weegt zwaarder dan claims van leveranciers. Harde drempels kunnen samengevoegde verbeteringen blokkeren; geen enkel advies promoveert automatisch.</p>
    </div></article>
    {error ? <div className="error-banner"><strong>Advies niet beschikbaar</strong><span>{error}</span></div> : null}
    {!items.length ? <div className="state-card"><Database size={18} />Er is nog geen advies met onderbouwend bewijs geregistreerd.</div> :
      <section className="advisor-grid">{items.map((item) => <RecommendationCard key={item.id} item={item} />)}</section>}
  </div>;
}

function RecommendationCard({ item }: { item: AdvisorRecommendation }) {
  const eligible = item.verdict === "PROMOTION_ELIGIBLE";
  return <article className="panel advisor-card">
    <div className="evaluation-title">{eligible ? <CheckCircle2 size={20} /> : <AlertTriangle size={20} />}
      <div><span className="eyebrow">Bewijs {item.evidence_level} · betrouwbaarheid {confidenceLabel(item.confidence)}</span>
        <h3>{item.candidate_key}</h3></div><span className={`status-chip ${item.verdict.toLowerCase()}`}>{comparisonVerdictLabel(item.verdict)}</span>
    </div>
    <dl className="evaluation-facts"><div><dt>Huidige ruimte</dt><dd>{item.current_embedding_space}</dd></div>
      <div><dt>Kandidaatruimte</dt><dd>{item.candidate_embedding_space ?? "onbekend"}</dd></div>
      <div><dt>Status</dt><dd>{item.status}</dd></div><div><dt>Gegenereerd</dt><dd>{formatDateTime(item.generated_at)}</dd></div></dl>
    <div className="advisor-evidence"><section><strong>Belangrijkste verbeteringen</strong>
      {item.key_improvements.length ? <ul>{item.key_improvements.map((value) => <li key={value}>{value}</li>)}</ul> : <p>Geen kwalificerende verbetering van metrieken.</p>}
    </section><section><strong>Harde blokkades</strong>
      {item.blockers.length ? <ul>{item.blockers.map((value) => <li key={value}>{value.replaceAll("_", " ")}</li>)}</ul> : <p>Geen.</p>}
    </section></div>
    <details><summary>Bewijs en migratie-impact</summary><pre>{JSON.stringify({
      quality_deltas: item.quality_deltas,
      latency_deltas: item.latency_deltas,
      resource_deltas: item.resource_deltas,
      migration_impact: item.migration_impact,
      security_state: item.security_state,
      policy: item.policy_snapshot,
    }, null, 2)}</pre></details>
    <p><AlertTriangle size={15} /> Productieactie: geen.</p>
  </article>;
}
