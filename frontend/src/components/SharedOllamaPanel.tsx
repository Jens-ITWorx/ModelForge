import { useEffect, useState } from "react";

import { api } from "../lib/api";
import type { SharedOllamaEstate, SharedOllamaModel, SharedOllamaNode } from "../types";
import { formatTime } from "../lib/format";
import { userErrorMessage } from "../lib/user-language";

const STATUS: Record<SharedOllamaModel["status"], { label: string; tone: string }> = {
  in_use: { label: "in gebruik", tone: "active" },
  unclaimed: { label: "geen gebruiker gemeld", tone: "pending" },
  missing: { label: "gemeld, niet opgeslagen", tone: "missing" },
  managed: { label: "via ModelForge", tone: "approved" },
};

const sizeFormat = new Intl.NumberFormat("nl-BE", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
function formatBytes(value: number | null): string {
  if (value == null) return "—";
  if (value < 1024 ** 3) return `${Math.round(value / 1024 ** 2)} MiB`;
  return `${sizeFormat.format(value / 1024 ** 3)} GiB`;
}

function NodeEstate({ node, retentionSeconds }: { node: SharedOllamaNode; retentionSeconds: number }) {
  if (node.reachable == null) {
    return <p className="estate-note">Geen melding van de runtime-worker op {node.node_name} in de laatste {Math.round(retentionSeconds / 60)} minuten. Over de Ollama-modellen daar wordt niets aangenomen.</p>;
  }
  if (!node.reachable) {
    return <p className="estate-note">De runtime-worker op {node.node_name} kon Ollama om {formatTime(node.observed_at!)} niet bereiken. Welke modellen opgeslagen zijn, is onbekend tot Ollama weer antwoordt.</p>;
  }
  const unclaimed = node.models.filter((model) => model.status === "unclaimed");
  const missing = node.models.filter((model) => model.status === "missing");
  const unclaimedBytes = unclaimed.reduce((total, model) => total + (model.size_bytes ?? 0), 0);
  return <>
    <p className="estate-summary">
      {node.node_name} · {formatBytes(node.stored_bytes)} opgeslagen · gezien om {formatTime(node.observed_at!)}
      {unclaimed.length ? ` · ${unclaimed.length} zonder gemelde gebruiker (${formatBytes(unclaimedBytes)})` : ""}
      {missing.length ? ` · ${missing.length} gemeld, niet opgeslagen` : ""}
    </p>
    <div className="table-scroll">
      <table className="estate-table" aria-label={`Gedeelde Ollama-modellen op ${node.node_name}`}>
        <thead><tr><th scope="col">Model</th><th scope="col">Status</th><th scope="col">Gebruikt door</th><th scope="col" className="numeric">Grootte</th><th scope="col">Nu</th></tr></thead>
        <tbody>
          {node.models.map((model) => <tr key={model.name}>
            <th scope="row"><code>{model.name}</code>{model.purpose ? <small>{model.purpose}</small> : null}</th>
            <td><span className={`registry-status ${STATUS[model.status].tone}`}>{STATUS[model.status].label}</span></td>
            <td>{model.consumers.length ? model.consumers.join(", ") : "—"}</td>
            <td className="numeric">{formatBytes(model.size_bytes)}{model.quantization ? <small>{model.quantization}</small> : null}</td>
            <td>{model.resident ? "geladen" : model.stored ? "op schijf" : "—"}</td>
          </tr>)}
        </tbody>
      </table>
    </div>
  </>;
}

/**
 * Models applications call on the shared Ollama directly. ModelForge does not serve them; this is
 * an observation set against declared consumers, so the panel offers no actions.
 */
export function SharedOllamaPanel() {
  const [estate, setEstate] = useState<SharedOllamaEstate | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api.sharedOllama()
      .then((value) => {
        if (cancelled) return;
        // An unexpected shape is a failure to report, never an empty estate.
        if (Array.isArray(value?.nodes)) setEstate(value);
        else setError("De server gaf een onverwacht antwoord over gedeelde Ollama-modellen.");
      })
      .catch((cause: unknown) => { if (!cancelled) setError(userErrorMessage(cause, "Gedeelde Ollama-modellen konden niet geladen worden.")); });
    return () => { cancelled = true; };
  }, []);

  return <section className="panel estate-panel" aria-labelledby="shared-ollama-title">
    <div className="panel-header">
      <div>
        <h2 id="shared-ollama-title">Gedeelde Ollama</h2>
      </div>
    </div>
    <p>Modellen die applicaties rechtstreeks op Ollama aanroepen, buiten de gateway. ModelForge bekijkt ze alleen en vergelijkt ze met de gebruikers in <code>config/estate/shared-ollama.yaml</code>; het laadt, vervangt of verwijdert ze niet.</p>
    {error ? <div className="error-banner" role="alert"><strong>Gedeelde Ollama niet beschikbaar</strong><span>{error} Er wordt geen status afgeleid.</span></div> : null}
    {!estate && !error ? <p className="estate-note" role="status">Gedeelde Ollama-modellen laden…</p> : null}
    {estate && !estate.nodes.length ? <p className="estate-note">Er is geen rekennode geregistreerd.</p> : null}
    {estate?.nodes.map((node) => <NodeEstate key={node.node_id} node={node} retentionSeconds={estate.retention_seconds} />)}
  </section>;
}
