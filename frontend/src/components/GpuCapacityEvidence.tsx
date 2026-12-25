import "./gpu-capacity-evidence.css";
import { useEffect, useState } from "react";
import { Gauge, Layers3, Ruler } from "lucide-react";
import { formatGpuBytes, gpuEvidence } from "../lib/gpu-evidence";
import type { AcceleratorState, NodeState, SchedulerBudget } from "../types";

const copy = {
  nl: {
    title: "Capaciteitsverdeling: meetwaarden en planning",
    measurement: "Gemeten VRAM", fresh: "Recente meting", stale: "Laatste bekende meting",
    pending: "Softwareboekingen", planning: "Plannerinschatting", used: "Gebruikt", free: "Fysiek vrij",
    total: "Totaal", resident: "ModelForge resident", leases: "Nog niet gematerialiseerde leases",
    reserve: "Veiligheidsmarge", room: "Planbare vrije ruimte", unavailable: "niet beschikbaar",
    notConfirmed: "Planning niet bevestigd", noSample: "Geen bevestigde VRAM-meting",
    attribution: "Extern / onbekend",
    leaseNote: "Resident geheugen kan al in de fysiek gebruikte VRAM zitten. Deze boekingen zijn geen extra stukken van de meetbalk.",
    planNote: "Schatting van de scheduler, geen toewijzing of garantie. Een dry run geeft de beslissing voor één workload.",
  },
  en: {
    title: "Capacity evidence: observation and planning",
    measurement: "Measured VRAM", fresh: "Recent sample", stale: "Last known sample",
    pending: "Software commitments", planning: "Scheduler estimate", used: "Used", free: "Physically free",
    total: "Total", resident: "ModelForge resident", leases: "Unmaterialized leases",
    reserve: "Safety reserve", room: "Schedulable free", unavailable: "not available",
    notConfirmed: "Planning not confirmed", noSample: "No confirmed VRAM sample",
    attribution: "External / unmanaged",
    leaseNote: "Resident memory can already be part of physical usage. Commitments are not additional pieces of the measurement bar.",
    planNote: "Scheduler estimate, not an allocation or guarantee. A dry run reports the decision for one workload.",
  },
} as const;

export function useGpuEvidenceTime(): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const refresh = () => setNow(Date.now());
    const timer = window.setInterval(refresh, 5_000);
    document.addEventListener("visibilitychange", refresh);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", refresh); };
  }, []);
  return now;
}

function SampleTime({ timestamp }: { timestamp: string }) {
  return <time dateTime={timestamp}>{new Date(timestamp).toLocaleString()}</time>;
}

export function GpuCapacityEvidence({ budget, hardware, now, language = "nl", refreshFailed }: {
  budget: SchedulerBudget | null;
  hardware?: { node: NodeState; accelerator: AcceleratorState };
  now: number;
  language?: keyof typeof copy;
  refreshFailed?: boolean;
}) {
  const labels = copy[language];
  const { measurement, plannerFree, plannerCurrent } = gpuEvidence(budget, now, hardware, refreshFailed);
  const bytes = (value: number | null | undefined) => formatGpuBytes(value, labels.unavailable);
  const percent = measurement?.total ? measurement.used / measurement.total * 100 : null;
  return <section className="gpu-capacity-evidence" aria-label={labels.title}>
    <h3>{labels.title}</h3>
    <div className="gpu-evidence-line">
      <header><Gauge size={16} aria-hidden="true" /><strong>{labels.measurement}</strong>
        {measurement && <small>{measurement.current ? labels.fresh : labels.stale} · <SampleTime timestamp={measurement.at} /></small>}
      </header>
      {measurement ? <>
        {percent !== null && <div className="gpu-measured-meter" aria-hidden="true"><span style={{ width: `${percent}%` }} /></div>}
        <dl><div><dt>{labels.used}</dt><dd>{bytes(measurement.used)}</dd></div><div><dt>{labels.free}</dt><dd>{bytes(measurement.free)}</dd></div><div><dt>{labels.total}</dt><dd>{bytes(measurement.total)}</dd></div></dl>
      </> : <p>{labels.noSample}</p>}
    </div>
    {budget && <>
      <div className="gpu-evidence-line">
        <header><Layers3 size={16} aria-hidden="true" /><strong>{labels.pending}</strong></header>
        <dl><div><dt>{labels.resident}</dt><dd>{bytes(budget.resident_vram_bytes)}</dd></div><div><dt>{labels.leases}</dt><dd>{bytes(budget.leased_vram_bytes)}</dd></div><div><dt>{labels.attribution}</dt><dd>{bytes(plannerCurrent ? budget.external_vram_bytes : null)}</dd></div></dl>
        <p>{labels.leaseNote}</p>
      </div>
      <div className="gpu-evidence-line gpu-evidence-planning">
        <header><Ruler size={16} aria-hidden="true" /><strong>{labels.planning}</strong>
          {budget.observed_at && Number.isFinite(Date.parse(budget.observed_at)) && <small><SampleTime timestamp={budget.observed_at} /></small>}
        </header>
        <dl><div><dt>{labels.room}</dt><dd>{plannerFree === null ? labels.notConfirmed : bytes(plannerFree)}</dd></div><div><dt>{labels.reserve}</dt><dd>{bytes(budget.safety_reserve_bytes)}</dd></div></dl>
        <p>{labels.planNote}</p>
      </div>
    </>}
  </section>;
}
