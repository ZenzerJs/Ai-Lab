import type { BenchmarkVersion } from "../../lib/benchmarkVersions";
import { REVISED_BENCHMARKS } from "../../lib/benchmarkVersions";
import type { projectBenchmarkVersions } from "../../lib/benchmarkVersionProjection";

export function BenchmarkVersionBadge({
  version,
}: {
  version: BenchmarkVersion | null;
}) {
  if (!version || version.status === "unchanged") return null;
  return (
    <span
      className={`badge ${version.status === "current" ? "badge-green" : "badge-amber"}`}
      title={
        version.origin === "legacy-snapshot"
          ? "Original task contract from the pinned pre-revision snapshot"
          : undefined
      }
    >
      {version.status === "superseded"
        ? `Superseded v${version.version}`
        : version.status === "unknown"
          ? `Unresolved task revision${version.version ? " v" + version.version : ""}`
          : `Task v${version.version}`}
    </span>
  );
}

export function BenchmarkVersionScope({
  exclude,
  onChange,
  summary,
}: {
  exclude: boolean;
  onChange: (exclude: boolean) => void;
  summary: ReturnType<typeof projectBenchmarkVersions>["summary"];
}) {
  const kept =
    summary.retainedHistorical.count + summary.retainedProvisional.count;
  const removed = summary.total.count - kept;
  const graded =
    summary.retainedHistorical.passed +
    summary.retainedHistorical.failed +
    summary.retainedProvisional.passed +
    summary.retainedProvisional.failed;
  const passed =
    summary.retainedHistorical.passed + summary.retainedProvisional.passed;
  return (
    <section
      className="panel notice-purple"
      aria-labelledby="benchmark-version-scope-title"
    >
      <h2 id="benchmark-version-scope-title">Benchmark revision scope</h2>
      <label>
        <input
          type="checkbox"
          checked={exclude}
          onChange={(e) => onChange(e.currentTarget.checked)}
          aria-describedby="benchmark-version-scope-description"
        />{" "}
        Exclude superseded benchmark versions
      </label>
      <p id="benchmark-version-scope-description">
        Nine benchmark contracts were revised to v2.0.0. Original results remain
        recorded, not rescored. This switch excludes old revisions and
        unresolved revisions of those nine tasks from analytics. Evidence and
        the full snapshot export always retain all records.
      </p>
      <p role="status" aria-live="polite">
        {exclude
          ? "Superseded revisions excluded"
          : "Historical revisions included"}{" "}
        · {kept.toLocaleString()} of {summary.total.count.toLocaleString()}{" "}
        records in scope · {removed.toLocaleString()} excluded ·{" "}
        {summary.retainedHistorical.count.toLocaleString()} historical analysis
        records ({summary.retainedHistorical.priced.toLocaleString()} priced
        estimates) · {summary.retainedProvisional.count.toLocaleString()}{" "}
        provisional campaign observations (not priced)
        {graded > 0
          ? ` · Recorded outcomes: ${passed}/${graded} graded passes (${((100 * passed) / graded).toFixed(2)}%)`
          : " · No graded outcomes"}
        . This is a task-selection sensitivity, not an improvement or new
        evaluation.
      </p>
      {summary.scopedProjection && (
        <p>
          Selected-version matched cost totals and run-based analyses are
          recalculated. Full-snapshot headline metrics without a scoped
          derivation, alternate-model rate-card projections, quality rubrics and
          operational aggregates are withheld while filtered; use the original
          scope to view them.
        </p>
      )}
      {summary.partlyRetainedSeries > 0 && (
        <p>
          {summary.partlyRetainedSeries} precomputed mixed or partial task/model
          series withheld; remaining individual records are still available in
          run-based analyses and evidence.
        </p>
      )}
      <details>
        <summary>
          Revised task versions ({REVISED_BENCHMARKS.length}) and affected
          records
        </summary>
        <ul>
          {REVISED_BENCHMARKS.map((id) => (
            <li key={id}>
              {id} · latest v2.0.0 ·{" "}
              {summary.details
                .filter((d) => d.task === id)
                .map((d) => `${d.version}: ${d.count} records`)
                .join(", ") || "No superseded or unresolved records"}
            </li>
          ))}
        </ul>
      </details>
    </section>
  );
}
