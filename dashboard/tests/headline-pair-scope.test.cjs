const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { buildSync } = require("esbuild");

for (const extension of [".ts"]) {
  require.extensions[extension] = (module, filename) => {
    const { outputFiles } = buildSync({
      entryPoints: [filename],
      bundle: true,
      write: false,
      platform: "node",
      format: "cjs",
      external: ["react", "react-dom", "react/jsx-runtime"],
    });
    module._compile(outputFiles[0].text, `${filename}.cjs`);
  };
}

const { matchedHeadlinePairScope } = require("../src/lib/headlineScope.ts");
const { hydrateDashboardPayload } = require("../src/lib/hydrate.ts");
const { splitReviewedCostPayload } = require("../src/lib/costReview.ts");
const rawSnapshot = hydrateDashboardPayload(
  JSON.parse(
    fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
  )
);
const {
  projectBenchmarkVersions,
} = require("../src/lib/benchmarkVersionProjection.ts");
const reviewed = splitReviewedCostPayload(rawSnapshot);
const snapshot = projectBenchmarkVersions(
  reviewed.comparison,
  reviewed.observations,
  false,
  true
).data;

test("headline scope reconstructs selected pairs rather than all priced records", () => {
  const scope = matchedHeadlinePairScope(snapshot.tasks);
  assert.equal(scope.reconstructable, true);
  assert.equal(scope.series, snapshot.headline.scope.paired_priced_task_count);
  assert.ok(
    Math.abs(scope.baselineUsd - snapshot.cumulative.total_baseline_cost_usd) <
      1e-6
  );
  assert.ok(
    Math.abs(scope.governedUsd - snapshot.cumulative.total_icm_cost_usd) < 1e-6
  );
  assert.ok(scope.jointlyPassing <= scope.pairs);
  // Exact regression for the frozen Dec 25 export, not later snapshots.
  if (snapshot.generated_at === "2026-12-25T22:36:49.353063+00:00") {
    assert.equal(snapshot.runs.length, 1381);
    assert.equal(snapshot.headline.scope.priced_run_count, 757);
    assert.equal(scope.pairs, 149);
    assert.equal(scope.pairs * 2, 298);
    assert.equal(scope.jointlyPassing, 149);
    assert.equal(scope.series, 80);
    assert.equal(scope.distinctTasks, 37);
    assert.equal(scope.repeatedIndexRows, 9);
    assert.equal(scope.repeatedIndexSeries, 6);
    assert.deepEqual(scope.armCounts, { icm: 77, icm_v3: 71, icm_lite: 1 });
    assert.ok(Math.abs(scope.baselineUsd - 46.485566) < 1e-6);
    assert.ok(Math.abs(scope.governedUsd - 32.061517) < 1e-6);
    assert.equal(snapshot.timeline.length, 150);
    const endpoint = snapshot.timeline.at(-1).cumulative_savings_usd;
    assert.ok(Math.abs(endpoint - 14.516051) < 1e-6);
    assert.ok(
      Math.abs(scope.baselineUsd - scope.governedUsd - 14.424049) < 1e-6
    );
  }
});

test("headline scope follows the selected arm and distinguishes passing pairs from priced attempts", () => {
  const run = (run_index, cost_usd, verification_status = "passed") => ({
    run_index,
    cost_usd,
    verification_status,
  });
  const task = {
    task_id: "sample",
    has_measured_data: true,
    savings: {},
    governed_arm: "icm_v3",
    arms: {
      baseline: { runs: [run(1, 1), run(2, 2), run(3, 3), run(4, 4)] },
      icm_v3: { runs: [run(1, 0.5), run(2, 1.2, "failed"), run(3, null)] },
      icm_lite: { runs: [run(4, 0.1)] },
    },
  };
  const scope = matchedHeadlinePairScope([task]);
  assert.equal(scope.reconstructable, true);
  assert.equal(scope.pairs, 2);
  assert.equal(scope.jointlyPassing, 1);
  assert.equal(scope.series, 1);
  assert.equal(scope.distinctTasks, 1);
  assert.deepEqual(scope.armCounts, { icm_v3: 2 });
  assert.equal(scope.baselineUsd, 3);
  assert.equal(scope.governedUsd, 1.7);
});

test("headline scope fails closed on unknown or missing selections and duplicate series", () => {
  const run = { run_index: 1, cost_usd: 1, verification_status: "passed" };
  const task = {
    task_id: "sample",
    model: "sample-model",
    has_measured_data: true,
    savings: {},
    governed_arm: "icm",
    arms: {
      baseline: { runs: [run] },
      icm: { runs: [run] },
      custom: { runs: [run] },
    },
  };
  const unknown = matchedHeadlinePairScope([
    { ...task, governed_arm: "custom" },
  ]);
  const missing = matchedHeadlinePairScope([
    { ...task, governed_arm: undefined },
  ]);
  assert.equal(unknown.reconstructable, false);
  assert.equal(unknown.pairs, 0);
  assert.equal(missing.reconstructable, false);
  assert.equal(missing.pairs, 0);
  const duplicateIndex = matchedHeadlinePairScope([
    {
      ...task,
      arms: { ...task.arms, icm: { runs: [run, { ...run, cost_usd: 0.5 }] } },
    },
  ]);
  assert.equal(duplicateIndex.reconstructable, true);
  assert.equal(duplicateIndex.pairs, 1);
  assert.equal(duplicateIndex.repeatedIndexRows, 1);
  assert.equal(duplicateIndex.repeatedIndexSeries, 1);
  assert.equal(duplicateIndex.governedUsd, 0.5);
  const duplicateSeries = matchedHeadlinePairScope([task, task]);
  assert.equal(duplicateSeries.reconstructable, false);
  assert.equal(duplicateSeries.pairs, 1);
});
