import {
  ArmStats,
  DashboardPayload,
  RunRecord,
  TaskSummaryItem,
} from "../types";

// A tuple carries only the differences from the matching top-level record.
type RunDelta = [id: number, overrides: Partial<RunRecord>, removed: string[]];
export type RunRef = number | RunDelta | RunRecord;

// High-repetition metadata fields interned into `_strings` during compaction.
const INTERNED_RUN_FIELDS = [
  "evaluator_hash",
  "contract_hash",
  "evidence_status",
  "cost_status",
  "reporting_category",
  "execution_status",
  "verification_status",
  "manifest_id",
  "source_kind",
  "model",
  "arm",
  "task_id",
  "notes",
] as const;

const owns = (record: object, key: string): boolean =>
  Object.prototype.hasOwnProperty.call(record, key);

function decodeInternedRun(
  run: RunRecord,
  strings: string[] | undefined,
  reasons: string[][] | undefined
): RunRecord {
  if ((!strings || !strings.length) && (!reasons || !reasons.length)) {
    return run;
  }
  if (!run || typeof run !== "object") {
    return run;
  }
  let cloned: Record<string, unknown> | null = null;
  const src = run as unknown as Record<string, unknown>;
  if (strings && strings.length) {
    for (const field of INTERNED_RUN_FIELDS) {
      const val = src[field];
      if (
        typeof val === "number" &&
        Number.isInteger(val) &&
        val >= 0 &&
        val < strings.length
      ) {
        if (!cloned) cloned = { ...src };
        cloned[field] = strings[val];
      }
    }
  }
  if (reasons && reasons.length) {
    const rVal = src.exclusion_reasons;
    if (
      typeof rVal === "number" &&
      Number.isInteger(rVal) &&
      rVal >= 0 &&
      rVal < reasons.length
    ) {
      if (!cloned) cloned = { ...src };
      cloned.exclusion_reasons = [...reasons[rVal]];
    }
  }
  return cloned ? (cloned as unknown as RunRecord) : run;
}

function internRuns(runs: RunRecord[]): {
  runs: RunRecord[];
  strings?: string[];
  reasons?: string[][];
} {
  if (runs.length < 16) return { runs };
  const counts = new Map<string, number>();
  const reasonCounts = new Map<string, { arr: string[]; count: number }>();
  for (const run of runs) {
    const rec = run as unknown as Record<string, unknown>;
    for (const field of INTERNED_RUN_FIELDS) {
      const val = rec[field];
      if (typeof val === "string" && val.length >= 4) {
        counts.set(val, (counts.get(val) || 0) + 1);
      }
    }
    const rVal = rec.exclusion_reasons;
    if (Array.isArray(rVal) && rVal.length > 0) {
      const key = JSON.stringify(rVal);
      const entry = reasonCounts.get(key);
      if (entry) entry.count += 1;
      else reasonCounts.set(key, { arr: [...rVal], count: 1 });
    }
  }
  const strings: string[] = [];
  const indexByStr = new Map<string, number>();
  for (const [str, count] of counts.entries()) {
    // Only intern strings whose repetition saves net JSON bytes.
    if (count >= 3 && (count - 1) * (str.length + 2) > str.length + 6) {
      indexByStr.set(str, strings.length);
      strings.push(str);
    }
  }
  const reasons: string[][] = [];
  const indexByReason = new Map<string, number>();
  for (const [key, entry] of reasonCounts.entries()) {
    if (entry.count >= 2 && (entry.count - 1) * key.length > key.length + 6) {
      indexByReason.set(key, reasons.length);
      reasons.push(entry.arr);
    }
  }
  if (!strings.length && !reasons.length) return { runs };
  const encoded = runs.map((run) => {
    const rec = run as unknown as Record<string, unknown>;
    let cloned: Record<string, unknown> | null = null;
    if (strings.length) {
      for (const field of INTERNED_RUN_FIELDS) {
        const val = rec[field];
        if (typeof val === "string") {
          const idx = indexByStr.get(val);
          if (idx !== undefined) {
            if (!cloned) cloned = { ...rec };
            cloned[field] = idx;
          }
        }
      }
    }
    if (
      reasons.length &&
      Array.isArray(rec.exclusion_reasons) &&
      rec.exclusion_reasons.length > 0
    ) {
      const idx = indexByReason.get(JSON.stringify(rec.exclusion_reasons));
      if (idx !== undefined) {
        if (!cloned) cloned = { ...rec };
        cloned.exclusion_reasons = idx;
      }
    }
    return cloned ? (cloned as unknown as RunRecord) : run;
  });
  return {
    runs: encoded,
    ...(strings.length ? { strings } : {}),
    ...(reasons.length ? { reasons } : {}),
  };
}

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
  _strings?: string[];
  _reasons?: string[][];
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
  const stringTable = Array.isArray((raw as RawDashboardPayload)._strings)
    ? (raw as RawDashboardPayload)._strings
    : undefined;
  const reasonTable = Array.isArray((raw as RawDashboardPayload)._reasons)
    ? (raw as RawDashboardPayload)._reasons
    : undefined;
  const rawRuns = Array.isArray(raw.runs) ? raw.runs : [];
  const runs =
    stringTable || reasonTable
      ? rawRuns.map((run) => decodeInternedRun(run, stringTable, reasonTable))
      : rawRuns;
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

  const {
    _strings: _omitStrings,
    _reasons: _omitReasons,
    ...restRaw
  } = raw as RawDashboardPayload;
  void _omitStrings;
  void _omitReasons;
  return {
    ...restRaw,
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

  const interned = internRuns(runs);
  const result: RawDashboardPayload = {
    ...restRaw,
    ...(interned.strings ? { _strings: interned.strings } : {}),
    ...(interned.reasons ? { _reasons: interned.reasons } : {}),
    runs: interned.runs,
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
