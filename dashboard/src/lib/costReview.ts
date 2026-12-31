import type { DashboardPayload, RunRecord } from "../types";

const POLICY = "historical-cost-review-2026-12-31-v1";
export const REVIEWED_RAW_SHA =
  "f578e51d2cbfdfb60fa9b1031e84565f09addfd1cc8e2e2a7f3fe76986e49775";
export const REVIEWED_COMPACT_SHA =
  "dfd2ca225d6bbbf5eabd762b3549b7b28b324e6fd700cdb0e1dacf8007a17432";

export async function requireReviewedSnapshotBytes(bytes: ArrayBuffer) {
  const digest = await globalThis.crypto.subtle.digest("SHA-256", bytes);
  const hex = Array.from(new Uint8Array(digest), (b) =>
    b.toString(16).padStart(2, "0")
  ).join("");
  if (hex !== REVIEWED_RAW_SHA && hex !== REVIEWED_COMPACT_SHA) {
    throw new Error(
      "Cost review required: unexpected snapshot bytes; preserve the pinned review until source reconciliation."
    );
  }
}

const CAMPAIGNS: Record<string, number> = {
  cmp_20261228_215146_401: 31,
  cmp_20261228_215146_402: 47,
  cmp_20261228_215802_403: 48,
  cmp_20261228_221320_404: 24,
  cmp_20261229_072339_505: 36,
  cmp_20261229_184301_506: 24,
  cmp_20261229_185939_508: 11,
};
const SOURCE_SHA =
  "fb2f29278371f3f02b678de68b17066f530cbf11ef4a3fe852df0d4c47a0120d";
const HISTORICAL_SHA =
  "fc1416d47e2ff36c702c43b2c698b6ad80524f2f58120e386876c4459a4b0a75";

const quarantined = (run: RunRecord) =>
  Object.prototype.hasOwnProperty.call(CAMPAIGNS, run.manifest_id || "");

export function splitReviewedCostPayload(data: DashboardPayload) {
  const observations = data.runs.filter(quarantined);
  if (!data.cost_review && !observations.length) {
    return { comparison: data, observations };
  }

  // Fail closed if the source is accidentally regenerated or expanded before
  // the original receipt discrepancy is resolved.
  const stop = () => {
    throw new Error(
      "Cost review required: this snapshot does not match the pinned historical comparison and provisional campaign scope."
    );
  };
  const review = data.cost_review;
  if (
    !review ||
    review.policy !== POLICY ||
    review.source_sha256 !== SOURCE_SHA ||
    review.historical_comparison_sha256 !== HISTORICAL_SHA ||
    review.record_count !== 1602 ||
    review.historical_record_count !== 1381 ||
    review.provisional_record_count !== 221 ||
    data.runs.length !== 1602 ||
    observations.length !== 221 ||
    new Set(data.runs.map((r) => r.id)).size !== 1602 ||
    Object.keys(review.provisional_campaign_counts).length !==
      Object.keys(CAMPAIGNS).length ||
    Object.entries(CAMPAIGNS).some(
      ([id, count]) =>
        review.provisional_campaign_counts[id] !== count ||
        observations.filter((r) => r.manifest_id === id).length !== count
    ) ||
    observations.some(
      (r) =>
        r.cost_usd !== null ||
        r.cost_status !== "incomplete" ||
        r.reporting_category !== "historical" ||
        r.is_eligible !== false ||
        r.is_comparison_eligible !== false ||
        !r.provisional_cost ||
        !Number.isFinite(r.provisional_cost.cost_usd) ||
        r.provisional_cost.cost_usd <= 0 ||
        !r.exclusion_reasons?.includes("resolved_model_unverified") ||
        !r.exclusion_reasons?.includes("telemetry_conflict")
    )
  )
    stop();

  const historical = data.runs.filter((run) => !quarantined(run));
  const historicalIds = new Set(historical.map((r) => r.id));
  const referenced = data.tasks.flatMap((task) => [
    ...Object.values(task.arms).flatMap((arm) => arm?.runs || []),
    ...((task.excluded_runs || []) as RunRecord[]),
  ]);
  if (
    historical.length !== 1381 ||
    historical.some((r) => r.provisional_cost) ||
    data.cumulative.total_runs !== 326 ||
    data.headline?.scope?.total_run_count !== 1381 ||
    data.headline.scope.priced_run_count !== 757 ||
    referenced.some((run) => !historicalIds.has(run.id))
  )
    stop();
  return { comparison: { ...data, runs: historical }, observations };
}
