import type { TaskSummaryItem } from "../types";
import { finite, governedArmName } from "./workspace";

/**
 * Reconstruct the exporter-selected priced pairs from hydrated task arms.
 * Snapshot-wide counts are separate; never infer the sample from headline
 * labels, which can refer to the complete set of priced records.
 */
export function matchedHeadlinePairScope(tasks: TaskSummaryItem[]) {
  const taskIds = new Set<string>();
  const armCounts = new Map<string, number>();
  let pairs = 0;
  let jointlyPassing = 0;
  let series = 0;
  let baselineUsd = 0;
  let governedUsd = 0;
  for (const task of tasks) {
    if (!task.has_measured_data || !task.savings) continue;
    const arm = governedArmName(task);
    if (!arm) continue;
    const baseline = new Map(
      (task.arms.baseline?.runs || []).map((r) => [r.run_index, r])
    );
    const governed = new Map(
      (task.arms[arm]?.runs || []).map((r) => [r.run_index, r])
    );
    let seriesPairs = 0;
    for (const [index, b] of baseline) {
      const g = governed.get(index);
      if (!g || !finite(b.cost_usd) || !finite(g.cost_usd)) continue;
      baselineUsd += b.cost_usd;
      governedUsd += g.cost_usd;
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
    pairs,
    jointlyPassing,
    series,
    distinctTasks: taskIds.size,
    baselineUsd,
    governedUsd,
    armCounts: Object.fromEntries(armCounts),
  };
}
