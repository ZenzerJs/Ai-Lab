const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { buildSync } = require("esbuild");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

for (const extension of [".ts", ".tsx"]) {
  require.extensions[extension] = (module, filename) => {
    const { outputFiles } = buildSync({
      entryPoints: [filename],
      bundle: true,
      write: false,
      platform: "node",
      format: "cjs",
      jsx: "automatic",
      define: { "import.meta.env.BASE_URL": JSON.stringify("/Ai-Lab/") },
      external: ["react", "react-dom", "react/jsx-runtime"],
    });
    module._compile(outputFiles[0].text, `${filename}.cjs`);
  };
}

const {
  autoV3ExpectedArm,
  evaluateAutoV3Router,
  filterRunsBySuite,
  matchesBenchmarkSuite,
  resolveHeadToHeadPresets,
} = require("../src/lib/suites.ts");
const {
  buildRunDerivedSupplement,
  resolveLineageModels,
} = require("../src/lib/lineage.ts");
const { experimentNames } = require("../src/lib/workspace.ts");
const { hydrateDashboardPayload } = require("../src/lib/hydrate.ts");
const {
  SuiteToolbar,
} = require("../src/components/workspace/SuiteToolbar.tsx");
const {
  WorkflowComparison,
} = require("../src/components/workspace/WorkflowComparison.tsx");
const IterationLineage =
  require("../src/components/workspace/IterationLineage.tsx").default;
const AdaptiveICM =
  require("../src/components/workspace/AdaptiveICM.tsx").default;

const snapshot = hydrateDashboardPayload(
  JSON.parse(
    fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
  )
);
const { annotateBenchmarkRun } = require("../src/lib/benchmarkVersions.ts");
snapshot.runs = snapshot.runs.map((r) => annotateBenchmarkRun(r, true));

test("benchmark suite matchers and filterRunsBySuite slice Core-21, Hard 21-34, and Large 35-40 cleanly", () => {
  assert.equal(matchesBenchmarkSuite("BENCH-007", "core_21"), true);
  assert.equal(matchesBenchmarkSuite("BENCH-001", "core_21"), false);
  assert.equal(matchesBenchmarkSuite("BENCH-021", "hard_multi"), true);
  assert.equal(matchesBenchmarkSuite("BENCH-034", "hard_multi"), true);
  assert.equal(matchesBenchmarkSuite("BENCH-035", "hard_multi"), false);
  assert.equal(matchesBenchmarkSuite("BENCH-035", "large_staged"), true);
  assert.equal(matchesBenchmarkSuite("BENCH-040", "large_staged"), true);
  assert.equal(matchesBenchmarkSuite("EXP-001", "all"), true);
  assert.equal(matchesBenchmarkSuite("EXP-001", "large_staged"), false);

  const large = filterRunsBySuite(snapshot.runs, "large_staged");
  assert.ok(large.length > 0);
  assert.ok(
    large.every((r) => {
      const n = Number.parseInt(r.task_id.replace("BENCH-", ""), 10);
      return n >= 35 && n <= 40;
    })
  );
  assert.equal(
    filterRunsBySuite(snapshot.runs, "all").length,
    snapshot.runs.length
  );
});

test("autoV3ExpectedArm matches complexity_router.py tiers and evaluateAutoV3Router obeys REP-06", () => {
  assert.equal(autoV3ExpectedArm("BENCH-001"), "icm_lite");
  assert.equal(autoV3ExpectedArm("BENCH-034"), "icm_lite");
  assert.equal(autoV3ExpectedArm("BENCH-035"), "icm_v3");
  assert.equal(autoV3ExpectedArm("BENCH-037"), "icm_v3");
  assert.equal(autoV3ExpectedArm("BENCH-038"), "icm_staged");
  assert.equal(autoV3ExpectedArm("BENCH-040"), "icm_staged");
  assert.equal(autoV3ExpectedArm("CUSTOM-TASK"), "icm_v3");

  const evalResult = evaluateAutoV3Router(snapshot.runs);
  assert.ok(evalResult.matchedSeries > 0);
  assert.ok(evalResult.pricedSeries > 0);
  assert.ok(evalResult.tierSeriesCounts.icm_lite > 0);
  assert.ok(evalResult.tierSeriesCounts.icm_v3 > 0);
  assert.ok(evalResult.tierSeriesCounts.icm_staged > 0);
  assert.ok(evalResult.strategies.auto_v3.costPerPass > 0);
  assert.ok(evalResult.strategies.baseline.costPerPass > 0);

  // REP-06: zero priced passes must yield null costPerPass, never $0.00
  const zeroPass = evaluateAutoV3Router([
    {
      task_id: "BENCH-035",
      task_version: "1.0.0",
      model: "m",
      arm: "baseline",
      source_kind: "live",
      cost_usd: 0.5,
      cost_status: "usage_estimate",
      verification_status: "failed",
    },
    {
      task_id: "BENCH-035",
      task_version: "1.0.0",
      model: "m",
      arm: "icm_v3",
      source_kind: "live",
      cost_usd: 0.4,
      cost_status: "usage_estimate",
      verification_status: "failed",
    },
  ]);
  assert.equal(zeroPass.matchedSeries, 1);
  assert.equal(zeroPass.strategies.baseline.costPerPass, null);
  assert.equal(zeroPass.strategies.auto_v3.costPerPass, null);
  assert.equal(zeroPass.autoCostPerPassDeltaPct, null);
});

test("resolveHeadToHeadPresets resolves cross-harness and cross-provider comparisons from live snapshot", () => {
  const groups = buildRunDerivedSupplement(snapshot.runs);
  // Exercise preset resolution on the complete observational cohort, not the
  // intentionally historical server lineage aggregate. Costs remain null on
  // provisional observations; this does not enable them in the App analytics.
  const cohorts = resolveLineageModels(
    { ...snapshot, iteration_lineage: undefined },
    groups
  );
  const presets = resolveHeadToHeadPresets(cohorts, groups);

  const neonHarness = presets.find((p) => p.id === "neon-harness");
  assert.ok(neonHarness, "Expected neon-harness preset");
  assert.equal(neonHarness.sharedTasks, 21);

  const neonVsSonnet = presets.find((p) => p.id === "neon-vs-sonnet");
  assert.ok(neonVsSonnet, "Expected neon-vs-sonnet preset");
  assert.equal(neonVsSonnet.sharedTasks, 6);

  assert.deepEqual(resolveHeadToHeadPresets([], new Map()), []);
});

test("SuiteToolbar, WorkflowComparison, IterationLineage, and AdaptiveICM render upgraded UX and titles", () => {
  assert.equal(
    experimentNames["BENCH-040"],
    "Modular analytics & query pipeline"
  );
  assert.equal(experimentNames["BENCH-009"], "Token-bucket rate limiter");

  const toolbarHtml = renderToStaticMarkup(
    React.createElement(SuiteToolbar, {
      value: "large_staged",
      onChange: () => {},
      counts: { all: 47, core_21: 21, hard_multi: 14, large_staged: 6 },
    })
  );
  assert.match(toolbarHtml, /role="toolbar"/);
  assert.match(toolbarHtml, /focusgroup="toolbar wrap"/);
  assert.match(toolbarHtml, /aria-pressed="true"/);
  assert.match(toolbarHtml, /Large multi-stage \(35–40\)/);

  const wfHtml = renderToStaticMarkup(
    React.createElement(WorkflowComparison, { runs: snapshot.runs })
  );
  assert.match(wfHtml, /role="toolbar"/);
  assert.equal(wfHtml.match(/<option /g).length, 5);

  const lineageHtml = renderToStaticMarkup(
    React.createElement(IterationLineage, {
      data: { ...snapshot, iteration_lineage: undefined },
      explore: true,
    })
  );
  const { splitReviewedCostPayload } = require("../src/lib/costReview.ts");
  const historicalHtml = renderToStaticMarkup(
    React.createElement(IterationLineage, {
      data: splitReviewedCostPayload(snapshot).comparison,
      explore: true,
    })
  );
  assert.doesNotMatch(historicalHtml, /Neon High vs Neon CLI/);
  assert.doesNotMatch(historicalHtml, /Neon High vs Sonnet 5\.5/);
  assert.match(lineageHtml, /Neon High vs Neon CLI/);
  assert.match(lineageHtml, /Neon High vs Sonnet 5\.5/);
  assert.match(
    lineageHtml,
    /<strong>gemini-4-neon<\/strong>/,
    "Default Pareto cohort should focus flagship gemini-4-neon"
  );
  assert.match(
    lineageHtml,
    /<button type="button" aria-pressed="true">Cost \/ Verified Pass \(USD\)<\/button>/
  );

  const adaptiveHtml = renderToStaticMarkup(
    React.createElement(AdaptiveICM, { data: snapshot })
  );
  assert.match(adaptiveHtml, /Deterministic auto-v3 router proof/);
  assert.match(adaptiveHtml, /Always Baseline/);
  assert.match(adaptiveHtml, /Auto-v3 Router/);
  assert.match(adaptiveHtml, /Always ICM v3/);
  assert.match(adaptiveHtml, /adaptive-tier-metrics/);
});
