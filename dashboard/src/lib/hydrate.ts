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

function normalizeRunList(
  refs: RunRef[] | undefined,
  validRunIds: Set<number>,
): RunRef[] {
  if (!Array.isArray(refs) || refs.length === 0) {
    return [];
  }
  return refs.map((item) => {
    if (
      item &&
      typeof item === "object" &&
      typeof item.id === "number" &&
      validRunIds.has(item.id)
    ) {
      return item.id;
    }
    return item;
  });
}

/**
 * Compact and deduplicate a dashboard snapshot payload without mutating input:
 * - replaces inline RunRecord objects in `tasks[].arms[].runs` and
 *   `tasks[].excluded_runs` with numeric run IDs referencing top-level `runs`
 * - strips redundant `cumulative.tasks`, `campaign.all_attempts`, and
 *   `campaign.by_task` blocks
 */
export function compactDashboardPayload(
  raw: RawDashboardPayload | DashboardPayload,
): RawDashboardPayload {
  const runs = Array.isArray(raw.runs) ? raw.runs : [];
  const validRunIds = new Set<number>();
  for (const run of runs) {
    if (run && typeof run.id === "number") {
      validRunIds.add(run.id);
    }
  }

  const rawTasks = Array.isArray(raw.tasks) ? raw.tasks : [];
  const compactTasks: RawTaskSummaryItem[] = rawTasks.map((task) => {
    const rawArms = task.arms || {};
    const compactArms: Record<string, RawArmStats | undefined> = {};
    for (const [armName, armStats] of Object.entries(rawArms)) {
      if (!armStats) continue;
      compactArms[armName] = {
        ...armStats,
        runs: normalizeRunList(armStats.runs, validRunIds),
      };
    }

    const compactTask: RawTaskSummaryItem = {
      ...task,
      arms: compactArms,
    };
    if (Array.isArray(task.excluded_runs)) {
      compactTask.excluded_runs = normalizeRunList(
        task.excluded_runs,
        validRunIds,
      );
    }
    return compactTask;
  });

  const result: RawDashboardPayload = {
    ...raw,
    runs,
    tasks: compactTasks,
  };

  if (result.cumulative && typeof result.cumulative === "object") {
    const { tasks: _omittedTasks, ...restCumulative } = result.cumulative as unknown as Record<
      string,
      unknown
    >;
    void _omittedTasks;
    result.cumulative = restCumulative as unknown as DashboardPayload["cumulative"];
  }

  if (result.campaign && typeof result.campaign === "object") {
    const {
      all_attempts: _omittedAttempts,
      by_task: _omittedByTask,
      ...restCampaign
    } = result.campaign as unknown as Record<string, unknown>;
    void _omittedAttempts;
    void _omittedByTask;
    result.campaign = restCampaign as unknown as DashboardPayload["campaign"];
  }

  return result;
}
