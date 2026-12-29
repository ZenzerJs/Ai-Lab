import { useEffect, useId, useRef, useState } from "react";
import {
  formatCurrency,
  formatDecimal,
  formatPercent,
} from "../../lib/formatters";
import { lineageEdges, type LineagePoint } from "../../lib/lineage";
import { finite } from "../../lib/workspace";

type Props = {
  points: LineagePoint[];
  extent?: LineagePoint[];
  zoom?: number;
  model: string;
  axis: string;
  priced: boolean;
  xValue: (p: LineagePoint) => number | null | undefined;
  frontier: Set<string>;
  active: string;
  locked: string | null;
  inspect: (version: string | null) => void;
  select: (version: string) => void;
  regression: (p: LineagePoint) => boolean;
};

type Dot = { x: number; y: number; point: LineagePoint };

// Place labels in screen pixels, reserving space for every point before
// placing the first label. Keep leader lines for displaced labels.
function placeLabels(dots: Dot[], left: number, right: number, bottom: number) {
  const boxes = dots.map(({ x, y }) => ({ x, y, w: 14, h: 14 }));
  return dots.map(({ point, x, y }) => {
    const w = point.label.length * 3.85 + 5;
    const candidates = [];
    for (const offset of [-26, 26, 0, -50, 50, -74, 74]) {
      for (const shift of [0, w + 19, -w - 19]) {
        const cx = Math.max(left + w, Math.min(right - w, x + shift));
        const cy = y + offset;
        if (cy < 33 || cy > bottom + 6) continue;
        const clashes = boxes.filter(
          (b) => Math.abs(cx - b.x) < w + b.w && Math.abs(cy - b.y) < 11 + b.h
        ).length;
        candidates.push({
          x: cx,
          y: cy,
          w,
          h: 11,
          score: clashes * 1000 + Math.hypot(cx - x, cy - y),
        });
      }
    }
    const best = candidates.sort((a, b) => a.score - b.score)[0];
    boxes.push(best);
    return best;
  });
}

function domain(low: number, high: number, count: number, padding: number) {
  const span = Math.max(high - low, high * 0.15, 0.00001);
  const raw = span / count;
  const factor = 10 ** Math.floor(Math.log10(raw));
  const step =
    ([1, 2, 2.5, 5, 10].find((n) => n * factor >= raw) ?? 10) * factor;
  const min = Math.max(0, Math.floor((low - span * padding) / step) * step);
  const max = Math.ceil((high + span * padding) / step) * step;
  const ticks = Array.from(
    { length: 1 + Math.round((max - min) / step) },
    (_, i) => min + i * step
  );
  return { min, max, ticks, step };
}

export function ParetoPlot({
  points,
  extent = [],
  zoom = 1,
  model,
  axis,
  priced,
  xValue,
  frontier,
  active,
  locked,
  inspect,
  select,
  regression,
}: Props) {
  const wrapper = useRef<HTMLDivElement>(null);
  const [viewport, setWidth] = useState(650);
  const width = viewport * zoom;
  const [links, setLinks] = useState(false);
  const marker = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  useEffect(() => {
    const node = wrapper.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width > 0)
        setWidth(Math.max(220, Math.floor(entry.contentRect.width)));
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const project = (entries: LineagePoint[]) =>
    entries.flatMap((point) => {
      const val = xValue(point);
      return finite(val) && finite(point.pass_rate)
        ? [{ point, val, pass: point.pass_rate * 100 }]
        : [];
    });
  const valid = project(points);
  const all = valid.concat(project(extent));
  const maxN = Math.max(1, ...all.map((d) => d.point.n_runs ?? 0));
  const xs = all.map((p) => p.val);
  const ys = all.map((p) => p.pass);
  const x = domain(
    xs.length ? Math.min(...xs) : 0,
    xs.length ? Math.max(...xs) : 1,
    Math.max(2, Math.floor((width - 75) / 92)),
    0.07
  );
  const yMin = Math.max(0, Math.floor((Math.min(100, ...ys) - 5) / 10) * 10);
  const yStep = yMin < 40 ? 20 : yMin < 80 ? 10 : 5;
  const yStart = Math.floor(yMin / yStep) * yStep;
  const left = 46,
    right = width - 26,
    top = 62,
    bottom = width < 420 ? 310 : 316;
  const sx = (val: number) =>
    left + ((val - x.min) / (x.max - x.min)) * (right - left);
  const sy = (pct: number) =>
    bottom - ((pct - yStart) / (100 - yStart)) * (bottom - top);
  const dots = valid.map(({ val, pass, point }) => ({
    x: sx(val),
    y: sy(pass),
    point,
  }));
  const cursor = dots.find((d) => d.point.version === active);
  const cursorX = cursor?.x;
  useEffect(() => {
    const node = wrapper.current;
    if (!node) return;
    if (zoom === 1) node.scrollLeft = 0;
    else if (
      cursorX != null &&
      (cursorX < node.scrollLeft + 25 ||
        cursorX > node.scrollLeft + viewport - 25)
    )
      node.scrollLeft = cursorX - viewport / 2;
  }, [zoom, viewport, cursorX]);
  const labels = placeLabels(dots, left - 10, right + 15, bottom);
  const efficient = dots
    .filter((d) => frontier.has(d.point.version))
    .sort((a, b) => a.x - b.x);
  const frontierPath = efficient
    .map(({ x, y }, i) => (i ? `H${x}V${y}` : `M${x} ${y}`))
    .join(" ");
  const digits = Math.max(
    priced ? 2 : 0,
    Math.min(
      6,
      Math.ceil(-Math.log10(x.step)) +
        (x.step.toExponential().startsWith("2.5") ? 1 : 0)
    )
  );
  const stride = Math.max(
    1,
    Math.ceil(((x.ticks.length - 1) * 65) / (right - left))
  );
  return (
    <>
      <div className="frontier-key">
        <span>
          <i className="dot-pareto" />
          Pareto frontier
        </span>
        <span>
          <i className="dot-governed" />
          Other versions
        </span>
        {dots.some((d) => regression(d.point)) && (
          <span>
            <i className="dot-regression" />
            {priced ? "Higher cost" : "More tools"} vs baseline
          </span>
        )}
        <label>
          <input
            type="checkbox"
            checked={links}
            onChange={(e) => setLinks(e.target.checked)}
          />
          Version paths
        </label>
      </div>
      <div className="lineage-svg-wrap" ref={wrapper}>
        {!dots.length ? (
          <p className="empty-inline">
            No versions have both a pass rate and a value for this axis.
          </p>
        ) : (
          <svg
            viewBox={`0 0 ${width} ${bottom + 58}`}
            role="group"
            aria-label={`Pareto frontier plot for ${model}: ${axis} versus pass rate`}
            className="lineage-svg"
            style={{ width: `${zoom * 100}%`, maxWidth: "none" }}
          >
            <g aria-hidden="true">
              <defs>
                <marker
                  id={`flow-${marker}`}
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto"
                >
                  <path d="M0 0L10 5L0 10Z" fill="var(--muted)" />
                </marker>
              </defs>
              {Array.from(
                { length: 1 + (100 - yStart) / yStep },
                (_, i) => yStart + i * yStep
              ).map((pct) => (
                <g key={pct}>
                  <line
                    x1={left}
                    x2={right}
                    y1={sy(pct)}
                    y2={sy(pct)}
                    stroke="var(--line)"
                  />
                  <text x={left - 9} y={sy(pct) + 4} textAnchor="end">
                    {pct}%
                  </text>
                </g>
              ))}
              {x.ticks.map(
                (t, i) =>
                  i % stride === 0 && (
                    <g key={i}>
                      <line
                        x1={sx(t)}
                        x2={sx(t)}
                        y1={top}
                        y2={bottom}
                        stroke="var(--line)"
                        strokeDasharray="3 4"
                      />
                      <text x={sx(t)} y={bottom + 23} textAnchor="middle">
                        {priced ? "$" : ""}
                        {t.toFixed(digits)}
                      </text>
                    </g>
                  )
              )}
              {cursor && (
                <text
                  x={width - 10}
                  y={13}
                  textAnchor="end"
                  className="axis-name cursor-value"
                >
                  {width > 390 && cursor.point.label + " · "}
                  {cursor.point.passed_count}/{cursor.point.n_runs} passed
                  {width > 320 &&
                    " · " +
                      (priced
                        ? formatCurrency(xValue(cursor.point))
                        : formatDecimal(xValue(cursor.point)) + " tools")}
                </text>
              )}
              <text x={left} y={13} className="axis-name">
                Pass rate ↑
              </text>
              <text
                x={(left + right) / 2}
                y={bottom + 48}
                textAnchor="middle"
                className="axis-name"
              >
                {axis}
              </text>
              {efficient.length > 0 && (
                <>
                  <path
                    d={`${frontierPath} H${right} V${bottom} H${efficient[0].x} Z`}
                    fill="var(--sea)"
                    opacity=".055"
                  />
                  <path
                    className="pareto-frontier-path"
                    d={`M${efficient[0].x} ${bottom} V${efficient[0].y} ${frontierPath} H${right}`}
                    fill="none"
                    stroke="var(--sea)"
                    strokeWidth="1.7"
                    strokeDasharray="6 4"
                  />
                </>
              )}
              {links &&
                lineageEdges(points).map((edge) => {
                  const a = dots.find((d) => d.point.version === edge.from),
                    b = dots.find((d) => d.point.version === edge.to);
                  if (!a || !b) return null;
                  const dist = Math.hypot(b.x - a.x, b.y - a.y);
                  if (dist < 28) return null;
                  const dx = (b.x - a.x) / dist,
                    dy = (b.y - a.y) / dist;
                  return (
                    <line
                      key={edge.from + edge.to}
                      x1={a.x + dx * 11}
                      x2={b.x - dx * 14}
                      y1={a.y + dy * 11}
                      y2={b.y - dy * 14}
                      stroke="var(--muted)"
                      strokeWidth="1.5"
                      strokeDasharray={
                        edge.kind === "branch" ? "3 3" : undefined
                      }
                      markerEnd={`url(#flow-${marker})`}
                    />
                  );
                })}
              {cursor && (
                <g stroke="var(--muted)" strokeDasharray="3 4" opacity=".7">
                  <path
                    d={`M${left} ${cursor.y} H${cursor.x} V${bottom}`}
                    fill="none"
                  />
                </g>
              )}
            </g>
            {dots.map(({ x, y, point: p }, i) => {
              const label = labels[i];
              const optimal = frontier.has(p.version);
              const on = active === p.version;
              const radius = Math.sqrt(16 + (56 * (p.n_runs ?? 0)) / maxN);
              const color = optimal
                ? "var(--sea)"
                : regression(p)
                  ? "var(--rust)"
                  : "var(--iris)";
              const description = `${p.label}, ${p.n_runs} runs, ${formatPercent((p.pass_rate ?? 0) * 100)} pass rate, ${priced ? formatCurrency(xValue(p)) : formatDecimal(xValue(p)) + " tools"}${optimal ? ", Pareto optimal" : ""}`;
              return (
                <g
                  className={`pareto-node${on ? " is-active" : ""}`}
                  key={p.version}
                  role="button"
                  tabIndex={0}
                  aria-label={description}
                  aria-pressed={locked === p.version}
                  onMouseEnter={() => inspect(p.version)}
                  onMouseLeave={() => inspect(null)}
                  onFocus={() => inspect(p.version)}
                  onBlur={() => inspect(null)}
                  onClick={() => select(p.version)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      select(p.version);
                    }
                  }}
                >
                  {Math.hypot(label.y - y, label.x - x) > 34 && (
                    <line
                      x1={x}
                      y1={y}
                      x2={label.x}
                      y2={label.y}
                      stroke="var(--muted)"
                      opacity=".65"
                    />
                  )}
                  <title>
                    {model} · {p.label} · {p.passed_count}/{p.n_runs} passed ·{" "}
                    {priced
                      ? formatCurrency(xValue(p))
                      : formatDecimal(xValue(p)) + " tools"}
                  </title>
                  <circle cx={x} cy={y} r="16" fill="transparent" />
                  <circle
                    cx={x}
                    cy={y}
                    r="15"
                    fill="none"
                    stroke="var(--iris)"
                    strokeDasharray="2 2"
                    className="pareto-focus-ring"
                  />
                  {on && (
                    <circle
                      cx={x}
                      cy={y}
                      r="14"
                      fill={color}
                      fillOpacity=".14"
                    />
                  )}
                  {optimal && (
                    <circle
                      cx={x}
                      cy={y}
                      r={radius + 4}
                      fill="var(--paper)"
                      stroke={color}
                      strokeWidth="1.6"
                    />
                  )}
                  <circle
                    cx={x}
                    cy={y}
                    r={radius}
                    fill={p.version === "baseline" ? "var(--paper)" : color}
                    stroke={color}
                    strokeWidth="2.5"
                  />
                  <text
                    x={label.x}
                    y={label.y + 4}
                    className="plot-label"
                    textAnchor="middle"
                  >
                    {p.label}
                  </text>
                </g>
              );
            })}
          </svg>
        )}
      </div>
      <p className="frontier-caption">
        Upper left means {priced ? "lower cost" : "fewer tool calls"} and higher
        pass rate. Larger circles mean more runs. Shading marks outcomes matched
        or beaten on both axes. Select a version to pin it.
      </p>
    </>
  );
}
