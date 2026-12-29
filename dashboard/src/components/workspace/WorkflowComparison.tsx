import { memo, useMemo, useState } from "react";
import { Layers, Sparkles, Zap } from "lucide-react";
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
  const zones = useMemo(() => computeIdealZoneMetrics(runs), [runs]);
  const pairs = [
    { zone: zones.icm_lite, Icon: Zap },
    { zone: zones.icm_v3, Icon: Sparkles },
    { zone: zones.icm_staged, Icon: Layers },
  ].map(({ zone, Icon }) => ({ zone, Icon, ...comparison(zone, metric) }));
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
            {pass
              ? "Changes are in percentage points."
              : priced
                ? "Both sides must have pricing."
                : "Changes are relative to the baseline."}
          </p>
        </div>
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
      </div>
      <div className="ideal-zones-grid" aria-live="polite" aria-atomic="true">
        <span className="sr-only">{metrics[metric]}</span>
        {pairs.map(({ zone, Icon, workflow, baseline, change }) => {
          const name = formatArm(zone.arm);
          const count = priced ? zone.pricedSeries : zone.matchedSeries;
          const delta = change == null ? null : Number(change.toFixed(1));
          const favorable = delta != null && (pass ? delta > 0 : delta < 0);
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
                    <strong
                      className={
                        delta
                          ? favorable
                            ? "text-sea"
                            : "text-rust"
                          : undefined
                      }
                    >
                      {delta == null
                        ? "—"
                        : `${delta > 0 ? "+" : delta < 0 ? "−" : ""}${Math.abs(delta).toFixed(1)}${pass ? " pp" : "%"}`}
                    </strong>
                    <span>
                      {delta == null ? "Change unavailable" : "vs. baseline"}
                    </span>
                  </div>
                  <dl>
                    <PairRow
                      label={name}
                      value={workflow}
                      metric={metric}
                      max={max}
                      detail={
                        pass ? `${zone.govPassed}/${zone.govRuns}` : undefined
                      }
                    />
                    <PairRow
                      label="Baseline"
                      value={baseline}
                      metric={metric}
                      max={max}
                      detail={
                        pass ? `${zone.basePassed}/${zone.baseRuns}` : undefined
                      }
                    />
                  </dl>
                </>
              )}
            </article>
          );
        })}
      </div>
    </>
  );
});
