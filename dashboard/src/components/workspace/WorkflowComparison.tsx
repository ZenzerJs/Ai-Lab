import { memo, useMemo, useState } from "react";
import {
  ArrowLeft,
  ChartNoAxesCombined,
  Layers,
  Sparkles,
  Zap,
} from "lucide-react";
import {
  computeIdealZoneMetrics,
  type IdealZoneSummary,
} from "../../lib/analytics";
import { formatArm, formatCurrency } from "../../lib/formatters";
import type { RunRecord } from "../../types";

const metrics = {
  pass: "Verified pass rate",
  cost: "Cost per verified pass",
  spend: "Cost per run",
  duration: "Runtime per run",
  tools: "Tool calls per run",
};
type Metric = keyof typeof metrics;
const metricKeys = Object.keys(metrics) as Metric[];
const workflows = [
  { arm: "icm_lite", Icon: Zap },
  { arm: "icm_v3", Icon: Sparkles },
  { arm: "icm_staged", Icon: Layers },
] as const;

function comparison(zone: IdealZoneSummary, metric: Metric) {
  switch (metric) {
    case "pass":
      return {
        baseline: zone.basePassRate,
        workflow: zone.govPassRate,
        change: zone.passDeltaPp,
      };
    case "cost":
      return {
        baseline: zone.baseCostPerPass,
        workflow: zone.govCostPerPass,
        change: negate(zone.costPerPassSavingsPct),
      };
    case "spend":
      return {
        baseline: zone.baseMeanCost,
        workflow: zone.govMeanCost,
        change: negate(zone.runCostSavingsPct),
      };
    case "duration":
      return {
        baseline: zone.baseMeanDuration,
        workflow: zone.govMeanDuration,
        change: negate(zone.durationSavingsPct),
      };
    case "tools":
      return {
        baseline: zone.baseMeanTools,
        workflow: zone.govMeanTools,
        change: negate(zone.toolSavingsPct),
      };
  }
}

// Savings have the opposite sign to change from baseline.
function negate(value: number | null) {
  return value == null ? null : -value;
}

function deltaLabel(change: number | null, metric: Metric) {
  if (change == null || !Number.isFinite(change)) return { text: "—" };
  const delta = Number(change.toFixed(1));
  const favorable = metric === "pass" ? delta > 0 : delta < 0;
  const sign = delta > 0 ? "+" : delta < 0 ? "−" : "";
  return {
    text: `${sign}${Math.abs(delta).toFixed(1)}${metric === "pass" ? " pp" : "%"}`,
    tone: delta === 0 ? undefined : favorable ? "text-sea" : "text-rust",
    delta,
  };
}

type Zones = ReturnType<typeof computeIdealZoneMetrics>;

function DeltaScale({ bound }: { bound: string }) {
  return (
    <span className="delta-scale" aria-hidden="true">
      <span>−{bound}</span>
      <span>Baseline</span>
      <span>+{bound}</span>
    </span>
  );
}

export function WorkflowCharts({ zones }: { zones: Zones }) {
  const cards = workflows.map(({ arm, Icon }) => {
    const zone = zones[arm];
    const rows = metricKeys.map((metric) => ({
      metric,
      ...deltaLabel(comparison(zone, metric).change, metric),
    }));
    return { zone, Icon, rows };
  });
  // Align all workflows on the same zero and scale within each unit.
  const limits = { points: 5, percent: 10 };
  for (const { rows } of cards) {
    for (const { metric, delta } of rows) {
      const unit = metric === "pass" ? "points" : "percent";
      const step = unit === "points" ? 5 : 10;
      const bound = Math.ceil(Math.abs(delta ?? 0) / step) * step;
      limits[unit] = Math.max(limits[unit], bound);
    }
  }
  return (
    <>
      <span className="sr-only">
        All metrics compared with matched baselines
      </span>
      {cards.map(({ zone, Icon, rows }) => (
        <article className="zone-card" key={zone.arm}>
          <div className="zone-card-head">
            <h3>
              <Icon size={17} aria-hidden="true" />
              {formatArm(zone.arm)}
            </h3>
            <span>
              {zone.matchedSeries} matched · {zone.pricedSeries} priced
            </span>
          </div>
          <dl className="delta-chart">
            {rows.map(({ metric, delta, tone, text }) => {
              const limit = metric === "pass" ? limits.points : limits.percent;
              const end = delta == null ? null : 50 + (delta / limit) * 50;
              return (
                <div className="delta-row" key={metric}>
                  <dt>{metrics[metric]}</dt>
                  <dd className={tone}>
                    {text}
                    {end == null ? (
                      <span className="sr-only">Unavailable</span>
                    ) : (
                      <svg
                        className="delta-plot"
                        width="100%"
                        height="16"
                        aria-hidden="true"
                      >
                        <line
                          x1="0"
                          x2="100%"
                          y1="8"
                          y2="8"
                          stroke="var(--line)"
                          strokeWidth="2"
                        />
                        <line
                          x1="50%"
                          x2="50%"
                          y1="0"
                          y2="16"
                          stroke="var(--muted)"
                        />
                        <g className="delta-mark" stroke="currentColor">
                          <line
                            x1="50%"
                            x2={`${end}%`}
                            y1="8"
                            y2="8"
                            strokeWidth="4"
                          />
                          <circle
                            cx={`${end}%`}
                            cy="8"
                            r="4"
                            fill="var(--paper)"
                            strokeWidth="2.5"
                          />
                        </g>
                      </svg>
                    )}
                  </dd>
                  {metric === "pass" && (
                    <dd className="point-scale" aria-hidden="true">
                      <DeltaScale bound={`${limits.points} pp`} />
                    </dd>
                  )}
                </div>
              );
            })}
          </dl>
          <DeltaScale bound={`${limits.percent}%`} />
        </article>
      ))}
      <p className="delta-note">
        Pass rate changes are in percentage points (pp). Cost comparisons
        require pricing for both the workflow and its baseline. A dash means the
        comparison is unavailable.
      </p>
    </>
  );
}

function valueLabel(value: number | null, metric: Metric) {
  if (value == null) return "—";
  if (metric === "cost" || metric === "spend") return formatCurrency(value);
  const unit = metric === "pass" ? "%" : metric === "duration" ? " s" : "";
  return value.toFixed(1) + unit;
}

function PairRow({
  label,
  metric,
  value,
  max,
  detail,
}: {
  label: string;
  metric: Metric;
  value: number | null;
  max: number;
  detail?: string;
}) {
  return (
    <div className="pair-row">
      <dt>{label}</dt>
      <dd>
        {detail && <span className="pair-count">{detail} </span>}
        {valueLabel(value, metric)}
      </dd>
      {value != null && (
        <dd className="pair-track" aria-hidden="true">
          <span style={{ width: `${max > 0 ? (value / max) * 100 : 0}%` }} />
        </dd>
      )}
    </div>
  );
}

export const WorkflowComparison = memo(function WorkflowComparison({
  runs,
}: {
  runs: RunRecord[];
}) {
  const [metric, setMetric] = useState<Metric>("pass");
  const [showAll, setShowAll] = useState(false);
  const zones = useMemo(() => computeIdealZoneMetrics(runs), [runs]);
  const pairs = workflows.map(({ arm, Icon }) => ({
    zone: zones[arm],
    Icon,
    ...comparison(zones[arm], metric),
  }));
  const pass = metric === "pass";
  const priced = metric === "cost" || metric === "spend";
  const max = pass
    ? 100
    : Math.max(...pairs.flatMap((p) => [p.workflow ?? 0, p.baseline ?? 0]));

  return (
    <>
      <div className="workflow-heading">
        <div>
          <h2 id="ideal-zones-title">Workflows vs. baseline</h2>
          <p>
            Each baseline matches the workflow by task and model.{" "}
            {showAll
              ? "Values to the left decreased. Values to the right increased."
              : pass
                ? "Changes are in percentage points."
                : priced
                  ? "Both sides must have pricing."
                  : "Changes are relative to the baseline."}
          </p>
        </div>
        <div className="workflow-controls">
          {!showAll && (
            <label>
              Metric
              <select
                value={metric}
                onChange={(event) => setMetric(event.target.value as Metric)}
              >
                {Object.entries(metrics).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
          )}
          <button
            type="button"
            className="button button-outline"
            onClick={() => setShowAll(!showAll)}
          >
            {showAll ? (
              <>
                <ArrowLeft size={16} aria-hidden="true" />
                Back to {metrics[metric].toLowerCase()}
              </>
            ) : (
              <>
                <ChartNoAxesCombined size={16} aria-hidden="true" />
                All metrics
              </>
            )}
          </button>
        </div>
      </div>
      <div className="ideal-zones-grid" aria-live="polite" aria-atomic="true">
        {showAll ? (
          <WorkflowCharts zones={zones} />
        ) : (
          <>
            <span className="sr-only">{metrics[metric]}</span>
            {pairs.map(({ zone, Icon, workflow, baseline, change }) => {
              const name = formatArm(zone.arm);
              const count = priced ? zone.pricedSeries : zone.matchedSeries;
              const { delta, text, tone } = deltaLabel(change, metric);
              return (
                <article className="zone-card" key={zone.arm}>
                  <div className="zone-card-head">
                    <h3>
                      <Icon size={17} aria-hidden="true" />
                      {name}
                    </h3>
                    <span>
                      {count} {priced ? "priced" : "matched"}{" "}
                      {count === 1 ? "pair" : "pairs"}
                    </span>
                  </div>
                  {count === 0 ? (
                    <p className="zone-empty">
                      {priced
                        ? "No matched pairs with pricing."
                        : "No matched runs available."}
                    </p>
                  ) : (
                    <>
                      <div className="zone-kpi">
                        <strong className={tone}>{text}</strong>
                        <span>
                          {delta == null
                            ? "Change unavailable"
                            : "vs. baseline"}
                        </span>
                      </div>
                      <dl key={metric}>
                        <PairRow
                          label={name}
                          value={workflow}
                          metric={metric}
                          max={max}
                          detail={
                            pass
                              ? `${zone.govPassed}/${zone.govRuns}`
                              : undefined
                          }
                        />
                        <PairRow
                          label="Baseline"
                          value={baseline}
                          metric={metric}
                          max={max}
                          detail={
                            pass
                              ? `${zone.basePassed}/${zone.baseRuns}`
                              : undefined
                          }
                        />
                      </dl>
                    </>
                  )}
                </article>
              );
            })}
          </>
        )}
      </div>
    </>
  );
});
