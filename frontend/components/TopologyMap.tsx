"use client";
import { useMemo, useState } from "react";
import type { Health, SimulatorStatus } from "../services/api";

type Props = {
  topology: SimulatorStatus["topology"];
  faults: SimulatorStatus["active_faults"];
  health: Health[];
  selectedId: string;
  onSelect: (machineId: string) => void;
};

const STATUS_FILL: Record<string, string> = {
  CRITICAL: "#fee2e2",
  WARNING: "#fef3c7",
  HEALTHY: "#ecfdf5",
  OFFLINE: "#f1f5f9",
  NO_DATA: "#f8fafc",
};
const STATUS_STROKE: Record<string, string> = {
  CRITICAL: "#dc2626",
  WARNING: "#d97706",
  HEALTHY: "#059669",
  OFFLINE: "#94a3b8",
  NO_DATA: "#cbd5e1",
};

const NODE_W = 150;
const NODE_H = 46;
const COL_GAP = 90;
const ROW_GAP = 26;
const PAD = 28;

/**
 * Dependency map of the simulated data center. Columns are racks, arrows point from a
 * service to what it depends on. An arrow turns red when the server it points to is
 * in trouble, so a cascading slowdown is visible at a glance. Click a server to select it.
 */
export default function TopologyMap({ topology, faults, health, selectedId, onSelect }: Props) {
  const [hoverId, setHoverId] = useState<string | null>(null);

  const layout = useMemo(() => {
    const racks = Array.from(new Set(topology.map((n) => n.rack))).sort();
    const pos = new Map<string, { x: number; y: number }>();
    let maxRows = 0;
    racks.forEach((rack, col) => {
      const nodes = topology.filter((n) => n.rack === rack);
      maxRows = Math.max(maxRows, nodes.length);
      nodes.forEach((n, row) => {
        pos.set(n.machine_id, { x: PAD + col * (NODE_W + COL_GAP), y: PAD + 18 + row * (NODE_H + ROW_GAP) });
      });
    });
    const width = PAD * 2 + racks.length * NODE_W + (racks.length - 1) * COL_GAP;
    const height = PAD * 2 + 18 + maxRows * NODE_H + (maxRows - 1) * ROW_GAP;
    return { racks, pos, width, height };
  }, [topology]);

  const statusOf = (id: string) => health.find((h) => h.machine_id === id)?.status ?? "NO_DATA";
  const troubled = (id: string) =>
    faults.some((f) => f.machine_id === id) || ["CRITICAL", "WARNING"].includes(statusOf(id));
  const idOf = (ref: string) =>
    topology.find((n) => n.machine_id === ref || n.hostname === ref)?.machine_id ?? ref;

  const edges = topology.flatMap((n) =>
    n.depends_on.map((dep) => ({ from: n.machine_id, to: idOf(dep) })).filter((e) => layout.pos.has(e.to))
  );
  const focusId = hoverId ?? selectedId;

  return (
    <div className="overflow-x-auto">
      <svg
        viewBox={`0 0 ${layout.width} ${layout.height}`}
        width={layout.width}
        height={layout.height}
        role="group"
        aria-label="Server dependency map"
        className="max-w-none"
      >
        <defs>
          {["#94a3b8", "#dc2626"].map((c) => (
            <marker key={c} id={`arrow-${c.slice(1)}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
              <path d="M0,0 L10,5 L0,10 z" fill={c} />
            </marker>
          ))}
        </defs>

        {layout.racks.map((rack, col) => (
          <text key={rack} x={PAD + col * (NODE_W + COL_GAP)} y={PAD} fontSize={11} fill="#64748b" fontWeight={600}>
            {rack.replace("-", " ").replace(/^\w/, (c) => c.toUpperCase())}
          </text>
        ))}

        {edges.map((e) => {
          const a = layout.pos.get(e.from)!;
          const b = layout.pos.get(e.to)!;
          const bad = troubled(e.to);
          const related = focusId === e.from || focusId === e.to;
          const color = bad ? "#dc2626" : "#94a3b8";
          // Leave from the side facing the target; curve between columns, straight within one
          const sameCol = a.x === b.x;
          const x1 = sameCol ? a.x + NODE_W : b.x > a.x ? a.x + NODE_W : a.x;
          const x2 = sameCol ? b.x + NODE_W : b.x > a.x ? b.x : b.x + NODE_W;
          const y1 = a.y + NODE_H / 2;
          const y2 = b.y + NODE_H / 2;
          const bend = sameCol ? 40 : (x2 - x1) / 2;
          const d = sameCol
            ? `M${x1},${y1} C${x1 + bend},${y1} ${x2 + bend},${y2} ${x2 + 2},${y2}`
            : `M${x1},${y1} C${x1 + bend},${y1} ${x2 - bend},${y2} ${x2 + (b.x > a.x ? -2 : 2)},${y2}`;
          return (
            <path
              key={`${e.from}-${e.to}`}
              d={d}
              fill="none"
              stroke={color}
              strokeWidth={related ? 2.5 : 1.5}
              strokeOpacity={focusId && !related ? 0.3 : 1}
              strokeDasharray={bad ? undefined : "4 3"}
              markerEnd={`url(#arrow-${color.slice(1)})`}
            />
          );
        })}

        {topology.map((n) => {
          const p = layout.pos.get(n.machine_id)!;
          const status = statusOf(n.machine_id);
          const fault = faults.find((f) => f.machine_id === n.machine_id);
          const selected = selectedId === n.machine_id;
          return (
            <g
              key={n.machine_id}
              role="button"
              tabIndex={0}
              aria-pressed={selected}
              aria-label={`${n.hostname}, ${status.toLowerCase().replace("_", " ")}${fault ? ", fault injected" : ""}`}
              onClick={() => onSelect(n.machine_id)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  onSelect(n.machine_id);
                }
              }}
              onMouseEnter={() => setHoverId(n.machine_id)}
              onMouseLeave={() => setHoverId(null)}
              onFocus={() => setHoverId(n.machine_id)}
              onBlur={() => setHoverId(null)}
              style={{ cursor: "pointer", outline: "none" }}
            >
              <rect
                x={p.x}
                y={p.y}
                width={NODE_W}
                height={NODE_H}
                rx={6}
                fill={STATUS_FILL[status] ?? "#fff"}
                stroke={selected ? "#2563eb" : STATUS_STROKE[status] ?? "#cbd5e1"}
                strokeWidth={selected ? 2.5 : 1.25}
              />
              <text x={p.x + 10} y={p.y + 19} fontSize={12} fontWeight={600} fill="#0f172a">
                {n.hostname}
              </text>
              <text x={p.x + 10} y={p.y + 35} fontSize={10.5} fill={fault ? "#b91c1c" : "#64748b"}>
                {fault ? fault.fault_type.replace(/_/g, " ") : n.role}
              </text>
            </g>
          );
        })}
      </svg>
      <p className="mt-2 text-[11px] text-slate-500">
        Arrows point to what a server depends on. A solid red arrow means that dependency is in trouble.
      </p>
    </div>
  );
}
