import { useCallback, useEffect, useRef, useState } from "react";
import { Database, GitBranch, RefreshCw, ShieldAlert } from "lucide-react";

import { api } from "../lib/api";
import type { PortfolioCodeEvidence, PortfolioRepository, PortfolioRuntimeEvidence } from "../types";

export function PortfolioWorkspace() {
  const [repositories, setRepositories] = useState<PortfolioRepository[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestGeneration = useRef(0);
  const initialized = useRef(false);

  const loadInventory = useCallback(async () => {
    const generation = ++requestGeneration.current;
    setError(null);
    setRefreshing(true);
    if (!initialized.current) setLoading(true);
    try {
      const inventory = await api.portfolioInventory();
      if (generation !== requestGeneration.current) return;
      setRepositories(inventory.repositories);
      initialized.current = true;
      setLoaded(true);
    } catch (cause) {
      if (generation !== requestGeneration.current) return;
      setError(cause instanceof Error ? cause.message : "Portfolio inventory could not be loaded.");
    } finally {
      if (generation === requestGeneration.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    void loadInventory();
    return () => { requestGeneration.current += 1; };
  }, [loadInventory]);

  const pendingCount = repositories.filter((item) => item.pending_head_sha !== null).length;
  const staleCount = repositories.filter((item) => item.stale_at !== null).length;
  const linkedCount = repositories.filter((item) => item.project_id !== null).length;

  if (loading && !loaded) return <div className="state-card" role="status"><span className="state-spinner" />Loading saved portfolio observations…</div>;

  return <div className="evaluation-stack">
    <article className="panel evaluation-boundary"><Database size={24} /><div>
      <span className="eyebrow">SOURCE INVENTORY · READ ONLY</span>
      <h2>Portfolio repository observations</h2>
      <p>This view reads the saved Gitea inventory. It does not query Gitea or runtime services directly, and the inventory endpoint does not include reconciliation run history.</p>
      <p>A fresh observation must be submitted by a source collector. Pending changes clear only after a later source snapshot explicitly accepts the exact pending repository tuple. This workspace cannot manufacture or approve that source snapshot.</p>
    </div></article>

    <div className="panel-header">
      <div><span className="eyebrow">PORTFOLIO STATUS</span><h2>Saved inventory</h2></div>
      <button onClick={() => void loadInventory()} disabled={refreshing} aria-busy={refreshing}>
        <RefreshCw size={15} />{refreshing ? "Refreshing…" : "Refresh saved inventory"}
      </button>
    </div>

    {error ? <div className="error-banner" role="alert">
      <strong>Portfolio inventory unavailable</strong><span>{error}</span>
      <button onClick={() => void loadInventory()} disabled={refreshing}>Retry portfolio inventory</button>
    </div> : null}

    {loaded ? <section className="metrics-grid" aria-label="Portfolio inventory status">
      <div className="metric-card"><strong>{repositories.length}</strong><span>Repositories in inventory</span></div>
      <div className="metric-card"><strong>{linkedCount}</strong><span>Linked to projects</span></div>
      <div className="metric-card"><strong>{pendingCount}</strong><span>Pending head review</span></div>
      <div className="metric-card"><strong>{staleCount}</strong><span>Stale observations</span></div>
    </section> : null}

    {loaded && repositories.length === 0 ? <div className="state-card"><Database size={18} />No repository observations are recorded. This does not mean the source inventory was checked successfully.</div> : null}
    {loaded && repositories.length > 0 ? <section className="project-picker" aria-label="Repository observations">
      {repositories.map((repository) => <RepositoryCard key={repository.id} repository={repository} />)}
    </section> : null}
  </div>;
}

function RepositoryCard({ repository }: { repository: PortfolioRepository }) {
  const linkedTo = repository.project_id === null
    ? "Unlinked"
    : `Linked to ${repository.project_name ?? repository.project_key ?? repository.project_id}${repository.project_key ? ` (${repository.project_key})` : ""}`;

  return <article className="panel">
    <div className="panel-header"><div>
      <span className="eyebrow">{repository.source_system.toUpperCase()} · {repository.classification.replaceAll("_", " ")}</span>
      <h3>{repository.slug}</h3>
    </div><div className="evaluation-title">
      <span className={`status-chip ${repository.project_id === null ? "unverified" : "active"}`}>{linkedTo}</span>
      {repository.stale_at !== null ? <span className="status-chip stale">Stale observation</span> : null}
      {repository.pending_head_sha !== null ? <span className="status-chip pending">Pending head review</span> : null}
    </div></div>

    <dl className="evaluation-facts">
      <Fact label="External repository ID" value={repository.external_repository_id} />
      <Fact label="Default branch" value={repository.default_branch} />
      <Fact label="Current head" value={repository.head_sha} />
      <Fact label="Source snapshot" value={repository.snapshot_id} />
      <Fact label="Source observed" value={formatTime(repository.observed_at)} />
      <Fact label="Last seen" value={formatTime(repository.last_seen_at)} />
      {repository.stale_at ? <Fact label="Marked stale" value={formatTime(repository.stale_at)} /> : null}
      <Fact label="Snapshot digest" value={repository.snapshot_digest} />
    </dl>

    <details className="portfolio-evidence"><summary><GitBranch size={15} />Source-code evidence ({repository.code_evidence.length})</summary>
      <CodeEvidenceList items={repository.code_evidence} emptyText="No source-code evidence was recorded for this snapshot." />
    </details>
    <details className="portfolio-evidence"><summary><Database size={15} />Runtime observations ({repository.runtime_evidence.length})</summary>
      <RuntimeEvidenceList items={repository.runtime_evidence} emptyText="No runtime observations were recorded for this repository." />
    </details>

    {repository.pending_head_sha !== null ? <section className="portfolio-pending" aria-label={`Pending source update for ${repository.slug}`}>
      <h3><ShieldAlert size={16} />Pending source head review</h3>
      <p>Awaiting exact accepted source snapshot. Project linkage and the current head remain unchanged until the source submitter sends a matching accepted observation.</p>
      <dl className="evaluation-facts">
        <Fact label="Pending head" value={repository.pending_head_sha} />
        <Fact label="Pending branch" value={repository.pending_default_branch ?? "unknown"} />
        <Fact label="Pending project key" value={repository.pending_project_key ?? "none"} />
        <Fact label="Pending classification" value={repository.pending_classification?.replaceAll("_", " ") ?? "unknown"} />
        <Fact label="Pending snapshot" value={repository.pending_snapshot_id ?? "unknown"} />
        <Fact label="Pending observed" value={repository.pending_observed_at ? formatTime(repository.pending_observed_at) : "unknown"} />
        <Fact label="Pending snapshot digest" value={repository.pending_snapshot_digest ?? "unknown"} />
      </dl>
      <details className="portfolio-evidence"><summary>Pending source-code evidence ({repository.pending_code_evidence.length})</summary>
        <CodeEvidenceList items={repository.pending_code_evidence} emptyText="No pending source-code evidence was recorded." />
      </details>
    </section> : null}
  </article>;
}

function CodeEvidenceList({ items, emptyText }: { items: PortfolioCodeEvidence[]; emptyText: string }) {
  if (!items.length) return <p>{emptyText}</p>;
  return <ul>{items.map((item, index) => <li key={`${item.path}:${item.signal}:${index}`}>
    <code>{item.path}</code> · {item.signal.replaceAll("_", " ")}{item.capabilities.length ? <span> · {item.capabilities.join(", ")}</span> : null}
  </li>)}</ul>;
}

function RuntimeEvidenceList({ items, emptyText }: { items: PortfolioRuntimeEvidence[]; emptyText: string }) {
  if (!items.length) return <p>{emptyText}</p>;
  return <ul>{items.map((item) => <li key={item.component}>
    <strong>{item.component}</strong> · {item.observation_source === "health_probe" ? "health probe" : "container inventory"} · {item.state} · observed {formatTime(item.observed_at)}
    <dl className="evaluation-facts">
      <Fact label="Runtime revision" value={item.git_revision ?? "not reported"} />
      <Fact label="Image digest" value={item.image_digest ?? "not reported"} />
    </dl>
  </li>)}</ul>;
}

function Fact({ label, value }: { label: string; value: string }) {
  return <div><dt>{label}</dt><dd><code>{value}</code></dd></div>;
}

function formatTime(value: string): string {
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? "unknown" : timestamp.toLocaleString();
}
