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

export const UI_UNUSED_RUN_FIELDS = [
  "avg_fresh_input_per_call",
  "reporting_category",
  "max_consecutive_tool_streak",
  "manifest_id",
  "is_eligible",
  "num_turns",
] as const;

const UI_UNUSED_RUN_FIELD_SET = new Set<string>(UI_UNUSED_RUN_FIELDS);

function stripUnusedRunFields(run: RunRecord): RunRecord {
  if (!run || typeof run !== "object") return run;
  const cleaned: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(
    run as unknown as Record<string, unknown>
  )) {
    if (!UI_UNUSED_RUN_FIELD_SET.has(key)) {
      cleaned[key] = value;
    }
  }
  return cleaned as unknown as RunRecord;
}

function normalizeRunList(
  refs: RunRef[],
  runsById: Map<number, RunRecord>
): RunRef[] {
  return refs.map((item) => {
    if (Array.isArray(item)) {
      const [id, overrides, removed] = item;
      const cleanedOverrides = Object.fromEntries(
        Object.entries(overrides || {}).filter(
          ([key]) => !UI_UNUSED_RUN_FIELD_SET.has(key)
        )
      ) as Partial<RunRecord>;
      const cleanedRemoved = (removed || []).filter(
        (key) => !UI_UNUSED_RUN_FIELD_SET.has(key)
      );
      return Object.keys(cleanedOverrides).length || cleanedRemoved.length
        ? [id, cleanedOverrides, cleanedRemoved]
        : id;
    }
    if (!item || typeof item !== "object") return item;
    const strippedItem = stripUnusedRunFields(item);
    const original = runsById.get(strippedItem.id);
    if (!original) return strippedItem;

    const left = strippedItem as unknown as Record<string, unknown>;
    const right = original as unknown as Record<string, unknown>;
    const overrides = Object.fromEntries(
      Object.entries(left).filter(
        ([key, value]) =>
          !owns(right, key) || !equalJsonValue(value, right[key])
      )
    ) as Partial<RunRecord>;
    const removed = Object.keys(right).filter((key) => !owns(left, key));
    return Object.keys(overrides).length || removed.length
      ? [strippedItem.id, overrides, removed]
      : strippedItem.id;
  });
}

/**
 * Compact and deduplicate a dashboard snapshot payload without mutating input:
 * - strips UI-unused RunRecord fields from top-level and task-referenced runs
 * - replaces inline RunRecord objects in `tasks[].arms[].runs` and
 *   `tasks[].excluded_runs` with numeric run IDs referencing top-level `runs`
 * - strips redundant `cumulative.tasks` and UI-unused `campaign` and `timeline`
 */
export function compactDashboardPayload(
  raw: RawDashboardPayload | DashboardPayload
): RawDashboardPayload {
  const runs = Array.isArray(raw.runs)
    ? raw.runs.map(stripUnusedRunFields)
    : [];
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

  const {
    campaign: _omittedCampaign,
    timeline: _omittedTimeline,
    ...restRaw
  } = raw;
  void _omittedCampaign;
  void _omittedTimeline;

  const result: RawDashboardPayload = {
    ...restRaw,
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

  return result;
}
