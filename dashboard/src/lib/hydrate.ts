import {
  ArmStats,
  DashboardPayload,
  RunRecord,
  TaskSummaryItem,
} from "../types";

export type RunRef = number | RunRecord;

export interface RawArmStats extends Omit<ArmStats, "runs"> {
  runs?: RunRef[];
}

export interface RawTaskSummaryItem
  extends Omit<TaskSummaryItem, "arms" | "excluded_runs"> {
  arms: Record<string, RawArmStats | undefined>;
  excluded_runs?: RunRef[];
}

export interface RawDashboardPayload extends Omit<DashboardPayload, "tasks"> {
  tasks: RawTaskSummaryItem[];
}

function hydrateRunList(
  refs: RunRef[] | undefined,
  runsById: Map<number, RunRecord>,
): RunRecord[] {
  if (!Array.isArray(refs) || refs.length === 0) {
    return [];
  }
  const hydrated: RunRecord[] = [];
  for (const item of refs) {
    if (typeof item === "number") {
      const resolved = runsById.get(item);
      if (resolved) {
        hydrated.push(resolved);
      }
    } else if (item && typeof item === "object") {
      hydrated.push(item);
    }
  }
  return hydrated;
}

/**
 * Hydrate a dashboard snapshot payload so normalized run IDs inside
 * `tasks[].arms[].runs` and `tasks[].excluded_runs` resolve to the matching
 * `RunRecord` objects from top-level `runs`.
 *
 * Backwards-compatible with legacy snapshots that embed full `RunRecord`
 * objects inline.
 */
export function hydrateDashboardPayload(
  raw: RawDashboardPayload | DashboardPayload,
): DashboardPayload {
  const runs = Array.isArray(raw.runs) ? raw.runs : [];
  const runsById = new Map<number, RunRecord>();
  for (const run of runs) {
    if (run && typeof run.id === "number") {
      runsById.set(run.id, run);
    }
  }

  const rawTasks = Array.isArray(raw.tasks) ? raw.tasks : [];
  const hydratedTasks: TaskSummaryItem[] = rawTasks.map((task) => {
    const rawArms = task.arms || {};
    const hydratedArms: TaskSummaryItem["arms"] = {};
    for (const [armName, armStats] of Object.entries(rawArms)) {
      if (!armStats) continue;
      hydratedArms[armName] = {
        ...armStats,
        runs: hydrateRunList(armStats.runs, runsById),
      };
    }

    const hydratedTask: TaskSummaryItem = {
      ...task,
      arms: hydratedArms,
      excluded_runs: Array.isArray(task.excluded_runs)
        ? hydrateRunList(task.excluded_runs, runsById)
        : undefined,
    };
    return hydratedTask;
  });

  return {
    ...raw,
    runs,
    tasks: hydratedTasks,
  };
}
