import { useEffect, useState } from "react";
import { api, operatorSessionVersion } from "../lib/api";
import type { SelectedModelReplacementPreview } from "../types";

export function SelectedModelReplacementPanel({ comparisonId, onClose }: { comparisonId: string; onClose: () => void }) {
  return <ReplacementReview key={`${comparisonId}:${operatorSessionVersion()}`} comparisonId={comparisonId} onClose={onClose} />;
}

function ReplacementReview({ comparisonId, onClose }: { comparisonId: string; onClose: () => void }) {
  const [preview, setPreview] = useState<SelectedModelReplacementPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    let active = true;
    const session = operatorSessionVersion();
    setPreview(null); setError(null);
    void api.selectedModelReplacementPreview(comparisonId).then((value) => {
      if (active && session === operatorSessionVersion()) {
        if (value.comparison_id !== comparisonId) setError("The review response belongs to a different comparison. Refresh the review.");
        else setPreview(value);
      }
    }).catch((cause: unknown) => {
      if (active && session === operatorSessionVersion()) setError(cause instanceof Error ? cause.message : "Replacement review failed.");
    });
    return () => { active = false; };
  }, [comparisonId, refresh]);
  return <section className="panel" aria-label="Replacement impact review">
    <h3>Replacement impact review</h3>
    <p>This is a read-only snapshot. Your projects continue using their current model. An approved lifecycle operation must revalidate the evidence before any replacement.</p>
    <div className="onboarding-actions"><button className="standalone-action" onClick={() => setRefresh((value) => value + 1)}>Refresh replacement review</button><button className="standalone-action" onClick={onClose}>Close replacement review</button></div>
    {error ? <p role="alert">{error}</p> : !preview ? <p role="status">Loading replacement impact…</p> : null}
    {preview ? <>
      <dl><dt>Current deployment</dt><dd>{preview.current_deployment_id}</dd><dt>Proposed candidate</dt><dd>{preview.candidate_deployment_id}</dd><dt>Route generation</dt><dd>{preview.route_generation ?? "Unavailable — refresh after resolving route blockers"}</dd></dl>
      <p>{preview.same_embedding_space ? "Both deployments use the same immutable embedding space. The existing index identity can be retained for this route transition." : "The embedding space differs or cannot be established. A verified reindex and consumer index/profile cutover are required before replacement; existing vectors cannot be silently reused."}</p>
      <h4>All affected project requirements ({preview.affected_bindings.length})</h4>
      {preview.affected_bindings.length ? <ul>{preview.affected_bindings.map((binding) => <li key={binding.project_binding_id}><strong>{binding.project_name}</strong> · requirement {binding.project_binding_id}<p>{binding.eligible ? "Eligible comparison recorded" : "Resolve this project's comparison evidence before replacement"}{binding.comparison_status ? ` · ${binding.comparison_status.replaceAll("_", " ")}` : " · no comparison available"}</p></li>)}</ul> : <p>No affected stable project requirements were established.</p>}
      <h4>Required follow-up</h4>
      {preview.blockers.length ? <ul>{preview.blockers.map((blocker, index) => <li key={`${blocker.code}:${blocker.project_binding_id}:${index}`}>{blocker.message}{blocker.project_binding_id ? ` (requirement ${blocker.project_binding_id})` : ""}</li>)}</ul> : <p>No blockers were found by this preview. This does not grant approval or complete a replacement.</p>}
      <p>Production validation must be satisfied. Deferred validation cannot authorize this route change.</p>
      <h4>Available production approvals ({preview.production_approvals.length})</h4>
      {preview.production_approvals.length ? <ul>{preview.production_approvals.map((approval) => <li key={approval.id}>Approved by {approval.approved_by} · {new Date(approval.approved_at).toLocaleString()} · approval {approval.id}</li>)}</ul> : <p>No currently usable production approval was found. Complete candidate production qualification and approval first.</p>}
      <p>Replacement execution is available through the governed lifecycle process. This review does not submit or approve an operation.</p>
    </> : null}
  </section>;
}
