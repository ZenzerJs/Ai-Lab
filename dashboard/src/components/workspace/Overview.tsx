import { type CSSProperties, memo, useEffect, useMemo, useState } from "react";
import {
  ArrowRight,
  ArrowUpRight,
  ChevronDown,
  CircleHelp,
  Cpu,
  FlaskConical,
  Pause,
  ShieldCheck,
  TrendingDown,
} from "lucide-react";
import {
  DashboardPayload,
  HeadlineStat,
  RunRecord,
  TaskSummaryItem,
} from "../../types";
import { formatArm, formatCurrency, formatTokens } from "../../lib/formatters";
import {
  acuTelemetrySummary,
  formatSignedCostChange,
  isPricedRun,
} from "../../lib/analytics";
import {
  armNames,
  experimentNames,
  finite,
  governedArm,
  governedArmName,
} from "../../lib/workspace";
import { WorkflowComparison } from "./WorkflowComparison";
import AdaptiveICM from "./AdaptiveICM";
import IterationLineage from "./IterationLineage";
import { SegmentedTabPanel, SegmentedTabs } from "./SegmentedTabs";

type OverviewTab = "cost" | "models";

const METRIC_HELPERS: Record<string, string> = {
  cost_reduction: "Priced API spend vs. plain baseline",
  tokens_per_pass: "Tokens used per solved task (includes failed retries)",
  defect_rate: "Defect rate observed in operational trials",
  cache_hit_rate: "Prompt cache reuse across governed calls",
};

const ORBIT_STAGES = [
  { x: 116, y: 61, t: "Intake" },
  { x: 286, y: 50, t: "Plan" },
  { x: 342, y: 149, t: "Execute" },
  { x: 233, y: 222, t: "Verify" },
  { x: 77, y: 172, t: "Reflect" },
];

const ORBIT_MOTION_STORAGE_KEY = "ai-lab.orbit-motion.v1";

function readReducedMotionPreference(): boolean {
  if (
    typeof window === "undefined" ||
    typeof window.matchMedia !== "function"
  ) {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function readInitialOrbitPaused(): boolean {
  if (typeof window === "undefined") {
    return false;
  }
  try {
    const saved = window.localStorage.getItem(ORBIT_MOTION_STORAGE_KEY);
    if (saved === "paused") return true;
    if (saved === "running") return false;
  } catch {
    /* Fall back to reduced-motion / in-memory state when storage is unavailable. */
  }
  return false;
}

function OrbitPanel() {
  const [expanded, setExpanded] = useState(false);
  return (
    <div className="hero-orbit-stage">
      <button
        className="orbit-disclosure"
        type="button"
        aria-expanded={expanded}
        aria-controls="workflow-orbit"
        onClick={() => setExpanded(!expanded)}
      >
        Five stages of ICM <ChevronDown size={16} aria-hidden="true" />
      </button>
      <div id="workflow-orbit">
        <ContextOrbit />
      </div>
    </div>
  );
}

function ContextOrbit() {
  const [prefersReducedMotion, setPrefersReducedMotion] = useState<boolean>(
    readReducedMotionPreference
  );
  const [isPaused, setIsPaused] = useState<boolean>(readInitialOrbitPaused);

  useEffect(() => {
    if (
      typeof window === "undefined" ||
      typeof window.matchMedia !== "function"
    ) {
      return;
    }
    const mediaQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (event: MediaQueryListEvent) => {
      setPrefersReducedMotion(event.matches);
    };
    setPrefersReducedMotion(mediaQuery.matches);
    mediaQuery.addEventListener("change", onChange);
    return () => mediaQuery.removeEventListener("change", onChange);
  }, []);

  const effectivePaused = prefersReducedMotion || isPaused;

  const toggleMotion = () => {
    if (prefersReducedMotion) return;
    const next = !isPaused;
    setIsPaused(next);
    try {
      window.localStorage.setItem(
        ORBIT_MOTION_STORAGE_KEY,
        next ? "paused" : "running"
      );
    } catch {
      /* In-memory pause state remains usable when storage is blocked. */
    }
  };

  return (
    <div
      className="context-orbit"
      data-motion-paused={effectivePaused ? "true" : undefined}
    >
      <svg viewBox="0 0 410 260" role="img" aria-labelledby="orbit-title">
        <title id="orbit-title">
          Context organized through five ICM stages: Intake, Plan, Execute,
          Verify, Reflect
        </title>
        <defs>
          <linearGradient id="orbit-line">
            <stop stopColor="#B9ACEF" />
            <stop offset="1" stopColor="#8E7BD8" />
          </linearGradient>
        </defs>
        <g className="orbit-ring-outer">
          <ellipse
            cx="205"
            cy="130"
            rx="132"
            ry="83"
            fill="none"
            stroke="url(#orbit-line)"
            strokeWidth="1.15"
            transform="rotate(-18 205 130)"
          />
        </g>
        <g className="orbit-ring-inner">
          <ellipse
            cx="205"
            cy="130"
            rx="100"
            ry="106"
            fill="none"
            stroke="#CDC3EE"
            strokeWidth="1"
            strokeDasharray="4 6"
            transform="rotate(44 205 130)"
          />
        </g>
        <circle
          className="orbit-core-halo"
          cx="205"
          cy="130"
          r="57"
          fill="#E2DAF8"
        />
        <g className="orbit-core-emblem">
          <circle cx="205" cy="130" r="42" fill="#6955D8" />
          <g fill="none" stroke="#FFF" strokeWidth="1.7">
            <ellipse
              cx="205"
              cy="130"
              rx="22"
              ry="9"
              transform="rotate(-35 205 130)"
            />
            <ellipse
              cx="205"
              cy="130"
              rx="22"
              ry="9"
              transform="rotate(55 205 130)"
            />
          </g>
          <circle cx="205" cy="130" r="3" fill="white" />
        </g>
        <g className="orbit-satellites">
          <circle cx="185" cy="30" r="4" fill="#A495D5" />
          <circle cx="308" cy="202" r="3" fill="#A495D5" />
          <circle cx="67" cy="108" r="3" fill="#A495D5" />
        </g>
        {ORBIT_STAGES.map(({ x, y, t }, idx) => (
          <g
            key={t}
            className="orbit-pill"
            style={{ "--pill-i": idx } as CSSProperties}
          >
            <rect
              x={x - 34}
              y={y - 14}
              width="68"
              height="28"
              rx="14"
              fill="#FBFAFF"
              stroke="#D9D0EF"
            />
            <text
              x={x}
              y={y + 4}
              textAnchor="middle"
              fill="#655680"
              fontSize="14"
              fontFamily="Manrope, sans-serif"
            >
              {t}
            </text>
          </g>
        ))}
      </svg>
      <button
        type="button"
        className="orbit-motion-toggle"
        aria-pressed={effectivePaused}
        disabled={prefersReducedMotion}
        title={
          prefersReducedMotion
            ? "Paused by system reduced-motion setting"
            : undefined
        }
        onClick={toggleMotion}
      >
        <Pause size={13} aria-hidden="true" />
        Pause orbit motion
      </button>
    </div>
  );
}

function Metric({ stat }: { stat: HeadlineStat }) {
  const isCost = stat.id === "cost_reduction";
  const isToken = stat.id === "tokens_per_pass";
  const isQuality = stat.id === "defect_rate";
  const Icon = isCost || isToken ? TrendingDown : isQuality ? ShieldCheck : Cpu;
  const label = isCost
    ? "Cost change vs baseline"
    : isToken
      ? "Tokens / solved task"
      : isQuality
        ? "Governed defect rate"
        : "Governed cache hit rate";
  const displayValue = isCost
    ? stat.signed_cost_label ||
      (finite(stat.value)
        ? formatSignedCostChange(stat.value)
        : String(stat.value))
    : finite(stat.value)
      ? `${stat.value.toFixed(1)}%`
      : stat.value;
  return (
    <article className="metric-card">
      <div className="metric-top">
        <span>{label}</span>
        <Icon size={19} />
      </div>
      <div
        className={`metric-value ${(isCost || isToken) && finite(stat.value) && stat.value < 0 ? "text-rust" : ""}`}
      >
        {displayValue}
        <span className="metric-tag">
          {isQuality ? "Quality" : isToken ? "All models" : "Recorded"}
        </span>
      </div>
      {METRIC_HELPERS[stat.id] && (
        <p className="metric-helper">{METRIC_HELPERS[stat.id]}</p>
      )}
      <div className="metric-comparison">
        <span>
          Baseline <strong>{stat.baseline}</strong>
        </span>
        <span>
          Governed <strong>{stat.icm}</strong>
        </span>
      </div>
      <div className="metric-foot">
        {stat.source} · {stat.n_tasks} {isToken ? "series" : "tasks"}
        {stat.ci95 && (
          <span className="confidence">
            95% CI: {stat.ci95[0]}% to {stat.ci95[1]}%
          </span>
        )}
      </div>
    </article>
  );
}

export const Overview = memo(function Overview({
  data,
}: {
  data: DashboardPayload;
}) {
  const [activeTab, setActiveTab] = useState<OverviewTab>("cost");
  const [showAllPriced, setShowAllPriced] = useState(false);
  const measured =
    !data.is_demo_report &&
    !data.is_simulation &&
    Boolean(data.cumulative?.has_measured_data);
  const tasks = useMemo(() => data.tasks || [], [data.tasks]);
  const taskModel = (task: TaskSummaryItem) =>
    task.model || task.arms.baseline?.model || governedArm(task)?.model || "";
  const taskKey = (task: TaskSummaryItem) =>
    task.series_id || `${task.task_id}::${taskModel(task)}`;
  const {
    multiModelTasks,
    pricedTasks,
    maxCost,
    legendArms,
    uniqueTasksCount,
  } = useMemo(() => {
    const taskIdCounts = new Map<string, number>();
    const priced: TaskSummaryItem[] = [];
    let maxVal = 0.001;
    const legendSet = new Set<string>();
    for (const task of tasks) {
      taskIdCounts.set(task.task_id, (taskIdCounts.get(task.task_id) || 0) + 1);
      if (
        finite(task.arms.baseline?.mean_cost_usd) ||
        finite(governedArm(task)?.mean_cost_usd)
      ) {
        priced.push(task);
        for (const n of armNames(task)) {
          const cost = task.arms[n]?.mean_cost_usd;
          if (finite(cost) && cost > maxVal) maxVal = cost;
          if (n !== "baseline") legendSet.add(n);
        }
      }
    }
    const multi = new Set<string>();
    for (const [id, count] of taskIdCounts) {
      if (count > 1) multi.add(id);
    }
    return {
      multiModelTasks: multi,
      pricedTasks: priced,
      maxCost: maxVal,
      legendArms: Array.from(legendSet),
      uniqueTasksCount: taskIdCounts.size,
    };
  }, [tasks]);
  const stats = measured ? data.headline?.stats || [] : [];
  const totalRunsCount = data.runs?.length ?? data.cumulative?.total_runs ?? 0;
  const { pricedRunsCount, archivedRunsCount, byModel } = useMemo(() => {
    const byModel = new Map<string, RunRecord[]>();
    let priced = 0;
    let archived = 0;
    for (const run of data.runs || []) {
      if (isPricedRun(run)) priced += 1;
      if (run.source_kind === "imported") {
        archived += 1;
      } else if (run.model) {
        const group = byModel.get(run.model);
        if (group) group.push(run);
        else byModel.set(run.model, [run]);
      }
    }
    return { pricedRunsCount: priced, archivedRunsCount: archived, byModel };
  }, [data.runs]);
  const unmeasuredSuites = useMemo(
    () =>
      (data.declared_benchmarks || []).filter(
        (b) => b.measured_runs === 0 || b.status === "suite present, unmeasured"
      ),
    [data.declared_benchmarks]
  );
  const liveRunsCount = totalRunsCount - archivedRunsCount;
  const headlineScope = data.headline?.scope;
  const shownPricedTasks = showAllPriced
    ? pricedTasks
    : pricedTasks.slice(0, 5);
  return (
    <>
      <section
        className="thesis-panel hero-stage"
        aria-labelledby="overview-title"
      >
        <div className="thesis-copy hero-copy">
          <span className={`badge ${measured ? "badge-green" : "badge-amber"}`}>
            {measured ? <ShieldCheck size={13} /> : <CircleHelp size={13} />}
            {measured
              ? "Measured results"
              : data.is_demo_report
                ? "Demo snapshot"
                : data.is_simulation
                  ? "Simulation snapshot"
                  : "Measurements unavailable"}
          </span>
          <h1 id="overview-title">ICM benchmarks</h1>
          <p>
            See how coding agents perform with plain prompts and with the
            Interpretable Context Methodology (ICM).
          </p>
          <ul className="snapshot-scope" aria-label="Snapshot coverage">
            <li>
              <strong>{totalRunsCount.toLocaleString("en-US")}</strong> runs
            </li>
            <li>
              <strong>{uniqueTasksCount}</strong> tasks
            </li>
            <li>
              <strong>{pricedRunsCount.toLocaleString("en-US")}</strong> priced
              runs
            </li>
          </ul>
          <div className="hero-actions">
            <a href="#tasks" className="button button-primary">
              Browse experiments <ArrowRight size={17} />
            </a>
            <a href="#analytics" className="button button-outline">
              Deep analytics <ArrowUpRight size={16} />
            </a>
          </div>
        </div>
        <OrbitPanel />
      </section>

      <section className="ideal-zones" aria-labelledby="ideal-zones-title">
        <WorkflowComparison runs={data.runs || []} />

        <details className="scope-disclosure">
          <summary>
            <span>Pooled results, dataset scope and workflow selection</span>
            <ChevronDown size={15} />
          </summary>
          <div className="scope-disclosure-body">
            {stats.length ? (
              <section
                className="metrics-grid"
                aria-label="Recorded benchmark metrics"
              >
                {stats.map((stat) => (
                  <Metric key={stat.id} stat={stat} />
                ))}
              </section>
            ) : (
              <div className="panel empty-state">
                <FlaskConical size={30} />
                <h2>Measurements start with evidence.</h2>
                <p>
                  {measured
                    ? "No headline statistics in this snapshot. Inspect individual experiments below."
                    : "This snapshot has no measured headline results. Explore the available records or refresh after adding verified runs."}
                </p>
                <a href="#audit" className="text-link">
                  Inspect evidence <ArrowRight size={16} />
                </a>
              </div>
            )}
            <p className="scope-disclosure-note">
              {headlineScope
                ? `${headlineScope.unique_task_count} tasks · ${headlineScope.total_run_count} runs · ${headlineScope.priced_run_count} priced runs · ${headlineScope.pooling_note || headlineScope.pooling_method}`
                : `${uniqueTasksCount} tasks · ${totalRunsCount} runs · ${pricedRunsCount} priced runs · pooled_sum (macro_average noted per task)`}
              {archivedRunsCount > 0
                ? ` (${liveRunsCount} live · ${archivedRunsCount} archived)`
                : ""}
              {unmeasuredSuites.length > 0
                ? ` · ${unmeasuredSuites.length} suite present, unmeasured`
                : ""}
            </p>
            <AdaptiveICM data={data} />
          </div>
        </details>
      </section>

      {/* Beat 3: Signature Interactive Pareto / Evolution Graph */}
      <IterationLineage data={data} />

      {/* Beat 4: Light Preview Panel (Cost by Task & Model Summary) */}
      <section className="panel overview-hub" aria-labelledby="hub-title">
        <div className="panel-heading overview-hub-head">
          <div>
            <span className="eyebrow">EXPLORE THE DATA</span>
            <h2 id="hub-title">Cost per task &amp; model summary</h2>
          </div>
          <SegmentedTabs<OverviewTab>
            idPrefix="overview-hub"
            ariaLabel="Overview chart sections"
            value={activeTab}
            onChange={setActiveTab}
            tabs={[
              { value: "cost", label: `Cost by task (${pricedTasks.length})` },
              { value: "models", label: `By model (${byModel.size})` },
            ]}
          />
        </div>

        <SegmentedTabPanel<OverviewTab>
          idPrefix="overview-hub"
          value="cost"
          activeValue={activeTab}
          className="hub-tab-body"
        >
          <section
            className="comparison-panel hub-panel-inner"
            aria-labelledby="comparison-title"
          >
            <div className="panel-heading">
              <div>
                <h3 id="comparison-title">Cost per run by task</h3>
                <p>Average USD per run — shorter bars mean lower spend.</p>
              </div>
              <div className="chart-legend">
                <span>
                  <i className="legend-baseline" />
                  Baseline
                </span>
                {legendArms.map((n) => (
                  <span key={n}>
                    <i className="legend-governed" />
                    {formatArm(n)}
                  </span>
                ))}
              </div>
            </div>
            <div
              className="cost-chart"
              role="group"
              aria-label="Cost comparison in US dollars. Values for baseline and governed runs are labeled on each row."
            >
              {shownPricedTasks.map((task) => {
                const baseline = task.arms.baseline?.mean_cost_usd;
                const mdl = taskModel(task);
                return (
                  <div className="chart-row" key={taskKey(task)}>
                    <a href="#tasks" className="chart-label">
                      {task.task_id}
                      <span>
                        {experimentNames[task.task_id] || "Experiment"}
                        {multiModelTasks.has(task.task_id) && mdl
                          ? ` · ${mdl}`
                          : ""}
                      </span>
                      <span className="badge badge-purple chart-arm-badge">
                        {formatArm(governedArmName(task))}
                      </span>
                    </a>
                    <div className="chart-bars">
                      <div className="bar-line">
                        <span
                          className="bar bar-baseline"
                          style={{
                            width: finite(baseline)
                              ? `${Math.max(1, (baseline / maxCost) * 100)}%`
                              : "0%",
                          }}
                        />
                        <span className="bar-value">
                          <span className="sr-only">Baseline </span>
                          {formatCurrency(baseline)}
                        </span>
                      </div>
                      {armNames(task)
                        .filter((n) => n !== "baseline")
                        .map((name) => {
                          const cost = task.arms[name]?.mean_cost_usd;
                          return (
                            <div className="bar-line" key={name}>
                              <span
                                className="bar bar-governed"
                                style={{
                                  width: finite(cost)
                                    ? `${Math.max(1, (cost / maxCost) * 100)}%`
                                    : "0%",
                                }}
                              />
                              <span className="bar-value">
                                <span className="sr-only">
                                  {formatArm(name)}{" "}
                                </span>
                                {formatCurrency(cost)}
                              </span>
                            </div>
                          );
                        })}
                    </div>
                  </div>
                );
              })}
              {!pricedTasks.length && (
                <p className="empty-inline">
                  No priced experiment comparisons available.
                </p>
              )}
            </div>
            {pricedTasks.length > 5 && (
              <div className="hub-show-more">
                <button
                  type="button"
                  className="button button-outline"
                  onClick={() => setShowAllPriced((cur) => !cur)}
                >
                  {showAllPriced
                    ? "Show fewer tasks"
                    : `Show all ${pricedTasks.length} priced tasks`}
                </button>
              </div>
            )}
            <div className="panel-bottom">
              <span>
                USD per run ·{" "}
                {measured
                  ? "Recorded usage estimates"
                  : "Demo / non-measured data"}
              </span>
              <a className="text-link" href="#tasks">
                View all tasks <ArrowUpRight size={15} />
              </a>
            </div>
          </section>
        </SegmentedTabPanel>

        <SegmentedTabPanel<OverviewTab>
          idPrefix="overview-hub"
          value="models"
          activeValue={activeTab}
          className="hub-tab-body"
        >
          <ModelSummary byModel={byModel} liveRunsCount={liveRunsCount} />
        </SegmentedTabPanel>
      </section>

      {/* Block 5: Compact Next-Step Strip */}
      <section className="explore-strip">
        <div className="explore-strip-icon">
          <SlidersIcon />
        </div>
        <div>
          <span className="eyebrow">NEXT STEPS</span>
          <h2>Test another rate card or inspect the raw logs</h2>
          <p>
            Reprice the recorded token workload on other models, or audit every
            run in the ledger.
          </p>
        </div>
        <div className="explore-strip-actions">
          <a href="#simulator" className="button button-outline">
            Open simulator <ArrowUpRight size={17} />
          </a>
          <a href="#audit" className="button button-primary">
            Evidence ledger <ArrowRight size={17} />
          </a>
        </div>
      </section>
    </>
  );
});

function ModelSummary({
  byModel,
  liveRunsCount,
}: {
  byModel: Map<string, RunRecord[]>;
  liveRunsCount: number;
}) {
  const modelSummaries = useMemo(() => {
    const runTokens = (r: RunRecord) =>
      finite(r.total_tokens)
        ? r.total_tokens
        : (finite(r.input_tokens) ? r.input_tokens : 0) +
          (finite(r.output_tokens) ? r.output_tokens : 0);
    const hasTokens = (r: RunRecord) =>
      finite(r.total_tokens) ||
      finite(r.input_tokens) ||
      finite(r.output_tokens);
    // Runs without token telemetry are left out, so a cohort with none shows "—", not 0.
    const tokensPerPass = (runs: RunRecord[]) => {
      const metered = runs.filter(hasTokens);
      const passed = metered.filter(
        (r) => r.verification_status === "passed"
      ).length;
      return passed > 0
        ? metered.reduce((s, r) => s + runTokens(r), 0) / passed
        : null;
    };
    const sumUsd = (runs: RunRecord[]) => {
      const priced = runs.filter(
        (r) => r.is_comparison_eligible && finite(r.cost_usd)
      );
      return priced.length > 0
        ? priced.reduce((s, r) => s + (r.cost_usd as number), 0)
        : null;
    };
    return Array.from(byModel.keys())
      .sort()
      .map((model) => {
        const runs = byModel.get(model)!;
        const baseRuns = runs.filter((r) => r.arm === "baseline");
        const govRuns = runs.filter((r) => r.arm !== "baseline");
        const basePassed = baseRuns.filter(
          (r) => r.verification_status === "passed"
        ).length;
        const govPassed = govRuns.filter(
          (r) => r.verification_status === "passed"
        ).length;
        const baseTokPass = tokensPerPass(baseRuns);
        const govTokPass = tokensPerPass(govRuns);
        const tokDeltaPct =
          baseTokPass != null && baseTokPass > 0 && govTokPass != null
            ? ((baseTokPass - govTokPass) / baseTokPass) * 100
            : null;
        const baseTools = baseRuns.reduce(
          (s, r) => s + (finite(r.tool_calls_count) ? r.tool_calls_count : 0),
          0
        );
        const baseErrors = baseRuns.reduce(
          (s, r) => s + (finite(r.tool_errors_count) ? r.tool_errors_count : 0),
          0
        );
        const govTools = govRuns.reduce(
          (s, r) => s + (finite(r.tool_calls_count) ? r.tool_calls_count : 0),
          0
        );
        const govErrors = govRuns.reduce(
          (s, r) => s + (finite(r.tool_errors_count) ? r.tool_errors_count : 0),
          0
        );
        const acu = acuTelemetrySummary(runs);
        return {
          model,
          liveRuns: runs.length,
          baseTotal: baseRuns.length,
          basePassed,
          govTotal: govRuns.length,
          govPassed,
          baseTokPass,
          govTokPass,
          tokDeltaPct,
          baseTools,
          baseErrors,
          govTools,
          govErrors,
          baseUsd: sumUsd(baseRuns),
          govUsd: sumUsd(govRuns),
          acuRuns: acu.runsWithAcus,
          totalAcus: acu.totalAcus,
        };
      });
  }, [byModel]);
  return (
    <>
      <div className="panel-heading">
        <div>
          <h3 id="cross-model-title">
            Performance &amp; token efficiency by model
          </h3>
          <p>
            Every live model tested so far. Priced models report estimated USD
            spend; unpriced models track pass rate, tokens, or tool calls.
          </p>
        </div>
        <span className="badge badge-purple">
          {modelSummaries.length} models · {liveRunsCount} live runs
        </span>
      </div>
      {modelSummaries.length > 0 ? (
        <div
          className="table-scroll"
          role="region"
          aria-label="Cross-model performance summary"
          tabIndex={0}
        >
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Model</th>
                <th scope="col">Live runs</th>
                <th scope="col">Pass (Base / Gov)</th>
                <th scope="col">Tokens / pass (Base → Gov)</th>
                <th scope="col">Δ Tokens</th>
                <th scope="col">Tool calls (err)</th>
                <th scope="col">ACU (metadata)</th>
                <th scope="col">Priced USD (Base → Gov)</th>
              </tr>
            </thead>
            <tbody>
              {modelSummaries.map((m) => (
                <tr key={m.model}>
                  <th scope="row">{m.model}</th>
                  <td>{m.liveRuns}</td>
                  <td>
                    {m.basePassed}/{m.baseTotal} / {m.govPassed}/{m.govTotal}
                  </td>
                  <td>
                    {m.baseTokPass != null ? formatTokens(m.baseTokPass) : "—"}{" "}
                    → {m.govTokPass != null ? formatTokens(m.govTokPass) : "—"}
                  </td>
                  <td>
                    {m.tokDeltaPct != null ? (
                      <span
                        className={
                          m.tokDeltaPct >= 0 ? "text-sea" : "text-rust"
                        }
                      >
                        {m.tokDeltaPct >= 0
                          ? `−${m.tokDeltaPct.toFixed(1)}%`
                          : `+${Math.abs(m.tokDeltaPct).toFixed(1)}%`}
                      </span>
                    ) : (
                      "—"
                    )}
                  </td>
                  <td>
                    {m.baseTools} ({m.baseErrors}) / {m.govTools} ({m.govErrors}
                    )
                  </td>
                  <td>
                    {m.acuRuns > 0 ? `${m.totalAcus.toFixed(2)} ACU` : "—"}
                  </td>
                  <td>
                    {m.baseUsd != null && m.govUsd != null
                      ? `${formatCurrency(m.baseUsd)} → ${formatCurrency(m.govUsd)}`
                      : "Unpriced"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="empty-inline">No live model runs in this snapshot.</p>
      )}
    </>
  );
}

function SlidersIcon() {
  return <Cpu size={24} strokeWidth={1.5} />;
}
