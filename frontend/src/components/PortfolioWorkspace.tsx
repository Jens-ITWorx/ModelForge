import { useCallback, useEffect, useRef, useState } from "react";
import { Database, GitBranch, RefreshCw, ShieldAlert } from "lucide-react";

import { api } from "../lib/api";
import type { PortfolioCodeEvidence, PortfolioRepository, PortfolioRuntimeEvidence } from "../types";
import { formatDateTime } from "../lib/format";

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
      setError(cause instanceof Error ? cause.message : "De portfolio-inventaris kon niet geladen worden.");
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

  if (loading && !loaded) return <div className="state-card" role="status"><span className="state-spinner" />Opgeslagen portfolio-waarnemingen laden…</div>;

  return <div className="evaluation-stack">
    <article className="panel evaluation-boundary"><Database size={24} /><div>
      <span className="eyebrow">Broninventaris · alleen lezen</span>
      <h2>Waarnemingen van portfoliorepositories</h2>
      <p>Deze weergave leest de opgeslagen Gitea-inventaris. Ze bevraagt Gitea of runtimediensten niet rechtstreeks en het inventaris-endpoint bevat geen geschiedenis van reconciliatieruns.</p>
      <p>Een nieuwe waarneming moet door een bronverzamelaar worden ingediend. Wachtende wijzigingen verdwijnen pas nadat een latere bronsnapshot het exacte wachtende repositorytuple uitdrukkelijk aanvaardt. Deze werkruimte kan die bronsnapshot niet aanmaken of goedkeuren.</p>
    </div></article>

    <div className="panel-header">
      <div><span className="eyebrow">Portfoliostatus</span><h2>Opgeslagen inventaris</h2></div>
      <button onClick={() => void loadInventory()} disabled={refreshing} aria-busy={refreshing}>
        <RefreshCw size={15} />{refreshing ? "Vernieuwen…" : "Opgeslagen inventaris vernieuwen"}
      </button>
    </div>

    {error ? <div className="error-banner" role="alert">
      <strong>Portfolio-inventaris niet beschikbaar</strong><span>{error}</span>
      <button onClick={() => void loadInventory()} disabled={refreshing}>Portfolio-inventaris opnieuw proberen</button>
    </div> : null}

    {loaded ? <section className="metrics-grid" aria-label="Status van de portfolio-inventaris">
      <div className="metric-card"><strong>{repositories.length}</strong><span>Repositories in inventaris</span></div>
      <div className="metric-card"><strong>{linkedCount}</strong><span>Gekoppeld aan projecten</span></div>
      <div className="metric-card"><strong>{pendingCount}</strong><span>Head-beoordeling in afwachting</span></div>
      <div className="metric-card"><strong>{staleCount}</strong><span>Verouderde waarnemingen</span></div>
    </section> : null}

    {loaded && repositories.length === 0 ? <div className="state-card"><Database size={18} />Er zijn geen repositorywaarnemingen geregistreerd. Dit betekent niet dat de broninventaris met succes gecontroleerd is.</div> : null}
    {loaded && repositories.length > 0 ? <section className="project-picker" aria-label="Repositorywaarnemingen">
      {repositories.map((repository) => <RepositoryCard key={repository.id} repository={repository} />)}
    </section> : null}
  </div>;
}

function RepositoryCard({ repository }: { repository: PortfolioRepository }) {
  const linkedTo = repository.project_id === null
    ? "Niet gekoppeld"
    : `Gekoppeld aan ${repository.project_name ?? repository.project_key ?? repository.project_id}${repository.project_key ? ` (${repository.project_key})` : ""}`;

  return <article className="panel">
    <div className="panel-header"><div>
      <span className="eyebrow">{repository.source_system.toUpperCase()} · {repository.classification.replaceAll("_", " ")}</span>
      <h3>{repository.slug}</h3>
    </div><div className="evaluation-title">
      <span className={`status-chip ${repository.project_id === null ? "unverified" : "active"}`}>{linkedTo}</span>
      {repository.stale_at !== null ? <span className="status-chip stale">Verouderde waarneming</span> : null}
      {repository.pending_head_sha !== null ? <span className="status-chip pending">Head-beoordeling in afwachting</span> : null}
    </div></div>

    <dl className="evaluation-facts">
      <Fact label="Externe repository-ID" value={repository.external_repository_id} />
      <Fact label="Standaardbranch" value={repository.default_branch} />
      <Fact label="Huidige head" value={repository.head_sha} />
      <Fact label="Bronsnapshot" value={repository.snapshot_id} />
      <Fact label="Bron waargenomen" value={formatTime(repository.observed_at)} />
      <Fact label="Laatst gezien" value={formatTime(repository.last_seen_at)} />
      {repository.stale_at ? <Fact label="Als verouderd gemarkeerd" value={formatTime(repository.stale_at)} /> : null}
      <Fact label="Snapshotdigest" value={repository.snapshot_digest} />
    </dl>

    <details className="portfolio-evidence"><summary><GitBranch size={15} />Broncodebewijs ({repository.code_evidence.length})</summary>
      <CodeEvidenceList items={repository.code_evidence} emptyText="Voor deze snapshot is geen broncodebewijs geregistreerd." />
    </details>
    <details className="portfolio-evidence"><summary><Database size={15} />Runtimewaarnemingen ({repository.runtime_evidence.length})</summary>
      <RuntimeEvidenceList items={repository.runtime_evidence} emptyText="Voor deze repository zijn geen runtimewaarnemingen geregistreerd." />
    </details>

    {repository.pending_head_sha !== null ? <section className="portfolio-pending" aria-label={`Wachtende bronupdate voor ${repository.slug}`}>
      <h3><ShieldAlert size={16} />Beoordeling van wachtende bronhead</h3>
      <p>In afwachting van de exacte aanvaarde bronsnapshot. De projectkoppeling en de huidige head blijven ongewijzigd tot de indiener van de bron een overeenkomstige aanvaarde waarneming verstuurt.</p>
      <dl className="evaluation-facts">
        <Fact label="Wachtende head" value={repository.pending_head_sha} />
        <Fact label="Wachtende branch" value={repository.pending_default_branch ?? "onbekend"} />
        <Fact label="Wachtende projectsleutel" value={repository.pending_project_key ?? "geen"} />
        <Fact label="Wachtende classificatie" value={repository.pending_classification?.replaceAll("_", " ") ?? "onbekend"} />
        <Fact label="Wachtende snapshot" value={repository.pending_snapshot_id ?? "onbekend"} />
        <Fact label="Wachtend waargenomen" value={repository.pending_observed_at ? formatTime(repository.pending_observed_at) : "onbekend"} />
        <Fact label="Wachtende snapshotdigest" value={repository.pending_snapshot_digest ?? "onbekend"} />
      </dl>
      <details className="portfolio-evidence"><summary>Wachtend broncodebewijs ({repository.pending_code_evidence.length})</summary>
        <CodeEvidenceList items={repository.pending_code_evidence} emptyText="Er is geen wachtend broncodebewijs geregistreerd." />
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
    <strong>{item.component}</strong> · {item.observation_source === "health_probe" ? "gezondheidscontrole" : "containerinventaris"} · {item.state} · waargenomen {formatTime(item.observed_at)}
    <dl className="evaluation-facts">
      <Fact label="Runtimerevisie" value={item.git_revision ?? "niet gerapporteerd"} />
      <Fact label="Imagedigest" value={item.image_digest ?? "niet gerapporteerd"} />
    </dl>
  </li>)}</ul>;
}

function Fact({ label, value }: { label: string; value: string }) {
  return <div><dt>{label}</dt><dd><code>{value}</code></dd></div>;
}

function formatTime(value: string): string {
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime()) ? "onbekend" : formatDateTime(timestamp);
}
