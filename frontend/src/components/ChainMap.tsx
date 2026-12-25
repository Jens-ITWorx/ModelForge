import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from "react";
import { AlertTriangle, CircleDashed, OctagonX } from "lucide-react";

import { chainColumns, lensLaneIds, type ChainLens, type ChainModel, type ChainNode, type ChainTone } from "../lib/chain";
import { formatGiB } from "../lib/format";
import { Tick } from "../lib/motion";
import { capabilityLabel } from "../lib/user-language";

const NODE_H = 48;
const NODE_GAP = 14;
const PAD_Y = 18;
const MIN_HEIGHT = 250;
/** Column widths in shares of the map: a route is a gate in a channel, the GPU a vessel. */
const COLUMN_SHARE = [1, 1.08, 0.3, 1.08, 1.16];
const SHARE_TOTAL = COLUMN_SHARE.reduce((sum, share) => sum + share, 0);
/** A channel widens with the number of AI-taken it carries. */
const channelWidth = (lanes: number) => Math.min(5 + (lanes - 1) * 3, 14);

export const toneLabel: Record<ChainTone, string> = {
  ok: "in orde", attention: "aandacht nodig", blocked: "geblokkeerd", idle: "inactief", unknown: "status onbekend",
};

const gapLabel = { route: "geen route", model: "geen model", gpu: "geen GPU gemeld" } as const;
const unresolvedLabel = { gpu: "GPU niet geladen" } as const;

function freeVram(node: ChainNode): string | null {
  if (node.ref.kind !== "gpu" || !node.ref.snapshot?.budget) return null;
  return `${formatGiB(node.ref.snapshot.budget.schedulable_free_vram_bytes)} planbaar vrij`;
}

/** The spoken name of a node: column, title, owner (for tasks), state words and what follows. */
function nodeName(node: ChainNode, model: ChainModel): string {
  const column = chainColumns.find((item) => item.key === node.column)!.label;
  const owner = node.ref.kind === "task" ? ` (${node.ref.project.name})` : "";
  const parts = [toneLabel[node.tone]];
  if (node.live) parts.push("recent gebruikt");
  if (node.gap) parts.push(gapLabel[node.gap]);
  if (node.unresolved) parts.push(unresolvedLabel[node.unresolved]);
  const vram = freeVram(node);
  if (vram) parts.push(vram);
  if (node.column === "route" || node.column === "model" || node.column === "gpu") {
    const tasks = node.laneIds.length;
    if (tasks) parts.push(`${tasks} ${tasks === 1 ? "AI-taak" : "AI-taken"}`);
  }
  void model;
  return `${column}: ${nodeTitle(node)}${owner}, ${parts.join(", ")}`;
}

export const lensOptions: ReadonlyArray<{ key: ChainLens; label: string; count: (model: ChainModel) => number; hint: string }> = [
  { key: "all", label: "Alles", count: (model) => model.counts.tasks, hint: "Alle AI-taken in de keten" },
  { key: "attention", label: "Aandacht", count: (model) => model.counts.attention, hint: "AI-taken met een blokkade, ontbrekende schakel of open controle" },
  { key: "changes", label: "Wijzigingen", count: (model) => model.counts.changes, hint: "AI-taken met een lopende modelwijziging" },
  { key: "capacity", label: "Capaciteit", count: (model) => model.counts.capacity, hint: "AI-taken die tot op een GPU zijn gekoppeld" },
];

export function nodeTitle(node: ChainNode): string {
  return node.column === "task" ? capabilityLabel(node.label) : node.label;
}

function ToneMark({ tone }: { tone: ChainTone }) {
  if (tone === "attention") return <AlertTriangle className="tone-mark" size={12} aria-hidden="true" />;
  if (tone === "blocked") return <OctagonX className="tone-mark" size={12} aria-hidden="true" />;
  if (tone === "unknown") return <CircleDashed className="tone-mark" size={12} aria-hidden="true" />;
  // A healthy node carries no mark at rest: only deviations draw the eye.
  return <span className="tone-slot" aria-hidden="true" />;
}

/** The GPU as a crucible: the level is the share of VRAM the scheduler can no longer plan. */
function CrucibleFill({ node }: { node: ChainNode }) {
  if (node.ref.kind !== "gpu") return null;
  const budget = node.ref.snapshot?.budget;
  if (!budget || budget.total_vram_bytes <= 0) return <span className="crucible-copy"><span className="node-detail">VRAM niet gemeten</span></span>;
  const used = Math.min(1, Math.max(0, (budget.total_vram_bytes - budget.schedulable_free_vram_bytes) / budget.total_vram_bytes));
  return <>
    <span className="crucible-fill" aria-hidden="true" style={{ transform: `scaleY(${used})` }} />
    <span className="crucible-level" aria-hidden="true" style={{ top: `${(1 - used) * 100}%` }} />
    {/* The figure sits in the metal when it fits, otherwise it floats on the surface. */}
    <span className={used >= 0.42 ? "crucible-copy submerged" : "crucible-copy"} style={used >= 0.42 ? undefined : { bottom: `${used * 100}%` }}><span className="crucible-free">{formatGiB(budget.schedulable_free_vram_bytes)}</span><span className="crucible-total">vrij van {formatGiB(budget.total_vram_bytes)}</span></span>
  </>;
}

export function LensBar({ model, lens, onLens }: { model: ChainModel; lens: ChainLens; onLens: (lens: ChainLens) => void }) {
  return <div className="lens-bar" role="group" aria-label="Focuslens">
    {lensOptions.map((option) => {
      const count = option.count(model);
      // Capacity counts every lane on a GPU, so its number is not a signal; it shows a mark only while a GPU is under pressure.
      const gpuStrain = option.key === "capacity" && model.columns.gpu.some((node) => node.tone === "attention" || node.tone === "blocked");
      return <button key={option.key} type="button" aria-pressed={lens === option.key} title={option.hint} onClick={() => onLens(lens === option.key && option.key !== "all" ? "all" : option.key)}
        className={(option.key === "attention" && count) || gpuStrain ? "lens-signal" : undefined}>
        <span>{option.label}</span>{(option.key === "attention" || option.key === "changes") && count ? <Tick className="lens-count" value={count} /> : null}
        {gpuStrain ? <AlertTriangle className="lens-mark" size={11} aria-label="GPU onder druk" /> : null}
      </button>;
    })}
  </div>;
}

export function ChainMap({ model, lens, selectedId, focusLaneIds, onSelect, empty }: {
  model: ChainModel;
  lens: ChainLens;
  selectedId: string | null;
  focusLaneIds: string[] | null;
  onSelect: (id: string | null) => void;
  empty?: ReactNode;
}) {
  const frame = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [hoverId, setHoverId] = useState<string | null>(null);
  // The build-up animation plays once per browser session, on the first map with data.
  const [reveal, setReveal] = useState(() => {
    try {
      if (window.sessionStorage.getItem("modelforge.chain-revealed")) return false;
      window.sessionStorage.setItem("modelforge.chain-revealed", "1");
      return true;
    } catch { return false; }
  });
  useEffect(() => {
    if (!reveal) return;
    const timer = window.setTimeout(() => setReveal(false), 1600);
    return () => window.clearTimeout(timer);
  }, [reveal]);

  useLayoutEffect(() => {
    const element = frame.current;
    if (!element) return;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry!.contentRect.width)));
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const maxRows = Math.max(1, ...chainColumns.map((column) => model.columns[column.key].length));
  const height = Math.max(MIN_HEIGHT, maxRows * (NODE_H + NODE_GAP) - NODE_GAP + PAD_Y * 2);
  const gutter = Math.max(34, Math.round(width * 0.052));
  const columns = useMemo(() => {
    const unit = width > 0 ? (width - gutter * (chainColumns.length - 1)) / SHARE_TOTAL : 0;
    let x = 0;
    return COLUMN_SHARE.map((share) => { const column = { x, width: unit * share }; x += column.width + gutter; return column; });
  }, [width, gutter]);

  const positions = useMemo(() => {
    const result = new Map<string, { x: number; y: number; width: number; height: number }>();
    chainColumns.forEach((column, columnIndex) => {
      const list = model.columns[column.key];
      // Vessels share the full height of the map; every other node has one fixed plate size.
      const nodeHeight = column.key === "gpu" && list.length ? Math.max(NODE_H, (height - PAD_Y * 2 - NODE_GAP * (list.length - 1)) / list.length) : NODE_H;
      const block = list.length * (nodeHeight + NODE_GAP) - NODE_GAP;
      const top = Math.max(PAD_Y, (height - block) / 2);
      list.forEach((node, index) => result.set(node.id, { ...columns[columnIndex]!, y: top + index * (nodeHeight + NODE_GAP), height: nodeHeight }));
    });
    return result;
  }, [model, height, columns]);

  /** Where each channel leaves and enters a plate: side by side, in the order of the other end. */
  const ports = useMemo(() => {
    const centre = (id: string) => { const at = positions.get(id); return at ? at.y + at.height / 2 : 0; };
    const offsets = new Map<string, number>();
    const spread = (side: "from" | "to") => {
      const groups = new Map<string, typeof model.edges>();
      for (const edge of model.edges) groups.set(edge[side], [...(groups.get(edge[side]) ?? []), edge]);
      const other = side === "from" ? "to" : "from";
      for (const [id, edges] of groups) {
        const column = model.nodes.get(id)?.column;
        if (column === "route" || column === "gpu") continue;
        const spacing = Math.min(15, (NODE_H - 14) / edges.length);
        [...edges].sort((a, b) => centre(a[other]) - centre(b[other])).forEach((edge, index) => offsets.set(`${side}:${edge.id}`, (index - (edges.length - 1) / 2) * spacing));
      }
    };
    spread("from"); spread("to");
    return offsets;
  }, [model, positions]);

  const lensSet = lensLaneIds(model, lens);
  const hoverNode = hoverId ? model.nodes.get(hoverId) ?? null : null;
  const hoverSet = hoverNode ? new Set(hoverNode.laneIds) : null;
  const focusSet = focusLaneIds ? new Set(focusLaneIds) : null;
  const selectedNode = selectedId ? model.nodes.get(selectedId) ?? null : null;
  const selectedSet = selectedNode ? new Set(selectedNode.laneIds) : null;
  // The most transient signal wins: a hovered node, then a work-list focus, then the lens; a
  // selection only highlights its lanes when nothing else asks for attention.
  const activeSet = hoverSet ?? focusSet ?? lensSet ?? selectedSet;
  const pointer = hoverNode ?? (activeSet === selectedSet ? selectedNode : null);
  const nodeActive = (node: ChainNode) => {
    if (!activeSet) return true;
    if (pointer?.id === node.id || selectedId === node.id) return true;
    if (lens === "capacity" && activeSet === lensSet && node.column === "gpu") return true;
    return node.laneIds.some((id) => activeSet.has(id));
  };
  const edgeActive = (laneIds: string[]) => !activeSet || laneIds.some((id) => activeSet.has(id));

  const hasProjects = model.columns.project.length > 0;

  // One tab stop for the whole map; arrow keys move between nodes (roving tabindex).
  const order = useMemo(() => chainColumns.map((column) => model.columns[column.key]), [model]);
  const [cursorId, setCursorId] = useState<string | null>(null);
  const tabbableId = (cursorId && model.nodes.has(cursorId) ? cursorId : null) ?? (selectedId && model.nodes.has(selectedId) ? selectedId : null) ?? order.find((list) => list.length)?.[0]?.id ?? null;
  function moveFocus(event: KeyboardEvent<HTMLDivElement>) {
    if (!tabbableId) return;
    const current = model.nodes.get(tabbableId)!;
    const columnIndex = chainColumns.findIndex((column) => column.key === current.column);
    const list = order[columnIndex]!;
    const rowIndex = list.indexOf(current);
    let next: ChainNode | undefined;
    if (event.key === "ArrowDown") next = list[Math.min(list.length - 1, rowIndex + 1)];
    else if (event.key === "ArrowUp") next = list[Math.max(0, rowIndex - 1)];
    else if (event.key === "Home") next = list[0];
    else if (event.key === "End") next = list[list.length - 1];
    else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      const step = event.key === "ArrowRight" ? 1 : -1;
      for (let index = columnIndex + step; index >= 0 && index < order.length && !next; index += step) {
        const candidates = order[index]!;
        // Prefer a node on the same lane, then the nearest row.
        next = candidates.find((node) => node.laneIds.some((id) => current.laneIds.includes(id)))
          ?? candidates[Math.min(candidates.length - 1, Math.round(rowIndex * candidates.length / Math.max(1, list.length)))];
      }
    } else return;
    event.preventDefault();
    if (!next) return;
    setCursorId(next.id);
    document.querySelector<HTMLElement>(`[data-node-id="${CSS.escape(next.id)}"]`)?.focus();
  }

  return <div className="chain-frame" ref={frame} role="group" aria-label="Ketenkaart: van project tot GPU. Pijltjestoetsen verplaatsen, Enter opent de inspector." tabIndex={-1}>
    <div className="chain-heads" aria-hidden="true">
      {chainColumns.map((column, index) => <div key={column.key} className={`chain-head${pointer?.column === column.key ? " cross" : ""}`} style={{ left: columns[index]!.x, width: columns[index]!.width }}>
        <span className="chain-step">{index + 1}</span><span className="micro-label">{column.label}</span>
      </div>)}
    </div>
    <div className={`chain-canvas${activeSet ? " dimming" : ""}${reveal ? " reveal" : ""}`} style={{ height }} onMouseLeave={() => setHoverId(null)} onKeyDown={moveFocus}>
      {width > 0 ? <svg className="chain-edges" width={width} height={height} aria-hidden="true">
        <defs>
          {/* The channel heats up on its way to the GPU: colour is position in the chain, not decoration. */}
          <linearGradient id="chain-heat" gradientUnits="userSpaceOnUse" x1="0" x2={width} y1="0" y2="0">
            <stop offset="0" stopColor="var(--heat-low)" /><stop offset=".62" stopColor="var(--heat)" /><stop offset="1" stopColor="var(--heat-high)" />
          </linearGradient>
        </defs>
        {model.columns.route.map((node) => {
          const at = positions.get(node.id)!;
          const lanes = node.laneIds.length;
          // A rectangle, not a line: a gradient on a perfectly level stroke has no height to paint.
          return <rect key={`gate-${node.id}`} className={`chain-through${node.live ? " live" : ""}${nodeActive(node) ? "" : " dim"}`} x={at.x - 1} width={at.width + 2} y={at.y + at.height / 2 - channelWidth(lanes) / 2} height={channelWidth(lanes)} fill={node.live ? "url(#chain-heat)" : undefined} />;
        })}
        {model.edges.map((edge) => {
          const from = positions.get(edge.from); const to = positions.get(edge.to);
          if (!from || !to) return null;
          const x1 = from.x + from.width; const y1 = from.y + from.height / 2 + (ports.get(`from:${edge.id}`) ?? 0);
          const x2 = to.x;
          const y2 = model.nodes.get(edge.to)?.column === "gpu" ? Math.min(to.y + to.height - 12, Math.max(to.y + 12, y1)) : to.y + to.height / 2 + (ports.get(`to:${edge.id}`) ?? 0);
          const bend = (x2 - x1) * 0.5;
          const d = `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2},${y2}`;
          const active = edgeActive(edge.laneIds);
          const step = chainColumns.findIndex((column) => edge.from.startsWith(`${column.key}:`));
          const traced = selectedSet && edge.laneIds.some((id) => selectedSet.has(id));
          const size = channelWidth(edge.laneIds.length);
          return <g key={edge.id} className={`chain-edge tone-${edge.tone}${edge.live ? " live" : ""}${active ? "" : " dim"}`} style={{ "--col": step } as CSSProperties}>
            <path className="channel" d={d} pathLength={100} stroke={edge.live ? "url(#chain-heat)" : undefined} style={{ strokeWidth: size }} />
            {edge.live && active ? <path className="edge-pulse" d={d} pathLength={100} style={{ strokeWidth: Math.max(2, size * 0.36) }} /> : null}
            {traced ? <path key={`trace-${selectedId}`} className="edge-trace" d={d} pathLength={100} style={{ "--step": step } as CSSProperties} /> : null}
          </g>;
        })}
        {model.lanes.filter((lane) => lane.gap || lane.unresolved).map((lane) => {
          const last = positions.get(lane.path[lane.path.length - 1]!);
          if (!last) return null;
          const x = last.x + last.width; const y = last.y + last.height / 2;
          const active = edgeActive([lane.id]);
          return <g key={`gap-${lane.id}`} className={`${lane.gap ? "chain-gap" : "chain-unknown"}${active ? "" : " dim"}`}>
            <line x1={x} x2={x + gutter * 0.6} y1={y} y2={y} />
            {lane.gap ? <rect x={x + gutter * 0.6} y={y - 10} width={5} height={20} rx={1} /> : <text x={x + gutter * 0.6 + 6} y={y + 4.5}>?</text>}
          </g>;
        })}
      </svg> : null}

      {width > 0 ? chainColumns.flatMap((column) => model.columns[column.key].map((node) => {
        const position = positions.get(node.id)!;
        const selected = selectedId === node.id;
        return <button key={node.id} type="button" data-node-id={node.id} tabIndex={node.id === tabbableId ? 0 : -1}
          className={`chain-node col-${node.column} tone-${node.tone}${selected ? " selected" : ""}${nodeActive(node) ? "" : " dim"}${node.live ? " live" : ""}`}
          style={{ left: position.x, top: position.y, width: position.width, height: position.height, "--col": chainColumns.findIndex((item) => item.key === node.column), "--row": model.columns[node.column].indexOf(node) } as CSSProperties}
          aria-pressed={selected}
          aria-label={nodeName(node, model)}
          onMouseEnter={() => setHoverId(node.id)} onFocus={() => { setHoverId(node.id); setCursorId(node.id); }} onBlur={() => setHoverId(null)}
          onClick={() => onSelect(selected ? null : node.id)}>
          <ToneMark tone={node.tone} />
          <span className="node-copy"><span className="node-label">{nodeTitle(node)}</span><span className="node-detail">{node.gap ? gapLabel[node.gap] : node.unresolved ? unresolvedLabel[node.unresolved] : node.detail}</span></span>
          {node.live && node.column === "task" ? <span className="live-dot" aria-hidden="true" /> : null}
          <CrucibleFill node={node} />
        </button>;
      })) : null}

      {/* The empty state never waits for layout: before the first measurement it fills the canvas. */}
      {!hasProjects ? <div className="chain-empty" style={width > 0 ? { left: 0, width: Math.max(0, columns[4]!.x - gutter), top: PAD_Y, height: height - PAD_Y * 2 } : { inset: PAD_Y }}>{empty}</div> : null}
    </div>
  </div>;
}
