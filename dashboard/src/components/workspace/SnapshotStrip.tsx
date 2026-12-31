import { memo } from "react";
import type { RunRecord } from "../../types";
import { formatPercent } from "../../lib/formatters";

export const SnapshotStrip = memo(function SnapshotStrip({
  runs,
  total,
  tasks,
  models,
  priced,
}: {
  runs: RunRecord[];
  total: number;
  tasks: number;
  models: number;
  priced: number;
}) {
  const dates = new Map<string, number>();
  const benchmarkIds = new Set<string>();
  for (const run of runs) {
    const day = run.timestamp?.slice(0, 10);
    if (day) dates.set(day, (dates.get(day) ?? 0) + 1);
    if (run.task_id?.startsWith("BENCH-")) benchmarkIds.add(run.task_id);
  }
  const days = [...dates].sort(([a], [b]) => a.localeCompare(b)).slice(-12);
  const peak = Math.max(1, ...days.map(([, n]) => n));
  return (
    <ul
      className="snapshot-scope snapshot-strip"
      aria-label="Snapshot coverage"
    >
      <li>
        <strong>{total.toLocaleString("en-US")}</strong> runs
        {days.length > 1 && (
          <>
            <svg
              className="run-spark"
              viewBox="0 0 100 36"
              role="img"
              aria-label="Run count by active date"
            >
              {days.map(([date, n], i) => (
                <rect
                  key={date}
                  x={(i * 100) / days.length}
                  y={35 - (n / peak) * 33}
                  width={76 / days.length}
                  height={Math.max(1, (n / peak) * 33)}
                  rx="1.5"
                  fill="currentColor"
                >
                  <title>
                    {date} · {n} runs
                  </title>
                </rect>
              ))}
            </svg>
            <small>Last {days.length} active dates</small>
          </>
        )}
      </li>
      <li>
        <strong>{tasks}</strong> tasks
        <small>{benchmarkIds.size} benchmark suites</small>
      </li>
      <li>
        <strong>{models}</strong> models<small>Excluding archived runs</small>
      </li>
      <li>
        <strong>{priced.toLocaleString("en-US")}</strong> priced runs
        <small>
          {total
            ? formatPercent((100 * priced) / total) + " of the snapshot"
            : "No runs recorded"}
        </small>
      </li>
    </ul>
  );
});
