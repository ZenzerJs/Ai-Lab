const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { buildSync } = require("esbuild");

function load(name) {
  const { outputFiles } = buildSync({
    entryPoints: [require.resolve("../src/lib/" + name + ".ts")],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    define: { "import.meta.env.BASE_URL": JSON.stringify("/Ai-Lab/") },
  });
  const mod = new module.constructor();
  mod._compile(outputFiles[0].text, name + ".cjs");
  return mod.exports;
}
const {
  UI_UNUSED_RUN_FIELDS,
  hydrateDashboardPayload,
  compactDashboardPayload,
} = load("hydrate");
const { splitReviewedCostPayload, requireReviewedSnapshotBytes } =
  load("costReview");
const { groupCampaigns, campaignStats } = load("campaignComparison");
const { matchedHeadlinePairScope } = load("headlineScope");
const { isPricedRun } = load("analytics");
const raw = JSON.parse(
  fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
);
const hydrated = hydrateDashboardPayload(raw);

test("review preserves all 1602 records and prior scope; provisional records never enter historical analytics", () => {
  const { comparison, observations } = splitReviewedCostPayload(hydrated);
  assert.equal(hydrated.runs.length, 1602);
  assert.equal(comparison.runs.length, 1381);
  assert.equal(observations.length, 221);
  assert.equal(
    observations.filter((r) => r.verification_status === "passed").length,
    189
  );
  assert.ok(
    observations.every(
      (r) =>
        r.evidence_ref &&
        r.cost_usd === null &&
        r.is_eligible === false &&
        r.is_comparison_eligible === false &&
        !isPricedRun(r) &&
        Number.isFinite(r.provisional_cost.cost_usd)
    )
  );
  assert.ok(
    Math.abs(
      observations.reduce((sum, r) => sum + r.provisional_cost.cost_usd, 0) -
        115.600277
    ) < 1e-6
  );
  const { projectBenchmarkVersions } = load("benchmarkVersionProjection");
  const prior = matchedHeadlinePairScope(
    projectBenchmarkVersions(comparison, observations, false, true).data.tasks
  );
  assert.equal(prior.pairs, 149);
  assert.equal(prior.series, 80);
  assert.ok(Math.abs(prior.baselineUsd - 46.485566) < 1e-6);
  assert.ok(Math.abs(prior.governedUsd - 32.061517) < 1e-6);
  assert.equal(comparison.timeline.length, 150);
  assert.equal(comparison.runs.filter(isPricedRun).length, 757);
});

test("all provisional campaigns preserve observed outcomes while disallowing spend deltas", () => {
  const { observations } = splitReviewedCostPayload(hydrated);
  const { campaigns } = groupCampaigns(observations);
  assert.equal(campaigns.length, 7);
  for (const c of campaigns) {
    const stats = campaignStats(c, null);
    assert.equal(stats.priced, 0);
    assert.equal(stats.total, null);
    assert.equal(stats.mean, null);
    assert.equal(stats.provisionalCount, stats.count);
    assert.ok(stats.provisionalAmount > 0);
  }
});

test("build interning is lossless including provisional metadata; unknown or unguarded cohort fails closed", () => {
  const compact = compactDashboardPayload(raw);
  const restored = hydrateDashboardPayload(compact);
  const stripRun = (r) => {
    const copy = { ...r };
    for (const field of UI_UNUSED_RUN_FIELDS) delete copy[field];
    return copy;
  };
  const {
    campaign: _omittedCampaign,
    timeline: _omittedTimeline,
    ...restHydrated
  } = hydrated;
  void _omittedCampaign;
  void _omittedTimeline;
  const expectedRestored = {
    ...restHydrated,
    runs: hydrated.runs.map(stripRun),
    tasks: hydrated.tasks.map((task) => ({
      ...task,
      arms: Object.fromEntries(
        Object.entries(task.arms || {}).map(([armName, armStats]) => [
          armName,
          armStats
            ? { ...armStats, runs: (armStats.runs || []).map(stripRun) }
            : armStats,
        ])
      ),
      ...(Array.isArray(task.excluded_runs)
        ? { excluded_runs: task.excluded_runs.map(stripRun) }
        : {}),
    })),
  };
  assert.deepEqual(restored, expectedRestored);
  assert.equal(splitReviewedCostPayload(restored).observations.length, 221);
  assert.throws(
    () => splitReviewedCostPayload({ ...hydrated, cost_review: undefined }),
    /Cost review required/
  );
  const one = hydrated.runs.find((r) => r.provisional_cost);
  const replace = (update) =>
    hydrated.runs.map((r) => (r.id === one.id ? { ...r, ...update } : r));
  for (const update of [
    { cost_usd: one.provisional_cost.cost_usd },
    { cost_status: "usage_estimate" },
    { is_comparison_eligible: true },
    { manifest_id: "new-unreviewed-campaign" },
    { provisional_cost: undefined },
  ]) {
    assert.throws(
      () => splitReviewedCostPayload({ ...hydrated, runs: replace(update) }),
      /Cost review required/
    );
  }
  assert.throws(
    () =>
      splitReviewedCostPayload({
        ...hydrated,
        runs: [...hydrated.runs, { ...one, id: -1 }],
      }),
    /Cost review required/
  );
  assert.throws(
    () =>
      splitReviewedCostPayload({
        ...hydrated,
        tasks: [{ arms: { baseline: { runs: [one] } } }],
      }),
    /Cost review required/
  );
});

test("exact byte pins reject changed or replaced snapshot, even if metadata claims match", async () => {
  const bytes = fs.readFileSync(path.join(__dirname, "../public/data.json"));
  const arrayBuffer = (b) =>
    b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
  await requireReviewedSnapshotBytes(arrayBuffer(bytes));
  const compact = Buffer.from(JSON.stringify(compactDashboardPayload(raw)));
  await requireReviewedSnapshotBytes(arrayBuffer(compact));
  const oldRowChanged = structuredClone(raw);
  oldRowChanged.runs.find((r) => !r.provisional_cost).model = "replacement";
  await assert.rejects(
    () =>
      requireReviewedSnapshotBytes(
        arrayBuffer(Buffer.from(JSON.stringify(oldRowChanged)))
      ),
    /Cost review required/
  );
  await assert.rejects(
    () => requireReviewedSnapshotBytes(arrayBuffer(Buffer.from("{}"))),
    /Cost review required/
  );
});
