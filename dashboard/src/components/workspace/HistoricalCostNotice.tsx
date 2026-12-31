import { useState } from "react";
import type { HistoricalCostReview, RunRecord } from "../../types";
import { benchmarkVersion } from "../../lib/benchmarkVersions";
import { BenchmarkVersionBadge } from "./BenchmarkVersionScope";

export function HistoricalCostNotice({
  review,
  observations,
}: {
  review: HistoricalCostReview;
  observations: RunRecord[];
}) {
  const [open, setOpen] = useState(false);
  const passed = observations.filter(
    (r) => r.verification_status === "passed"
  ).length;
  const provisionalAmount = observations.reduce(
    (sum, run) => sum + (run.provisional_cost?.cost_usd ?? 0),
    0
  );
  return (
    <section className="panel notice-amber" aria-labelledby="cost-review-title">
      <h2 id="cost-review-title">Historical estimates under review</h2>
      <p>
        {review.record_count.toLocaleString()} recorded attempts; charts and
        historical comparisons start from the earlier{" "}
        {review.historical_record_count.toLocaleString()} December 25 records
        before any benchmark revision filter. These older estimates have not
        been independently reconciled under the current receipt rules.
      </p>
      <p>
        The {observations.length} added attempts have {passed} recorded
        evaluator passes and {observations.length - passed} failures. Their
        archived numerical cost estimates total ${provisionalAmount.toFixed(2)},
        but terminal model identity and accounting remain unverified; these
        amounts are not settled or comparison-eligible spend.{" "}
        {review.manifest_hash_linked_count} have exact manifest evidence hashes;{" "}
        {review.manifest_unreconciled_count} still need source reconciliation.
        See Campaign comparison in Analytics for observed pass outcomes, and
        export for all records.
      </p>
      <details onToggle={(event) => setOpen(event.currentTarget.open)}>
        <summary>
          Inspect all {observations.length} provisional observations
        </summary>
        {open && (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Campaign / task</th>
                  <th scope="col">Model / arm</th>
                  <th scope="col">Recorded outcome</th>
                  <th scope="col">Archived estimate (not verified)</th>
                </tr>
              </thead>
              <tbody>
                {observations.map((r) => (
                  <tr key={r.id}>
                    <td>{r.id}</td>
                    <td>
                      {r.manifest_id} / {r.task_id}{" "}
                      <BenchmarkVersionBadge
                        version={benchmarkVersion(r, true)}
                      />
                    </td>
                    <td>
                      {r.model} / {r.arm}
                    </td>
                    <td>{r.verification_status}</td>
                    <td>
                      {r.provisional_cost
                        ? "$" + r.provisional_cost.cost_usd.toFixed(6)
                        : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </details>
    </section>
  );
}
