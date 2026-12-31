import type { RunRecord, TaskSummaryItem } from "../types";

// These task revisions are established by #125 and #126. This is task-version
// metadata, not the independent ICM workflow contract_version.
export const REVISED_BENCHMARKS = [
  "BENCH-013",
  "BENCH-016",
  "BENCH-022",
  "BENCH-023",
  "BENCH-024",
  "BENCH-026",
  "BENCH-030",
  "BENCH-031",
  "BENCH-040",
] as const;
const revised = new Set<string>(REVISED_BENCHMARKS);
const isBenchmark = (id: string) => /^BENCH-\d{3}$/.test(id);

export type BenchmarkVersion = {
  version: string | null;
  status: "superseded" | "current" | "unknown" | "unchanged";
  origin: "recorded" | "legacy-snapshot" | "unknown";
};

function normalizeVersion(value: unknown): string | null {
  if (typeof value !== "string") return null;
  if (value === "1") return "1.0.0";
  return /^\d+\.\d+\.\d+$/.test(value) ? value : null;
}

// No inferred current version. The only inferred old revision is the exact
// byte-pinned snapshot predating these installed revisions (see costReview.ts).
export function benchmarkVersion(
  run: RunRecord,
  pinnedLegacy = false
): BenchmarkVersion {
  const explicit = run.task_version;
  let noteVersion: unknown;
  if (typeof run.notes === "string" && run.notes.trim().startsWith("{")) {
    try {
      const note = JSON.parse(run.notes);
      if (note && typeof note === "object" && !Array.isArray(note))
        noteVersion = note.task_version;
    } catch {
      /* legacy free-form notes are not version evidence */
    }
  }
  const field = normalizeVersion(explicit);
  const note = normalizeVersion(noteVersion);
  const contradictory =
    (explicit != null && !field) ||
    (noteVersion != null && !note) ||
    (field != null && note != null && field !== note);
  let version = contradictory ? null : (field ?? note);
  let origin: BenchmarkVersion["origin"] = version
    ? run.task_version_origin === "legacy-snapshot" && version === "1.0.0"
      ? "legacy-snapshot"
      : "recorded"
    : "unknown";
  if (
    !version &&
    !contradictory &&
    explicit == null &&
    noteVersion == null &&
    pinnedLegacy &&
    isBenchmark(run.task_id)
  ) {
    version = "1.0.0";
    origin = "legacy-snapshot";
  }
  if (!revised.has(run.task_id))
    return { version, status: "unchanged", origin };
  return {
    version,
    origin,
    status:
      version === "1.0.0"
        ? "superseded"
        : version === "2.0.0"
          ? "current"
          : "unknown",
  };
}

// The revision is part of strict task matching even when evaluator hashes
// happen to be equal. Unknown revisions must not match a known revision.
export function taskRevisionKey(run: RunRecord, fallbackId = ""): string {
  const id = run.task_id || fallbackId;
  const { version } = benchmarkVersion(run);
  return revised.has(id) ||
    (isBenchmark(id) && version !== "1.0.0") ||
    (version && version !== "1.0.0")
    ? `${id} @ ${version ?? "unknown revision"}`
    : id;
}

// A versioned benchmark with unresolved or unrecognized revision can still
// be shown as an observation, but cannot support a strict same-task comparison.
export function taskRevisionResolved(run: RunRecord, fallbackId = ""): boolean {
  const id = run.task_id || fallbackId;
  if (!isBenchmark(id)) return true;
  const info = benchmarkVersion(run.task_id ? run : { ...run, task_id: id });
  return revised.has(id)
    ? info.status === "superseded" || info.status === "current"
    : info.version === "1.0.0";
}

export function annotateBenchmarkRun(
  run: RunRecord,
  pinned: boolean
): RunRecord {
  const { version, origin } = benchmarkVersion(run, pinned);
  return version != null &&
    (run.task_version !== version || run.task_version_origin !== origin)
    ? { ...run, task_version: version, task_version_origin: origin }
    : run;
}

export function taskSummaryRuns(task: TaskSummaryItem): RunRecord[] {
  return [
    ...Object.values(task.arms).flatMap((arm) => arm?.runs || []),
    ...(task.excluded_runs || []),
  ];
}

// Display a revision for a retained, version-homogeneous series only.
export function summaryBenchmarkVersion(
  task: TaskSummaryItem
): BenchmarkVersion | null {
  if (!revised.has(task.task_id)) return null;
  const versions = taskSummaryRuns(task).map((r) => benchmarkVersion(r));
  if (!versions.length)
    return { version: null, status: "unknown", origin: "unknown" };
  return versions.every((v) => v.version === versions[0].version)
    ? versions[0]
    : { version: null, status: "unknown", origin: "unknown" };
}

export function excludeRevisedRun(run: RunRecord): boolean {
  const { status } = benchmarkVersion(run);
  return status === "superseded" || status === "unknown";
}

// A future all-view can contain independent homogeneous v1/v2 series with the
// same original series_id. Keep their card and chart identity distinct.
export function versionedSeriesKey(
  task: TaskSummaryItem,
  model: string
): string {
  const base = task.series_id || `${task.task_id}::${model}`;
  const versions = new Set(
    taskSummaryRuns(task).map((r) => benchmarkVersion(r).version)
  );
  const version = versions.size === 1 ? [...versions][0] : null;
  return version && version !== "1.0.0"
    ? `${base}::task-revision:${version}`
    : base;
}
