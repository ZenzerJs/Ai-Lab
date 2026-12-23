import {
  ArmStats,
  DashboardPayload,
  RunRecord,
  TaskSummaryItem,
} from "../types";

// A tuple carries only the differences from the matching top-level record.
type RunDelta = [id: number, overrides: Partial<RunRecord>, removed: string[]];
export type RunRef = number | RunDelta | RunRecord;

const owns = (record: object, key: string): boolean =>
  Object.prototype.hasOwnProperty.call(record, key);

function equalJsonValue(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  if (
    a === null ||
    b === null ||
    typeof a !== "object" ||
    typeof b !== "object"
  )
    return false;
  if (Array.isArray(a) !== Array.isArray(b)) return false;
  const left = a as Record<string, unknown>;
  const right = b as Record<string, unknown>;
  const keys = Object.keys(left);
  return (
    keys.length === Object.keys(right).length &&
    keys.every(
      (key) => owns(right, key) && equalJsonValue(left[key], right[key])
    )
  );
}

export interface RawArmStats extends Omit<ArmStats, "runs"> {
  runs?: RunRef[];
}

export interface RawTaskSummaryItem extends Omit<
  TaskSummaryItem,
  "arms" | "excluded_runs"
> {
  arms: Record<string, RawArmStats | undefined>;
  excluded_runs?: RunRef[];
}

export interface RawDashboardPayload extends Omit<DashboardPayload, "tasks"> {
  tasks: RawTaskSummaryItem[];
}

function hydrateRunList(
  refs: RunRef[] | undefined,
  runsById: Map<number, RunRecord>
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
    } else if (Array.isArray(item)) {
      const [id, overrides, removed] = item;
      const resolved = runsById.get(id);
      if (resolved) {
        const run = { ...resolved, ...overrides };
        for (const key of removed) {
          delete (run as unknown as Record<string, unknown>)[key];
        }
        hydrated.push(run);
      }
    } else if (item && typeof item === "object") {
      hydrated.push(item);
    }
  }
  return hydrated;
}

/**
 * Hydrate a dashboard snapshot payload so normalized run IDs inside
 * `tasks[].arms[].runs` and `tasks[].excluded_runs` resolve against top-level
 * `runs`, applying any record-specific field additions or removals.
 *
 * Backwards-compatible with legacy snapshots that embed full `RunRecord`
 * objects inline.
 */
export function hydrateDashboardPayload(
  raw: RawDashboardPayload | DashboardPayload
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
      const { runs: armRuns, ...rest } = armStats;
      hydratedArms[armName] = Array.isArray(armRuns)
        ? { ...rest, runs: hydrateRunList(armRuns, runsById) }
        : (rest as ArmStats);
    }

    const { excluded_runs: excluded, ...rest } = task;
    const hydratedTask: TaskSummaryItem = {
      ...rest,
      arms: hydratedArms,
      ...(Array.isArray(excluded)
        ? { excluded_runs: hydrateRunList(excluded, runsById) }
        : {}),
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
  refs: RunRef[],
  runsById: Map<number, RunRecord>
): RunRef[] {
  return refs.map((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return item;
    const original = runsById.get(item.id);
    if (!original) return item;

    const left = item as unknown as Record<string, unknown>;
    const right = original as unknown as Record<string, unknown>;
    const overrides = Object.fromEntries(
      Object.entries(left).filter(
        ([key, value]) =>
          !owns(right, key) || !equalJsonValue(value, right[key])
      )
    ) as Partial<RunRecord>;
    const removed = Object.keys(right).filter((key) => !owns(left, key));
    return Object.keys(overrides).length || removed.length
      ? [item.id, overrides, removed]
      : item.id;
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
  raw: RawDashboardPayload | DashboardPayload
): RawDashboardPayload {
  const runs = Array.isArray(raw.runs) ? raw.runs : [];
  const runsById = new Map<number, RunRecord>();
  for (const run of runs) {
    if (run && typeof run.id === "number") {
      runsById.set(run.id, run);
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
        ...(Array.isArray(armStats.runs)
          ? { runs: normalizeRunList(armStats.runs, runsById) }
          : {}),
      };
    }

    const compactTask: RawTaskSummaryItem = {
      ...task,
      arms: compactArms,
    };
    if (Array.isArray(task.excluded_runs)) {
      compactTask.excluded_runs = normalizeRunList(
        task.excluded_runs,
        runsById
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
    const { tasks: _omittedTasks, ...restCumulative } =
      result.cumulative as unknown as Record<string, unknown>;
    void _omittedTasks;
    result.cumulative =
      restCumulative as unknown as DashboardPayload["cumulative"];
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
