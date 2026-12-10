import { useEffect, useState } from "react";

import { api } from "../lib/api";
import type { SharedOllamaEstate, SharedOllamaModel, SharedOllamaNode } from "../types";

const STATUS: Record<SharedOllamaModel["status"], { label: string; tone: string }> = {
  in_use: { label: "in use", tone: "active" },
  unclaimed: { label: "no declared consumer", tone: "pending" },
  missing: { label: "declared but not stored", tone: "missing" },
  managed: { label: "served by ModelForge", tone: "approved" },
};

function formatBytes(value: number | null): string {
  if (value == null) return "—";
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(0)} MiB`;
  return `${(value / 1024 ** 3).toFixed(1)} GiB`;
}

function NodeEstate({ node, retentionSeconds }: { node: SharedOllamaNode; retentionSeconds: number }) {
  if (node.reachable == null) {
    return <p className="estate-note">No report from the runtime worker on {node.node_name} in the last {Math.round(retentionSeconds / 60)} minutes. Nothing is assumed about its Ollama models.</p>;
  }
  if (!node.reachable) {
    return <p className="estate-note">The runtime worker on {node.node_name} could not reach Ollama at {new Date(node.observed_at!).toLocaleTimeString()}. Stored models are unknown until it responds.</p>;
  }
  const unclaimed = node.models.filter((model) => model.status === "unclaimed");
  const missing = node.models.filter((model) => model.status === "missing");
  const unclaimedBytes = unclaimed.reduce((total, model) => total + (model.size_bytes ?? 0), 0);
  return <>
    <p className="estate-summary">
      {node.node_name} · {formatBytes(node.stored_bytes)} stored · observed {new Date(node.observed_at!).toLocaleTimeString()}
      {unclaimed.length ? ` · ${unclaimed.length} without a declared consumer (${formatBytes(unclaimedBytes)})` : ""}
      {missing.length ? ` · ${missing.length} declared but not stored` : ""}
    </p>
    <div className="table-scroll">
      <table className="estate-table" aria-label={`Shared Ollama models on ${node.node_name}`}>
        <thead><tr><th scope="col">Model</th><th scope="col">Status</th><th scope="col">Used by</th><th scope="col">Size</th><th scope="col">Now</th></tr></thead>
        <tbody>
          {node.models.map((model) => <tr key={model.name}>
            <th scope="row"><code>{model.name}</code>{model.purpose ? <small>{model.purpose}</small> : null}</th>
            <td><span className={`registry-status ${STATUS[model.status].tone}`}>{STATUS[model.status].label}</span></td>
            <td>{model.consumers.length ? model.consumers.join(", ") : "—"}</td>
            <td>{formatBytes(model.size_bytes)}{model.quantization ? <small>{model.quantization}</small> : null}</td>
            <td>{model.resident ? "loaded" : model.stored ? "on disk" : "—"}</td>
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
        else setError("The control plane returned an unexpected shared Ollama response");
      })
      .catch((cause: unknown) => { if (!cancelled) setError(cause instanceof Error ? cause.message : "Shared Ollama models could not be loaded."); });
    return () => { cancelled = true; };
  }, []);

  return <section className="panel estate-panel" aria-labelledby="shared-ollama-title">
    <div className="panel-header">
      <div>
        <span className="eyebrow">OUTSIDE THE GATEWAY</span>
        <h2 id="shared-ollama-title">Shared Ollama</h2>
      </div>
    </div>
    <p>Models your applications call on Ollama directly. ModelForge observes them and compares them with the consumers declared in <code>config/estate/shared-ollama.yaml</code>; it does not load, replace or remove them.</p>
    {error ? <div className="error-banner" role="alert"><strong>Shared Ollama unavailable</strong><span>{error}. No state is being inferred.</span></div> : null}
    {!estate && !error ? <p className="estate-note">Loading shared Ollama models…</p> : null}
    {estate && !estate.nodes.length ? <p className="estate-note">No compute node is registered.</p> : null}
    {estate?.nodes.map((node) => <NodeEstate key={node.node_id} node={node} retentionSeconds={estate.retention_seconds} />)}
  </section>;
}
