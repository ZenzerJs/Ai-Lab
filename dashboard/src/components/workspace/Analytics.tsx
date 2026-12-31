import {
  summaryBenchmarkVersion,
  versionedSeriesKey,
} from "../../lib/benchmarkVersions";
import { BenchmarkVersionBadge } from "./BenchmarkVersionScope";
import { memo, useContext, useMemo, useRef, useState } from "react";
import { ArrowUpRight, FlaskConical, Search } from "lucide-react";
import { DashboardPayload, RunRecord, TaskSummaryItem } from "../../types";
import { armNames, experimentNames, finite } from "../../lib/workspace";
import {
  acuTelemetrySummary,
  applyFdrToRows,
  attachBootstrapCI,
  CostScope,
  isPricedRun,
  matchedArmComparison,
  MIN_PAIRS_FOR_EFFECT,
  modelFamilySummaries,
  pairedDiffStats,
  PairedStats,
  PairMatchResult,
  pricedShare,
  primaryEffectMetric,
  scopeRuns,
  suitePairsDetailed,
} from "../../lib/analytics";
import {
  formatArm,
  formatCurrency,
  formatSignedPercent,
  formatTokens,
} from "../../lib/formatters";
import { Distributions } from "./Distributions";
import { CampaignComparison } from "./CampaignComparison";
import { ProvisionalCampaignContext } from "./ProvisionalCampaignContext";
import { LabeledSummaryRegion } from "./LabeledSummaryRegion";

const totalTokensMetric = (r: RunRecord) =>
  finite(r.total_tokens) ? r.total_tokens : null;
const costMetric = (r: RunRecord) =>
  isPricedRun(r) ? (r.cost_usd as number) : null;

interface SuiteEffectRow {
  task: TaskSummaryItem;
  arm: string;
  metricLabel: "Cost" | "Tokens";
  stats: PairedStats;
  pairMatch: PairMatchResult;
  cardKey: string;
  rowModel: string;
}

function EffectPlot({ rows }: { rows: SuiteEffectRow[] }) {
  const [opened, setOpened] = useState<string | null>(null);
  const extent = Math.max(
    1,
    ...rows.flatMap(({ stats }) =>
      [stats.meanDeltaPct ?? 0, ...(stats.ci95 ?? [])].map(Math.abs)
    )
  );
  const unit = 10 ** Math.floor(Math.log10(extent));
  const limit = Math.ceil(extent / unit) * unit;
  const position = (v: number) => `${50 + (v * 48) / limit}%`;
  return (
    <div
      className="effects"
      role="group"
      aria-label="Mean change and exploratory 95% confidence intervals"
    >
      <div className="effect-row effect-scale" aria-hidden="true">
        <span>Task / harness</span>
        <div>
          <span>−{limit}%</span>
          <span>Baseline</span>
          <span>+{limit}%</span>
        </div>
        <span>Change · 95% CI</span>
        <span>Evidence</span>
      </div>
      {rows.map(({ task, arm, metricLabel, stats, cardKey, rowModel }) => {
        const delta = stats.meanDeltaPct;
        const ci = stats.ci95;
        const key = cardKey + "::" + arm;
        const fmt = metricLabel === "Tokens" ? formatTokens : formatCurrency;
        return (
          <div className="effect-row" key={cardKey + "::" + arm}>
            <div>
              <strong>
                {task.task_id} · {formatArm(arm)}{" "}
                <BenchmarkVersionBadge
                  version={summaryBenchmarkVersion(task)}
                />
              </strong>
              <small>
                {rowModel} · {metricLabel} · n={stats.n}
              </small>
            </div>
            <button
              type="button"
              className="interval-trigger"
              aria-expanded={opened === key}
              aria-label={`Inspect interval for ${task.task_id}, ${formatArm(arm)}, ${rowModel}`}
              onClick={() => setOpened(opened === key ? null : key)}
            >
              <svg
                className="effect-interval"
                height="36"
                width="100%"
                aria-hidden="true"
              >
                {[2, 26, 50, 74, 98].map((n) => (
                  <line
                    key={n}
                    x1={n + "%"}
                    x2={n + "%"}
                    y2="100%"
                    stroke={n === 50 ? "var(--muted)" : "var(--line)"}
                  />
                ))}
                {delta != null && (
                  <g
                    stroke={
                      delta < 0
                        ? "var(--sea)"
                        : delta > 0
                          ? "var(--rust)"
                          : "var(--muted)"
                    }
                    strokeWidth="2"
                  >
                    <line
                      x1="50%"
                      x2={position(delta)}
                      y1="18"
                      y2="18"
                      strokeWidth="9"
                      opacity=".14"
                    />
                    {ci && (
                      <>
                        <line
                          x1={position(ci[0])}
                          x2={position(ci[1])}
                          y1="18"
                          y2="18"
                        />
                        {ci.map((v, i) => (
                          <line
                            key={i}
                            x1={position(v)}
                            x2={position(v)}
                            y1="13"
                            y2="23"
                          />
                        ))}
                      </>
                    )}
                    <circle
                      cx={position(delta)}
                      cy="18"
                      r="4.5"
                      fill="var(--paper)"
                      strokeWidth="3"
                    />
                  </g>
                )}
              </svg>
            </button>
            <div className="effect-value">
              <strong>
                {delta == null ? "—" : formatSignedPercent(delta)}
              </strong>
              <small>
                {ci
                  ? formatSignedPercent(ci[0]) +
                    " to " +
                    formatSignedPercent(ci[1])
                  : "CI unavailable"}
              </small>
            </div>
            <EffectBadges stats={stats} />
            {opened === key && (
              <div className="interval-details">
                <strong>{metricLabel} per run</strong> · Baseline{" "}
                {fmt(stats.meanBaseline)} → {formatArm(arm)}{" "}
                {fmt(stats.meanGoverned)} · {stats.n} pairs.{" "}
                {ci
                  ? ci[0] <= 0 && ci[1] >= 0
                    ? "The exploratory interval includes zero."
                    : ci[1] < 0
                      ? "The exploratory interval lies below zero."
                      : "The exploratory interval lies above zero."
                  : "No confidence interval is available."}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

function EffectBadges({ stats }: { stats: PairedStats }) {
  const dz = stats.displayCohensDz;
  const fdrSig = stats.fdrSignificant;
  return (
    <span className="effect-badges">
      {stats.preliminary ? (
        <span className="badge badge-amber">preliminary (n={stats.n})</span>
      ) : stats.displayEffectSize ? (
        <span className="badge badge-blue">
          d<sub>z</sub> {dz != null ? Math.abs(dz).toFixed(2) : "—"} ·{" "}
          {stats.displayEffectSize} (n={stats.n})
        </span>
      ) : (
        <span className="badge badge-neutral">effect n/a (n={stats.n})</span>
      )}
      {fdrSig != null ? (
        <span className={`badge ${fdrSig ? "badge-green" : "badge-amber"}`}>
          {fdrSig ? "FDR significant" : "FDR not significant"}
          {stats.fdrAdjustedP != null
            ? ` (q=${stats.fdrAdjustedP.toFixed(3)})`
            : ""}
        </span>
      ) : stats.significant === null ? (
        <span className="badge badge-neutral">insufficient pairs</span>
      ) : stats.significant ? (
        <span className="badge badge-green">exploratory significant</span>
      ) : (
        <span className="badge badge-amber">not significant</span>
      )}
    </span>
  );
}

const Analytics = memo(function Analytics({
  data,
}: {
  data: DashboardPayload;
}) {
  const provisionalRuns = useContext(ProvisionalCampaignContext);
  const [scope, setScope] = useState<CostScope>("all");
  const [suiteQuery, setSuiteQuery] = useState("");
  const [page, setPage] = useState(0);
  const [table, setTable] = useState(false);
  const [onlySignificant, setOnlySignificant] = useState(false);
  const [order, setOrder] = useState("pairs");
  const runs = useMemo(() => data.runs || [], [data.runs]);
  const scoped = useMemo(() => scopeRuns(runs, scope), [runs, scope]);
  const campaignRuns = useMemo(
    () => (scope === "priced" ? scoped : [...scoped, ...provisionalRuns]),
    [scope, scoped, provisionalRuns]
  );
  const pricedCount = useMemo(() => runs.filter(isPricedRun).length, [runs]);
  const acuSummary = useMemo(() => acuTelemetrySummary(runs), [runs]);
  const share = useMemo(() => pricedShare(runs), [runs]);
  const primaryMetric =
    scope === "priced"
      ? "Cost"
      : scope === "unpriced"
        ? "Tokens"
        : primaryEffectMetric(share);
  const families = useMemo(
    () => modelFamilySummaries(runs, scope),
    [runs, scope]
  );
  const liteComparison = useMemo(
    () =>
      matchedArmComparison(data.tasks, "icm_lite", "baseline", scope, {
        includeCI: false,
      }),
    [data.tasks, scope]
  );
  const { effectRows, totalDroppedPairs, totalHashMismatched } = useMemo(() => {
    const rows: SuiteEffectRow[] = [];
    let dropped = 0;
    let hashMismatched = 0;
    for (const task of data.tasks || []) {
      const taskArms = armNames(task);
      const rowModel =
        task.model ||
        task.arms.baseline?.model ||
        taskArms.map((n) => task.arms[n]?.model).find(Boolean) ||
        "";
      for (const name of taskArms) {
        if (name === "baseline") continue;
        const cardKey = versionedSeriesKey(task, rowModel);
        let pairMatch: PairMatchResult;
        let label: "Cost" | "Tokens";
        if (scope === "priced") {
          pairMatch = suitePairsDetailed(task, name, costMetric, scope);
          label = "Cost";
        } else if (scope === "unpriced") {
          pairMatch = suitePairsDetailed(task, name, totalTokensMetric, scope);
          label = "Tokens";
        } else if (primaryMetric === "Tokens") {
          const tokenMatch = suitePairsDetailed(
            task,
            name,
            totalTokensMetric,
            scope
          );
          if (tokenMatch.pairs.length > 0) {
            pairMatch = tokenMatch;
            label = "Tokens";
          } else {
            const costMatch = suitePairsDetailed(task, name, costMetric, scope);
            if (costMatch.pairs.length > 0) {
              pairMatch = costMatch;
              label = "Cost";
            } else {
              pairMatch = tokenMatch;
              label = "Tokens";
            }
          }
        } else {
          const costMatch = suitePairsDetailed(task, name, costMetric, scope);
          if (costMatch.pairs.length > 0) {
            pairMatch = costMatch;
            label = "Cost";
          } else {
            const tokenMatch = suitePairsDetailed(
              task,
              name,
              totalTokensMetric,
              scope
            );
            if (tokenMatch.pairs.length > 0) {
              pairMatch = tokenMatch;
              label = "Tokens";
            } else {
              pairMatch = costMatch;
              label = "Cost";
            }
          }
        }
        dropped += pairMatch.droppedCount;
        hashMismatched += pairMatch.hashMismatchedCount;
        const stats = pairedDiffStats(pairMatch.pairs, { includeCI: false });
        if (stats) {
          rows.push({
            task,
            arm: name,
            metricLabel: label,
            stats,
            pairMatch,
            cardKey,
            rowModel,
          });
        }
      }
    }
    const sorted = rows.sort((a, b) => {
      const d = (b.stats.meanDeltaPct ?? 0) - (a.stats.meanDeltaPct ?? 0);
      return d || a.task.task_id.localeCompare(b.task.task_id);
    });
    return {
      effectRows: applyFdrToRows(sorted),
      totalDroppedPairs: dropped,
      totalHashMismatched: hashMismatched,
    };
  }, [data.tasks, scope, primaryMetric]);
  const significantCount = useMemo(
    () => effectRows.filter((r) => r.stats.fdrSignificant === true).length,
    [effectRows]
  );
  const filteredEffects = useMemo(() => {
    const q = suiteQuery.trim().toLowerCase();
    const matches = effectRows.filter(
      ({ task, arm, rowModel, stats }) =>
        (!onlySignificant || stats.fdrSignificant === true) &&
        (!q ||
          `${task.task_id} ${experimentNames[task.task_id] || ""} ${arm} ${formatArm(arm)} ${rowModel}`
            .toLowerCase()
            .includes(q))
    );
    if (order === "pairs") return matches.sort((a, b) => b.stats.n - a.stats.n);
    if (order === "lowest") return matches.reverse();
    return matches;
  }, [effectRows, suiteQuery, order, onlySignificant]);
  const resultStart = useRef<HTMLDivElement>(null);
  function changePage(next: number) {
    setPage(next);
    resultStart.current?.focus({ preventScroll: true });
    resultStart.current?.scrollIntoView({ block: "start" });
  }
  const size = 10;
  const start =
    Math.min(page, Math.max(0, Math.ceil(filteredEffects.length / size) - 1)) *
    size;
  const visibleEffects = useMemo(() => {
    const slice = filteredEffects.slice(start, start + size);
    return slice.map((row) => ({
      ...row,
      stats: attachBootstrapCI(row.stats, row.pairMatch.pairs),
    }));
  }, [filteredEffects, start]);

  return (
    <>
      <div className="page-heading">
        <div>
          <div className="eyebrow">MATCHED RUNS</div>
          <h1>Deep analytics</h1>
          <p>Compare cost and token use across harnesses on the same tasks.</p>
        </div>
      </div>
      <section className="panel scope-panel" aria-label="Cost coverage summary">
        <div className="scope-meter">
          <svg viewBox="0 0 80 80" aria-hidden="true">
            <circle cx="40" cy="40" r="33" stroke="var(--line)" />
            {share != null && (
              <circle
                cx="40"
                cy="40"
                r="33"
                stroke="var(--iris)"
                transform="rotate(-90 40 40)"
                pathLength="100"
                strokeDasharray={`${share} 100`}
              />
            )}
          </svg>
          <strong>{share != null ? `${share.toFixed(1)}%` : "—"}</strong>
        </div>
        <div>
          <strong>Priced share of snapshot</strong>
          <span>
            {pricedCount.toLocaleString("en-US")} priced ·{" "}
            {runs.length - pricedCount} unpriced
          </span>
        </div>
        <div className="scope-count">
          <strong>{effectRows.length} comparisons</strong>
          <span>{significantCount} FDR significant</span>
        </div>
        <label className="select-field">
          Cost coverage
          <select
            value={scope}
            onChange={(e) => {
              setScope(e.target.value as CostScope);
              setPage(0);
            }}
          >
            <option value="all">All runs</option>
            <option value="priced">Priced only</option>
            <option value="unpriced">Unpriced only</option>
          </select>
        </label>
        <span className="result-count" role="status">
          {scoped.length} {scoped.length === 1 ? "run" : "runs"} in scope
        </span>
      </section>
      <details className="metrics-help">
        <summary>How to read the metrics</summary>
        <div className="guide-glossary">
          <div>
            <strong>Priced vs. Unpriced</strong>
            <p>
              Priced runs have real provider token counts mapped to an audited
              USD rate card. Unpriced cohorts (Devin, SWE-2) track pass rate,
              tool calls, or tokens separately so estimates never mix.
            </p>
          </div>
          <div>
            <strong>
              Paired Effect Size (d<sub>z</sub>)
            </strong>
            <p>
              Shows the average difference in units of the standard deviation of
              paired differences. Suites with fewer than {MIN_PAIRS_FOR_EFFECT}{" "}
              pairs are marked preliminary.
            </p>
          </div>
          <div>
            <strong>Benjamini-Hochberg FDR (q-value)</strong>
            <p>
              Adjusts p-values when testing dozens of tasks at once, reducing
              the chance that random noise looks statistically significant.
            </p>
          </div>
          <div>
            <strong>ACU telemetry (metadata)</strong>
            <p>
              {acuSummary.runsWithAcus > 0
                ? `${acuSummary.totalAcus.toFixed(2)} ACU across ${acuSummary.runsWithAcus} runs.`
                : "No runs report ACUs."}{" "}
              Devin tracks usage in Agent Compute Units. These are excluded from
              USD totals.
            </p>
          </div>
        </div>
      </details>
      <CampaignComparison runs={campaignRuns} />
      <section
        className="panel operational-panel comparison-panel"
        aria-labelledby="suite-effects-title"
      >
        <div className="panel-heading">
          <div>
            <span className="eyebrow">PAIRED EFFECT SIZE</span>
            <h2 id="suite-effects-title">Per-suite deltas vs baseline</h2>
            <p>
              {!table &&
                "Select a dot to inspect its mean change and exploratory 95% interval. "}
              Primary metric <strong>{primaryMetric}</strong>.
            </p>
          </div>
          <div
            className="segmented-control"
            role="group"
            aria-label="Comparison view"
          >
            <button
              type="button"
              aria-pressed={!table}
              className={!table ? "is-active" : ""}
              onClick={() => setTable(false)}
            >
              Chart
            </button>
            <button
              type="button"
              aria-pressed={table}
              className={table ? "is-active" : ""}
              onClick={() => setTable(true)}
            >
              Table
            </button>
          </div>
        </div>
        <div
          ref={resultStart}
          tabIndex={-1}
          className="analytics-table-controls"
        >
          <label className="search-field">
            <Search size={16} />
            <span className="sr-only">Filter suites</span>
            <input
              value={suiteQuery}
              onChange={(event) => {
                setPage(0);
                setSuiteQuery(event.target.value);
              }}
              placeholder="Filter by task, model, or arm…"
            />
          </label>
          <label className="select-field">
            <span className="sr-only">Sort comparisons</span>
            <select
              value={order}
              onChange={(e) => {
                setOrder(e.target.value);
                setPage(0);
              }}
            >
              <option value="pairs">Most pairs</option>
              <option value="lowest">Lowest change</option>
              <option value="highest">Highest change</option>
            </select>
          </label>
          <label className="fdr-control">
            <input
              type="checkbox"
              checked={onlySignificant}
              onChange={(e) => {
                setOnlySignificant(e.target.checked);
                setPage(0);
              }}
            />
            FDR significant ({significantCount})
          </label>
        </div>
        {!table && !!visibleEffects.length && (
          <EffectPlot rows={visibleEffects} />
        )}
        <div
          hidden={!table}
          className="table-scroll"
          role="region"
          aria-label="Per-suite paired effect sizes"
          tabIndex={0}
        >
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Suite · arm</th>
                <th scope="col">Metric</th>
                <th scope="col">Pairs (dropped)</th>
                <th scope="col">Baseline → governed</th>
                <th scope="col">Mean Δ</th>
                <th scope="col">95% CI Δ (exploratory)</th>
                <th scope="col">Effect · BH FDR significance</th>
              </tr>
            </thead>
            <tbody>
              {visibleEffects.map(
                ({
                  task,
                  arm,
                  metricLabel: label,
                  stats,
                  pairMatch,
                  cardKey,
                  rowModel,
                }) => (
                  <tr key={`${cardKey}::${arm}`}>
                    <th scope="row">
                      {task.task_id}{" "}
                      <BenchmarkVersionBadge
                        version={summaryBenchmarkVersion(task)}
                      />
                      <span className="cell-subtitle">
                        {experimentNames[task.task_id] || "Experiment"} ·{" "}
                        {formatArm(arm)}
                        {rowModel ? ` · ${rowModel}` : ""}
                      </span>
                    </th>
                    <td>{label}</td>
                    <td>
                      n={stats.n}
                      {pairMatch.droppedCount > 0 && (
                        <span className="cell-subtitle">
                          {pairMatch.droppedCount} dropped
                          {pairMatch.hashMismatchedCount > 0
                            ? ` (${pairMatch.hashMismatchedCount} hash mismatch)`
                            : ""}
                        </span>
                      )}
                    </td>
                    <td>
                      {label === "Cost"
                        ? `${formatCurrency(stats.meanBaseline)} → ${formatCurrency(stats.meanGoverned)}`
                        : `${formatTokens(stats.meanBaseline)} → ${formatTokens(stats.meanGoverned)}`}
                    </td>
                    <td
                      className={
                        stats.meanDeltaPct != null && stats.meanDeltaPct <= 0
                          ? "text-sea"
                          : "text-rust"
                      }
                    >
                      {stats.meanDeltaPct != null
                        ? formatSignedPercent(stats.meanDeltaPct)
                        : "—"}
                    </td>
                    <td>
                      {stats.ci95
                        ? `${formatSignedPercent(stats.ci95[0])} to ${formatSignedPercent(stats.ci95[1])}`
                        : "—"}
                    </td>
                    <td>
                      <EffectBadges stats={stats} />
                    </td>
                  </tr>
                )
              )}
            </tbody>
          </table>
        </div>
        {!filteredEffects.length ? (
          <div className="empty-inline">
            {effectRows.length ? (
              <>
                <p>No comparisons match these filters.</p>
                <button
                  type="button"
                  className="button button-outline"
                  onClick={() => {
                    setOnlySignificant(false);
                    setSuiteQuery("");
                    setPage(0);
                  }}
                >
                  Clear filters
                </button>
              </>
            ) : (
              "No paired runs in this scope."
            )}
          </div>
        ) : (
          <div className="effect-pager">
            <span role="status">
              {start + 1}–{start + visibleEffects.length} of{" "}
              {filteredEffects.length} comparisons
            </span>
            {filteredEffects.length > size && (
              <>
                <button
                  type="button"
                  className="button button-outline"
                  disabled={!start}
                  onClick={() => changePage(start / size - 1)}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="button button-outline"
                  disabled={start + size >= filteredEffects.length}
                  onClick={() => changePage(start / size + 1)}
                >
                  Next
                </button>
              </>
            )}
          </div>
        )}
        <p className="panel-note">
          Matched on task, model, run index and evaluator_hash.{" "}
          {totalDroppedPairs} dropped pairs ({totalHashMismatched} hash
          mismatch). Cohen&apos;s d<sub>z</sub> requires n ≥{" "}
          {MIN_PAIRS_FOR_EFFECT} matched pairs. Suites below{" "}
          {MIN_PAIRS_FOR_EFFECT} pairs are marked preliminary. Significance uses
          Benjamini-Hochberg FDR across suites. Bootstrap 95% CIs are unadjusted
          and exploratory.
        </p>
      </section>
      <Distributions runs={scoped} />
      {liteComparison.sharedTaskIds.length > 0 && (
        <section
          className="panel operational-panel"
          aria-labelledby="icm-lite-matched-title"
        >
          <div className="panel-heading">
            <div>
              <span className="eyebrow">MATCHED ARM COMPARISON</span>
              <h2 id="icm-lite-matched-title">
                ICM-Lite vs Baseline (matched shared tasks only)
              </h2>
              <details className="shared-tasks">
                <summary>
                  {liteComparison.sharedTaskIds.length} shared tasks ·{" "}
                  {liteComparison.excludedUnsharedTaskCount} unshared baseline
                  tasks excluded
                </summary>
                <p>{liteComparison.sharedTaskIds.join(", ")}</p>
              </details>
            </div>
            <span className="badge badge-purple">
              {liteComparison.sharedSeriesCount} shared series ·{" "}
              {liteComparison.tokenPairs.pairs.length} token pairs
              {liteComparison.tokenPairs.droppedCount > 0
                ? ` · ${liteComparison.tokenPairs.droppedCount} dropped`
                : ""}
            </span>
          </div>
          <LabeledSummaryRegion
            className="ledger-summary"
            role="group"
            ariaLabel="Matched ICM-Lite summary"
          >
            <div>
              <span>Matched token delta</span>
              <strong>
                {liteComparison.tokenStats?.meanDeltaPct != null
                  ? formatSignedPercent(liteComparison.tokenStats.meanDeltaPct)
                  : "—"}
              </strong>
              <span>n={liteComparison.tokenStats?.n ?? 0}</span>
            </div>
            <div>
              <span>Matched cost delta</span>
              <strong>
                {liteComparison.costStats?.meanDeltaPct != null
                  ? formatSignedPercent(liteComparison.costStats.meanDeltaPct)
                  : "Unpriced"}
              </strong>
              <span>n={liteComparison.costStats?.n ?? 0}</span>
            </div>
            <div>
              <span>Token effect</span>
              <strong>
                {liteComparison.tokenStats
                  ? liteComparison.tokenStats.preliminary
                    ? `preliminary (n=${liteComparison.tokenStats.n})`
                    : liteComparison.tokenStats.displayEffectSize
                      ? `dz ${Math.abs(liteComparison.tokenStats.displayCohensDz!).toFixed(2)} · ${liteComparison.tokenStats.displayEffectSize} (n=${liteComparison.tokenStats.n})`
                      : `n/a (n=${liteComparison.tokenStats.n})`
                  : "—"}
              </strong>
            </div>
          </LabeledSummaryRegion>
        </section>
      )}
      <section
        className="panel operational-panel"
        aria-labelledby="model-family-title"
      >
        <div className="panel-heading">
          <div>
            <span className="eyebrow">MODEL FAMILIES</span>
            <h2 id="model-family-title">Breakdown by model family</h2>
            <p>
              Live non-imported runs grouped by vendor prefix; priced totals
              only count cost-complete runs in scope.
            </p>
          </div>
          <span className="badge badge-purple">{families.length} families</span>
        </div>
        <div
          className="table-scroll"
          role="region"
          aria-label="Model family breakdown"
          tabIndex={0}
        >
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Family</th>
                <th scope="col">Models</th>
                <th scope="col">Runs (priced)</th>
                <th scope="col">Pass (Base / Gov)</th>
                <th scope="col">Mean tokens (Base → Gov)</th>
                <th scope="col">Δ tokens</th>
                <th scope="col">ACU (metadata)</th>
                <th scope="col">Priced USD (Base → Gov)</th>
                <th scope="col">Savings</th>
              </tr>
            </thead>
            <tbody>
              {families.map((f) => (
                <tr key={f.family}>
                  <th scope="row">{f.family}</th>
                  <td>
                    <span className="cell-subtitle">{f.models.join(", ")}</span>
                  </td>
                  <td>
                    {f.runs}
                    <span className="cell-subtitle">{f.pricedRuns} priced</span>
                  </td>
                  <td>
                    {f.baselinePassed}/{f.baselineRuns} / {f.governedPassed}/
                    {f.governedRuns}
                  </td>
                  <td>
                    {formatTokens(f.meanBaselineTokens)} →{" "}
                    {formatTokens(f.meanGovernedTokens)}
                  </td>
                  <td>
                    {f.tokenDeltaPct != null ? (
                      <span
                        className={
                          f.tokenDeltaPct >= 0 ? "text-sea" : "text-rust"
                        }
                      >
                        {formatSignedPercent(-f.tokenDeltaPct)}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>
                    {f.acuRuns > 0 ? `${f.totalAcus.toFixed(2)} ACU` : "—"}
                  </td>
                  <td>
                    {f.baselineCostUsd != null && f.governedCostUsd != null
                      ? `${formatCurrency(f.baselineCostUsd)} → ${formatCurrency(f.governedCostUsd)}`
                      : "Unpriced"}
                  </td>
                  <td>
                    {f.savingsPct != null ? (
                      <span
                        className={f.savingsPct >= 0 ? "text-sea" : "text-rust"}
                      >
                        {formatSignedPercent(f.savingsPct)}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {!families.length && (
          <p className="empty-inline">No live runs in this cost scope.</p>
        )}
      </section>
      <p className="panel-note">
        <FlaskConical size={13} /> Pairing requires matching (task_id, model,
        run_index, evaluator_hash) within each suite and arm; imported records
        are excluded from family totals. Inspect per-run provenance in the{" "}
        <a className="text-link" href="#audit">
          evidence ledger <ArrowUpRight size={13} />
        </a>
        .
      </p>
    </>
  );
});

export default Analytics;
