import type { TaskSummaryItem } from "../types";
import { finite } from "./workspace";
import { benchmarkVersion, taskRevisionResolved } from "./benchmarkVersions";

// The exporter only falls back to these governed arms. For headline scope,
// require an explicit, recognized selection instead of guessing a fallback.
const GOVERNED_ARMS = new Set([
  "icm-subagents",
  "icm",
  "delegation",
  "governed",
  "icm_v3",
  "icm_staged",
  "icm_v2",
  "icm_lite",
]);

/**
 * Reconstruct the exporter-selected priced pairs from hydrated task arms.
 * Snapshot-wide counts are separate; never infer the sample from headline
 * labels, which can refer to the complete set of priced records.
 */
export function matchedHeadlinePairScope(tasks: TaskSummaryItem[]) {
  const taskIds = new Set<string>();
  const seenSeries = new Set<string>();
  let reconstructable = true;
  const armCounts = new Map<string, number>();
  let pairs = 0;
  let jointlyPassing = 0;
  let series = 0;
  let repeatedIndexRows = 0;
  let repeatedIndexSeries = 0;
  let baselineUsd = 0;
  let governedUsd = 0;
  let baselineTokens = 0;
  let governedTokens = 0;
  let completeTokens = true;
  for (const task of tasks) {
    if (!task.has_measured_data || !task.savings) continue;
    const arm = task.governed_arm;
    if (!arm || !GOVERNED_ARMS.has(arm) || !task.arms[arm]) {
      reconstructable = false;
      continue;
    }
    const revisions = new Set(
      [
        ...(task.arms.baseline?.runs || []),
        ...(task.arms[arm]?.runs || []),
      ].map((r) => benchmarkVersion(r).version ?? "unknown")
    );
    if (
      revisions.size > 1 ||
      [
        ...(task.arms.baseline?.runs || []),
        ...(task.arms[arm]?.runs || []),
      ].some((r) => !taskRevisionResolved(r, task.task_id))
    ) {
      reconstructable = false;
      continue;
    }
    const seriesKey = JSON.stringify([
      task.task_id,
      task.model || task.arms.baseline?.model || task.arms[arm]?.model || "",
      [...revisions][0],
    ]);
    const baselineRuns = task.arms.baseline?.runs || [];
    const governedRuns = task.arms[arm]?.runs || [];
    const baseline = new Map(baselineRuns.map((r) => [r.run_index, r]));
    const governed = new Map(governedRuns.map((r) => [r.run_index, r]));
    // Duplicate task/model series make the scope ambiguous. Repeated arm
    // indices within a series instead follow the exporter's last-record
    // selection (Map overwrites); disclose that conditioning separately.
    if (seenSeries.has(seriesKey)) {
      reconstructable = false;
      continue;
    }
    seenSeries.add(seriesKey);
    const overwritten =
      baselineRuns.length - baseline.size + governedRuns.length - governed.size;
    if (overwritten > 0) {
      repeatedIndexRows += overwritten;
      repeatedIndexSeries += 1;
    }
    let seriesPairs = 0;
    for (const [index, b] of baseline) {
      const g = governed.get(index);
      if (!g || !finite(b.cost_usd) || !finite(g.cost_usd)) continue;
      baselineUsd += b.cost_usd;
      governedUsd += g.cost_usd;
      if (finite(b.total_tokens) && finite(g.total_tokens)) {
        baselineTokens += b.total_tokens;
        governedTokens += g.total_tokens;
      } else completeTokens = false;
      pairs += 1;
      seriesPairs += 1;
      if (
        b.verification_status === "passed" &&
        g.verification_status === "passed"
      ) {
        jointlyPassing += 1;
      }
    }
    if (seriesPairs) {
      series += 1;
      taskIds.add(task.task_id);
      armCounts.set(arm, (armCounts.get(arm) || 0) + seriesPairs);
    }
  }
  return {
    reconstructable,
    pairs,
    jointlyPassing,
    series,
    distinctTasks: taskIds.size,
    repeatedIndexRows,
    repeatedIndexSeries,
    baselineUsd,
    governedUsd,
    baselineTokens: completeTokens && pairs > 0 ? baselineTokens : null,
    governedTokens: completeTokens && pairs > 0 ? governedTokens : null,
    armCounts: Object.fromEntries(armCounts),
  };
}
