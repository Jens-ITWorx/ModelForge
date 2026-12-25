import { useEffect, useState } from "react";
import { api, operatorSessionVersion } from "../lib/api";
import type { SelectedModelReplacementPreview } from "../types";
import { formatDateTime } from "../lib/format";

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
        if (value.comparison_id !== comparisonId) setError("Het resultaat van de beoordeling hoort bij een andere vergelijking. Vernieuw de beoordeling.");
        else setPreview(value);
      }
    }).catch((cause: unknown) => {
      if (active && session === operatorSessionVersion()) setError(cause instanceof Error ? cause.message : "Beoordeling van de vervanging is mislukt.");
    });
    return () => { active = false; };
  }, [comparisonId, refresh]);
  return <section className="panel" aria-label="Impactbeoordeling van de vervanging">
    <h3>Impactbeoordeling van de vervanging</h3>
    <p>Dit is een momentopname die je alleen kunt lezen. Je projecten blijven hun huidige model gebruiken. Een goedgekeurde levenscyclusbewerking moet het bewijs opnieuw valideren vóór een vervanging.</p>
    <div className="onboarding-actions"><button className="standalone-action" onClick={() => setRefresh((value) => value + 1)}>Beoordeling vernieuwen</button><button className="standalone-action" onClick={onClose}>Beoordeling sluiten</button></div>
    {error ? <p role="alert">{error}</p> : !preview ? <p role="status">Impact van de vervanging laden…</p> : null}
    {preview ? <>
      <dl><dt>Huidige uitrol</dt><dd>{preview.current_deployment_id}</dd><dt>Voorgestelde kandidaat</dt><dd>{preview.candidate_deployment_id}</dd><dt>Routegeneratie</dt><dd>{preview.route_generation ?? "Niet beschikbaar — vernieuw nadat de routeblokkades zijn opgelost"}</dd></dl>
      <p>{preview.same_embedding_space ? "Beide uitrols gebruiken dezelfde onveranderlijke embeddingruimte. De bestaande indexidentiteit kan behouden blijven voor deze route-overgang." : "De embeddingruimte verschilt of kan niet worden vastgesteld. Voor de vervanging zijn een gecontroleerde herindexering en een overschakeling van index/profiel bij de consument nodig; bestaande vectoren kunnen niet stilzwijgend worden hergebruikt."}</p>
      <h4>Alle betrokken projectvereisten ({preview.affected_bindings.length})</h4>
      {preview.affected_bindings.length ? <ul>{preview.affected_bindings.map((binding) => <li key={binding.project_binding_id}><strong>{binding.project_name}</strong> · vereiste {binding.project_binding_id}<p>{binding.eligible ? "Geschikte vergelijking geregistreerd" : "Los het vergelijkingsbewijs van dit project op vóór de vervanging"}{binding.comparison_status ? ` · ${binding.comparison_status.replaceAll("_", " ")}` : " · geen vergelijking beschikbaar"}</p></li>)}</ul> : <p>Er zijn geen betrokken stabiele projectvereisten vastgesteld.</p>}
      <h4>Vereiste opvolging</h4>
      {preview.blockers.length ? <ul>{preview.blockers.map((blocker, index) => <li key={`${blocker.code}:${blocker.project_binding_id}:${index}`}>{blocker.message}{blocker.project_binding_id ? ` (vereiste ${blocker.project_binding_id})` : ""}</li>)}</ul> : <p>Deze voorbeeldweergave vond geen blokkades. Dit geeft geen goedkeuring en voltooit geen vervanging.</p>}
      <p>Productievalidatie moet vervuld zijn. Uitgestelde validatie kan deze routewijziging niet autoriseren.</p>
      <h4>Beschikbare productiegoedkeuringen ({preview.production_approvals.length})</h4>
      {preview.production_approvals.length ? <ul>{preview.production_approvals.map((approval) => <li key={approval.id}>Goedgekeurd door {approval.approved_by} · {formatDateTime(approval.approved_at)} · goedkeuring {approval.id}</li>)}</ul> : <p>Er is geen bruikbare productiegoedkeuring gevonden. Rond eerst de productiekwalificatie en goedkeuring van de kandidaat af.</p>}
      <p>De vervanging zelf verloopt via het beheerde levenscyclusproces. Deze beoordeling dient geen bewerking in en keurt er geen goed.</p>
    </> : null}
  </section>;
}
