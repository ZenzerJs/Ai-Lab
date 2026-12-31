import { memo, useMemo } from "react";
import { ArrowRight, Layers3 } from "lucide-react";
import {
  formatArm,
  formatCurrency,
  formatPercent,
  formatSignedPercent,
} from "../../lib/formatters";
import {
  computeIdealZoneMetrics,
  type IdealZoneSummary,
  matchedArmComparison,
} from "../../lib/analytics";
import { evaluateAutoV3Router } from "../../lib/suites";
import { armNames, finite } from "../../lib/workspace";
import { DashboardPayload } from "../../types";
import { LabeledSummaryRegion } from "./LabeledSummaryRegion";

function TierEmpiricalStrip({ zone }: { zone?: IdealZoneSummary }) {
  if (!zone || zone.matchedSeries <= 0) return null;
  const passDelta = zone.passDeltaPp;
  const cppSavings = zone.costPerPassSavingsPct;
  const passLabel =
    passDelta == null
      ? "—"
      : `${passDelta > 0 ? "+" : passDelta < 0 ? "−" : ""}${Math.abs(passDelta).toFixed(1)} pp`;
  const cppLabel =
    cppSavings == null
      ? "—"
      : `${cppSavings > 0 ? "−" : cppSavings < 0 ? "+" : ""}${Math.abs(cppSavings).toFixed(1)}% $/pass`;
  return (
    <div className="adaptive-tier-metrics">
      <span
        className={
          passDelta != null && passDelta !== 0
            ? passDelta > 0
              ? "text-sea"
              : "text-rust"
            : undefined
        }
      >
        {passLabel}
      </span>
      <span
        className={
          cppSavings != null && cppSavings !== 0
            ? cppSavings > 0
              ? "text-sea"
              : "text-rust"
            : undefined
        }
      >
        {cppLabel}
      </span>
      <span className="adaptive-tier-count">{zone.matchedSeries} matched</span>
    </div>
  );
}

/** Routing guidance, deliberately separate from the recorded benchmark results. */
const AdaptiveICM = memo(function AdaptiveICM({
  data,
}: {
  data?: DashboardPayload;
}) {
  const liteMatched = useMemo(
    () =>
      data?.tasks
        ? matchedArmComparison(data.tasks, "icm_lite", "baseline", "all", {
            includeCI: false,
          })
        : null,
    [data?.tasks]
  );
  const { armTotals, names } = useMemo(() => {
    const totals = new Map<string, { runs: number; cost: number; n: number }>();
    for (const task of data?.tasks || []) {
      for (const name of armNames(task)) {
        const arm = task.arms[name];
        const cur = totals.get(name) || { runs: 0, cost: 0, n: 0 };
        cur.runs +=
          arm?.scheduled_count ??
          arm?.evaluated_count ??
          arm?.n ??
          arm?.runs?.length ??
          0;
        if (finite(arm?.mean_cost_usd) && finite(arm?.cost_complete_n)) {
          cur.cost += arm.mean_cost_usd * arm.cost_complete_n;
          cur.n += arm.cost_complete_n;
        } else if (finite(arm?.mean_cost_usd)) {
          cur.cost += arm.mean_cost_usd * (arm?.n ?? 0);
          cur.n += arm?.n ?? 0;
        }
        totals.set(name, cur);
      }
    }
    const order = [
      "baseline",
      "icm",
      "icm_v2",
      "icm_v3",
      "icm_staged",
      "icm_lite",
    ];
    const sortedNames = Array.from(totals.keys()).sort(
      (a, b) =>
        (order.indexOf(a) === -1 ? 9 : order.indexOf(a)) -
          (order.indexOf(b) === -1 ? 9 : order.indexOf(b)) || a.localeCompare(b)
    );
    return { armTotals: totals, names: sortedNames };
  }, [data?.tasks]);
  const zones = useMemo(
    () => (data?.runs?.length ? computeIdealZoneMetrics(data.runs) : null),
    [data?.runs]
  );
  const routerEval = useMemo(
    () => (data?.runs?.length ? evaluateAutoV3Router(data.runs) : null),
    [data?.runs]
  );
  return (
    <section
      className="adaptive-icm panel"
      aria-label="Adaptive ICM routing guidance"
    >
      <div className="adaptive-heading">
        <div>
          <span className="eyebrow">
            <Layers3 size={14} /> ADAPTIVE ICM
          </span>
          <h2>The right amount of structure.</h2>
        </div>
        <span className="badge badge-purple">3-tier search-space policy</span>
      </div>
      <div className="adaptive-regimes adaptive-regimes-3">
        <div>
          <span className="badge badge-purple">{formatArm("icm_lite")}</span>
          <h3>Micro-tasks</h3>
          <p>
            &lt;150 LOC <strong>and</strong> exactly 1 target file (≤12 files /
            ≤1,500 LOC search space).
          </p>
          <span className="adaptive-detail">
            One compact contract. Less fixed governance overhead.
          </span>
          <TierEmpiricalStrip zone={zones?.icm_lite} />
        </div>
        <ArrowRight className="adaptive-arrow" size={22} aria-hidden="true" />
        <div>
          <span className="badge badge-purple">{formatArm("icm_v3")}</span>
          <h3>Batch-first governance</h3>
          <p>
            ≥150 LOC <strong>or</strong> 2+ target files (13–50 files in search
            space).
          </p>
          <span className="adaptive-detail">
            3-turn batch-first cadence + static AST map. Unknown scope defaults
            here, too.
          </span>
          <TierEmpiricalStrip zone={zones?.icm_v3} />
        </div>
        <ArrowRight className="adaptive-arrow" size={22} aria-hidden="true" />
        <div>
          <span className="badge badge-purple">{formatArm("icm_staged")}</span>
          <h3>Two-session staged</h3>
          <p>
            &gt;50 files in search space <strong>or</strong> multi-stage
            refactor.
          </p>
          <span className="adaptive-detail">
            Phase 1 read-only Plan → Phase 2 fresh-context Exec sheds
            exploration bloat.
          </span>
          <TierEmpiricalStrip zone={zones?.icm_staged} />
        </div>
      </div>
      {routerEval && routerEval.matchedSeries > 0 && (
        <LabeledSummaryRegion
          className="router-proof-strip"
          role="group"
          ariaLabel="Empirical auto-v3 router comparison"
        >
          <div className="router-proof-head">
            <strong>Deterministic auto-v3 router proof</strong>
            <span>
              {routerEval.matchedSeries} live series ({routerEval.pricedSeries}{" "}
              priced) · {routerEval.tierSeriesCounts.icm_lite} Lite ·{" "}
              {routerEval.tierSeriesCounts.icm_v3} v3 ·{" "}
              {routerEval.tierSeriesCounts.icm_staged} Staged
            </span>
          </div>
          <div className="router-proof-grid">
            {(["baseline", "auto_v3", "always_v3"] as const).map((key) => {
              const s = routerEval.strategies[key];
              const delta =
                key === "auto_v3"
                  ? routerEval.autoCostPerPassDeltaPct
                  : key === "always_v3"
                    ? routerEval.v3CostPerPassDeltaPct
                    : null;
              return (
                <div
                  key={key}
                  className={`router-proof-card ${key === "auto_v3" ? "is-router" : ""}`}
                >
                  <span className="router-proof-label">{s.label}</span>
                  <strong>
                    {s.costPerPass != null
                      ? `${formatCurrency(s.costPerPass)} / pass`
                      : "—"}
                  </strong>
                  <span className="router-proof-meta">
                    {formatPercent(s.passRate)} ({s.passed}/{s.runs})
                    {s.meanDuration != null
                      ? ` · ${s.meanDuration.toFixed(1)}s`
                      : ""}
                  </span>
                  {delta != null && (
                    <span
                      className={`router-proof-delta ${delta <= 0 ? "text-sea" : "text-rust"}`}
                    >
                      {delta > 0 ? "+" : delta < 0 ? "−" : ""}
                      {Math.abs(delta).toFixed(1)}% vs baseline
                    </span>
                  )}
                </div>
              );
            })}
          </div>
        </LabeledSummaryRegion>
      )}
      <p className="adaptive-note">
        <span className="badge badge-neutral">{formatArm("baseline")}</span>
        Unconstrained comparison arm. These are deterministic auto-routing rules
        informed by the empirical break-even range, not a guarantee of savings.
      </p>
      {names.length > 0 && (
        <LabeledSummaryRegion
          className="adaptive-measured"
          role="group"
          ariaLabel="Measured arm totals"
        >
          {names.map((name) => {
            const t = armTotals.get(name)!;
            return (
              <span key={name} className="adaptive-arm-chip">
                <span
                  className={`badge ${name === "baseline" ? "badge-neutral" : "badge-purple"}`}
                >
                  {formatArm(name)}
                </span>{" "}
                {t.runs} runs · {t.n ? formatCurrency(t.cost / t.n) : "—"} / run
              </span>
            );
          })}
          {liteMatched && liteMatched.sharedTaskIds.length > 0 && (
            <span className="adaptive-arm-chip">
              <span className="badge badge-blue">
                Matched {formatArm("icm_lite")} vs {formatArm("baseline")}
              </span>{" "}
              {liteMatched.sharedTaskIds.length} shared tasks
              {liteMatched.tokenStats?.meanDeltaPct != null
                ? ` · ${formatSignedPercent(liteMatched.tokenStats.meanDeltaPct)} tokens (n=${liteMatched.tokenStats.n})`
                : ""}
            </span>
          )}
        </LabeledSummaryRegion>
      )}
    </section>
  );
});

export default AdaptiveICM;
