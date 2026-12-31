import type {
  DashboardPayload,
  RunRecord,
  TaskSummaryItem,
  CumulativeSummary,
} from "../types";
import { crossCheckBenchmarks, isPricedRun } from "./analytics";
import { matchedHeadlinePairScope } from "./headlineScope";
import {
  benchmarkVersion,
  excludeRevisedRun,
  taskSummaryRuns,
  taskRevisionResolved,
  annotateBenchmarkRun,
} from "./benchmarkVersions";

function annotateTask(task: TaskSummaryItem, pinned: boolean): TaskSummaryItem {
  return {
    ...task,
    arms: Object.fromEntries(
      Object.entries(task.arms).map(([name, arm]) => [
        name,
        arm
          ? {
              ...arm,
              runs: arm.runs.map((r) => annotateBenchmarkRun(r, pinned)),
            }
          : arm,
      ])
    ),
    excluded_runs: (task.excluded_runs || []).map((r) =>
      annotateBenchmarkRun(r, pinned)
    ),
  };
}

function counts(rows: RunRecord[]) {
  return {
    count: rows.length,
    passed: rows.filter((r) => r.verification_status === "passed").length,
    failed: rows.filter((r) => r.verification_status === "failed").length,
    priced: rows.filter(isPricedRun).length,
  };
}

function tally(
  rows: RunRecord[],
  key: (r: RunRecord) => string
): Record<string, number> {
  const map: Record<string, number> = {};
  for (const row of rows) {
    const k = key(row);
    map[k] = (map[k] || 0) + 1;
  }
  return map;
}

function deriveCumulative(
  tasks: TaskSummaryItem[],
  runs: RunRecord[]
): CumulativeSummary {
  const matched = matchedHeadlinePairScope(tasks);
  const havePairs = matched.reconstructable && matched.pairs > 0;
  const b = havePairs ? matched.baselineUsd : null;
  const g = havePairs ? matched.governedUsd : null;
  const savings = b !== null && g !== null ? b - g : null;
  const pct = savings !== null && b! > 0 ? (100 * savings) / b! : null;
  const bTokens = havePairs ? matched.baselineTokens : null;
  const gTokens = havePairs ? matched.governedTokens : null;
  const bRate =
    b !== null && bTokens && bTokens > 0 ? (b / bTokens) * 1e6 : null;
  const gRate =
    g !== null && gTokens && gTokens > 0 ? (g / gTokens) * 1e6 : null;
  const rateSaved = bRate !== null && gRate !== null ? bRate - gRate : null;
  const measured = tasks.filter((t) => t.has_measured_data);
  const groupCounts = counts(runs);
  return {
    has_measured_data: havePairs,
    tasks_evaluated: measured.length,
    total_tasks: tasks.length,
    total_runs: measured.reduce(
      (n, t) =>
        n +
        (t.arms.baseline?.n || 0) +
        (t.governed_arm ? t.arms[t.governed_arm]?.n || 0 : 0),
      0
    ),
    scheduled_count: runs.length,
    completed_count: runs.filter((r) => r.execution_status === "completed")
      .length,
    verified_count: groupCounts.passed,
    failed_count: runs.filter(
      (r) =>
        r.verification_status === "failed" ||
        r.verification_status === "evaluator_error" ||
        r.execution_status === "failed"
    ).length,
    excluded_count: runs.filter((r) => r.is_comparison_eligible === false)
      .length,
    source_kind_counts: tally(runs, (r) => r.source_kind || "unknown"),
    evidence_status_counts: tally(runs, (r) => r.evidence_status || "missing"),
    fixture_runs_count: runs.filter((r) => r.source_kind === "fixture").length,
    historical_runs_count: runs.filter(
      (r) => r.reporting_category === "historical"
    ).length,
    imported_runs_count: runs.filter((r) => r.source_kind === "imported")
      .length,
    simulated_runs_count: runs.filter((r) => Boolean(r.is_simulation)).length,
    passed_runs_count: groupCounts.passed,
    failed_runs_count: groupCounts.failed,
    cost_incomplete_runs_count: groupCounts.count - groupCounts.priced,
    comparison_eligible_runs_count: runs.filter(
      (r) => r.is_comparison_eligible === true
    ).length,
    total_baseline_cost_usd: b,
    total_icm_cost_usd: g,
    total_baseline_tokens: bTokens,
    total_icm_tokens: gTokens,
    cumulative_savings_usd: savings,
    cumulative_savings_percent: pct,
    pct_saved_usd: pct,
    cost_per_mtok_baseline: bRate,
    cost_per_mtok_icm: gRate,
    savings_usd_per_mtok: rateSaved,
    projected_savings_10m: rateSaved !== null ? rateSaved * 10 : null,
    projected_savings_100m: rateSaved !== null ? rateSaved * 100 : null,
  };
}

export function projectBenchmarkVersions(
  comparison: DashboardPayload,
  observations: RunRecord[],
  exclude: boolean,
  pinnedLegacy: boolean
) {
  const historical = comparison.runs.map((r) =>
    annotateBenchmarkRun(r, pinnedLegacy)
  );
  const provisional = observations.map((r) =>
    annotateBenchmarkRun(r, pinnedLegacy)
  );
  const all = [...historical, ...provisional];
  const removed = all.filter(excludeRevisedRun);
  const statusByTask = new Map<string, Map<string, number>>();
  for (const r of removed) {
    const v = benchmarkVersion(r).version ?? "unknown revision";
    const versions = statusByTask.get(r.task_id) || new Map<string, number>();
    versions.set(v, (versions.get(v) || 0) + 1);
    statusByTask.set(r.task_id, versions);
  }
  const details = [...statusByTask]
    .sort(([a], [b]) => a.localeCompare(b))
    .flatMap(([task, versions]) =>
      [...versions]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([version, count]) => ({ task, version, count }))
    );

  const keptHistorical = exclude
    ? historical.filter((r) => !excludeRevisedRun(r))
    : historical;
  const keptObservations = exclude
    ? provisional.filter((r) => !excludeRevisedRun(r))
    : provisional;
  const allowed = new Map(keptHistorical.map((r) => [r.id, r]));
  const tasks = comparison.tasks.map((t) => annotateTask(t, pinnedLegacy));
  const homogeneous = tasks.filter((t) => {
    const refs = taskSummaryRuns(t);
    const versions = new Set(
      refs.map((r) => benchmarkVersion(r).version ?? "unknown")
    );
    return (
      versions.size <= 1 &&
      (!t.has_measured_data || refs.length > 0) &&
      refs.every((r) => {
        const original = allowed.get(r.id);
        return (
          original &&
          taskRevisionResolved(original) &&
          taskRevisionResolved(r, t.task_id) &&
          original.task_id === r.task_id &&
          original.model === r.model &&
          original.arm === r.arm &&
          benchmarkVersion(original).version === benchmarkVersion(r).version
        );
      })
    );
  });
  // If a future payload mixes revisions inside one precomputed series, its
  // mean/cost-derived statistics cannot be separated without source records
  // with exact versioned aggregation. Keep the individual runs for scoped
  // analyses and the evidence ledger; omit only the unsafe precomputed series.
  const partlyRetainedSeries = tasks.filter((t) => {
    const refs = taskSummaryRuns(t);
    return !homogeneous.includes(t) && refs.some((r) => allowed.has(r.id));
  }).length;
  const versionsByTask = new Map<string, Set<string>>();
  for (const r of keptHistorical) {
    const versions = versionsByTask.get(r.task_id) || new Set<string>();
    versions.add(benchmarkVersion(r).version ?? "unknown");
    versionsByTask.set(r.task_id, versions);
  }
  const ambiguousProjection =
    keptHistorical.some((r) => !taskRevisionResolved(r)) ||
    [...versionsByTask.values()].some((versions) => versions.size > 1);
  const rebuild =
    exclude || homogeneous.length !== tasks.length || ambiguousProjection;
  const summary = {
    total: counts(all),
    excluded: counts(removed),
    historical: counts(historical),
    provisional: counts(provisional),
    retainedHistorical: counts(keptHistorical),
    retainedProvisional: counts(keptObservations),
    details,
    partlyRetainedSeries,
    scopedProjection: rebuild,
  };
  if (!rebuild)
    return {
      data: { ...comparison, runs: historical, tasks },
      observations: provisional,
      summary,
    };

  const cumulative = deriveCumulative(homogeneous, keptHistorical);
  const scope = matchedHeadlinePairScope(homogeneous);
  const pct = cumulative.cumulative_savings_percent;
  const headline =
    pct !== null && scope.reconstructable
      ? {
          sentence: null,
          scope: {
            unique_task_count: new Set(homogeneous.map((t) => t.task_id)).size,
            paired_priced_task_count: scope.series,
            total_run_count: keptHistorical.length,
            priced_run_count: summary.retainedHistorical.priced,
            pooling_method: "pooled_sum",
            pooling_note: "Recomputed selected-version matched priced pairs",
            savings_pct: pct,
            cost_delta_pct: -pct,
          },
          stats: [
            {
              id: "cost_reduction",
              label: "Cost comparison",
              value: pct,
              unit: "%",
              baseline: `$${scope.baselineUsd.toFixed(4)}`,
              icm: `$${scope.governedUsd.toFixed(4)}`,
              n_baseline: scope.pairs,
              n_icm: scope.pairs,
              n_tasks: scope.series,
              source: "Scoped recorded estimates",
            },
          ],
        }
      : null;

  // Old timeline points have no task version. Only a whole-task subset of the
  // exact pinned historical snapshot can safely reuse them; cumulative sums
  // must be rebuilt rather than copied. Other precomputed metrics are omitted.
  const retainedTaskIds = new Set(keptHistorical.map((r) => r.task_id));
  let running = 0;
  const timeline =
    pinnedLegacy && !partlyRetainedSeries && !ambiguousProjection
      ? (comparison.timeline ?? [])
          .filter((p) => retainedTaskIds.has(p.task_id))
          .map((p, i) => {
            running += p.delta_saved_usd;
            return { ...p, step: i + 1, cumulative_savings_usd: running };
          })
      : [];

  return {
    data: {
      ...comparison,
      runs: keptHistorical,
      tasks: homogeneous,
      cumulative,
      headline,
      timeline,
      has_data: keptHistorical.length > 0,
      declared_benchmarks: crossCheckBenchmarks(
        (comparison.declared_benchmarks || []).map((b) => b.task_id),
        homogeneous,
        keptHistorical
      ),
      cascade: [],
      operational: undefined,
      quality_rubric: null,
      campaign: null,
      iteration_lineage: comparison.iteration_lineage
        ? { ...comparison.iteration_lineage, versions: [], has_data: false }
        : undefined,
    },
    observations: keptObservations,
    summary,
  };
}
