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
import {
  BENCHMARK_SUITES,
  type BenchmarkSuiteId,
  filterRunsBySuite,
  matchesBenchmarkSuite,
} from "../../lib/suites";
import { SuiteToolbar } from "./SuiteToolbar";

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

function DeltaPlot({ delta, limit }: { delta: number; limit: number }) {
  const end = 50 + (delta / limit) * 50;
  return (
    <svg className="delta-plot" width="100%" height="24" aria-hidden="true">
      <rect y="8" width="100%" height="8" rx="2" fill="var(--line)" />
      <line
        className="delta-mark"
        x1="50%"
        x2={`${end}%`}
        y1="12"
        y2="12"
        stroke="currentColor"
        strokeWidth="10"
      />
      <line x1="50%" x2="50%" y1="3" y2="21" stroke="var(--ink)" />
    </svg>
  );
}

export function WorkflowCharts({ zones }: { zones: Zones }) {
  const rows = metricKeys.map((metric) => ({
    metric,
    cells: workflows.map(({ arm }) => ({
      arm,
      ...deltaLabel(comparison(zones[arm], metric).change, metric),
    })),
  }));
  const bound = (pass: boolean) => {
    const step = pass ? 5 : 10;
    const magnitudes = rows
      .filter((row) => (row.metric === "pass") === pass)
      .flatMap((row) => row.cells.map((cell) => Math.abs(cell.delta ?? 0)));
    return Math.ceil(Math.max(step, ...magnitudes) / step) * step;
  };
  const points = bound(true);
  const percent = bound(false);
  return (
    <div className="delta-matrix">
      <div className="matrix-header" aria-hidden="true">
        <span>Change from baseline</span>
        {workflows.map(({ arm, Icon }) => (
          <div key={arm}>
            <strong>
              <Icon size={16} />
              {formatArm(arm)}
            </strong>
            <span>
              {zones[arm].matchedSeries} matched · {zones[arm].pricedSeries}{" "}
              priced
            </span>
          </div>
        ))}
      </div>
      {rows.map(({ metric, cells }) => {
        const pass = metric === "pass";
        const limit = pass ? points : percent;
        return (
          <article className="matrix-row" key={metric}>
            <h3>
              {metrics[metric]}
              <span>
                ±{limit}
                {pass ? " pp" : "%"}
              </span>
            </h3>
            {cells.map(({ arm, delta, tone, text }) => (
              <div className="delta-row" key={arm}>
                <span className="matrix-workflow">
                  {formatArm(arm)}
                  <span className="sr-only">
                    , {zones[arm].matchedSeries} matched,{" "}
                    {zones[arm].pricedSeries} priced
                  </span>
                </span>
                {delta == null ? (
                  <span className="sr-only">Unavailable</span>
                ) : (
                  <span className={tone}>
                    <DeltaPlot delta={delta} limit={limit} />
                  </span>
                )}
                <strong className={tone}>{text}</strong>
              </div>
            ))}
          </article>
        );
      })}
      <p className="delta-note">
        The center line is the baseline. Pass rate changes are in percentage
        points (pp). Costs use priced pairs only. A dash means the comparison is
        unavailable.
      </p>
    </div>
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
        {value != null && (
          <span className="pair-track" aria-hidden="true">
            <span style={{ width: `${max > 0 ? (value / max) * 100 : 0}%` }} />
          </span>
        )}
        <span className="pair-value">{valueLabel(value, metric)}</span>
        {detail && (
          <span className="pair-count">
            {detail} <span className="sr-only">verified passes</span>
          </span>
        )}
      </dd>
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
  const [suite, setSuite] = useState<BenchmarkSuiteId>("all");
  const { hasSuiteSlices, suiteCounts } = useMemo(() => {
    const taskSets: Record<BenchmarkSuiteId, Set<string>> = {
      all: new Set<string>(),
      core_21: new Set<string>(),
      hard_multi: new Set<string>(),
      large_staged: new Set<string>(),
    };
    for (const run of runs || []) {
      if (run.source_kind === "imported" || Boolean(run.is_simulation))
        continue;
      if (!run.task_id) continue;
      for (const s of BENCHMARK_SUITES) {
        if (matchesBenchmarkSuite(run.task_id, s.id)) {
          taskSets[s.id].add(run.task_id);
        }
      }
    }
    const counts: Partial<Record<BenchmarkSuiteId, number>> = {
      all: taskSets.all.size,
      core_21: taskSets.core_21.size,
      hard_multi: taskSets.hard_multi.size,
      large_staged: taskSets.large_staged.size,
    };
    return {
      hasSuiteSlices:
        taskSets.core_21.size > 0 ||
        taskSets.hard_multi.size > 0 ||
        taskSets.large_staged.size > 0,
      suiteCounts: counts,
    };
  }, [runs]);
  const scopedRuns = useMemo(
    () => filterRunsBySuite(runs, suite),
    [runs, suite]
  );
  const zones = useMemo(
    () => computeIdealZoneMetrics(scopedRuns),
    [scopedRuns]
  );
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
      {hasSuiteSlices && (
        <SuiteToolbar
          value={suite}
          onChange={setSuite}
          ariaLabel="Filter workflow comparisons by benchmark suite"
          controlsId="ideal-zones-results"
          counts={suiteCounts}
        />
      )}
      <div
        id="ideal-zones-results"
        className="ideal-zones-grid"
        aria-live="polite"
        aria-atomic="true"
      >
        {showAll ? (
          <WorkflowCharts zones={zones} />
        ) : (
          <>
            <div className="pair-heading">
              <strong>{metrics[metric]}</strong>
              <span className="pair-key">Workflow</span>
              <span className="pair-key is-baseline">Baseline</span>
            </div>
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
                      <div className="zone-kpi">
                        <strong className={tone}>{text}</strong>
                        <span>
                          {delta == null
                            ? "Change unavailable"
                            : "vs. baseline"}
                        </span>
                      </div>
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
