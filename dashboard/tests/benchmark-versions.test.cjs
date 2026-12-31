const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { buildSync } = require("esbuild");
const { createHash } = require("node:crypto");

function load(name) {
  const { outputFiles } = buildSync({
    entryPoints: [require.resolve("../src/lib/" + name + ".ts")],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    define: { "import.meta.env.BASE_URL": JSON.stringify("/Ai-Lab/") },
  });
  const m = new module.constructor();
  m._compile(outputFiles[0].text, name + ".cjs");
  return m.exports;
}
const {
  benchmarkVersion,
  REVISED_BENCHMARKS,
  excludeRevisedRun,
  taskRevisionKey,
  versionedSeriesKey,
} = load("benchmarkVersions");
const { projectBenchmarkVersions } = load("benchmarkVersionProjection");
const { hydrateDashboardPayload, compactDashboardPayload } = load("hydrate");
const { splitReviewedCostPayload } = load("costReview");
const { suitePairsDetailed, computeIdealZoneMetrics, isPricedRun } =
  load("analytics");
const { suiteBootstrapPairs } = load("workspace");
const { groupCampaigns, overlap, campaignStats, defaultPair } =
  load("campaignComparison");
const { matchedHeadlinePairScope } = load("headlineScope");
const bytes = fs.readFileSync(path.join(__dirname, "../public/data.json"));
const raw = JSON.parse(bytes);
const hydrated = hydrateDashboardPayload(raw);
const { comparison, observations } = splitReviewedCostPayload(hydrated);
function sha(value) {
  return createHash("sha256").update(value).digest("hex");
}

test("the nine revised task IDs match installed 2.0.0 task metadata, no contract_version confusion", () => {
  const dir = path.join(__dirname, "../../benchmarks");
  const installed = fs
    .readdirSync(dir)
    .filter((id) => {
      const p = path.join(dir, id, "task.json");
      return (
        fs.existsSync(p) &&
        JSON.parse(fs.readFileSync(p, "utf8")).task_version === "2.0.0"
      );
    })
    .sort();
  assert.deepEqual([...REVISED_BENCHMARKS], installed);
  for (const id of installed) {
    const r = {
      task_id: id,
      contract_version: "icm_v3",
      notes: "legacy arbitrary text",
    };
    assert.deepEqual(benchmarkVersion(r, true), {
      version: "1.0.0",
      status: "superseded",
      origin: "legacy-snapshot",
    });
    assert.equal(benchmarkVersion(r).status, "unknown");
    assert.equal(
      benchmarkVersion({ ...r, notes: '{"task_version":"2.0.0"}' }).status,
      "current"
    );
    assert.equal(
      benchmarkVersion({ ...r, task_version: "1" }, true).version,
      "1.0.0"
    );
    assert.equal(
      benchmarkVersion(
        { ...r, task_version: "2.0.0", notes: '{"task_version":"1.0.0"}' },
        true
      ).status,
      "unknown"
    );
    assert.equal(
      benchmarkVersion({ ...r, task_version: "bad" }, true).status,
      "unknown"
    );
  }
  assert.equal(
    excludeRevisedRun({ task_id: "BENCH-001", task_version: "1.0.0" }),
    false
  );
  for (const version of ["2.1.0", "3.0.0", "99.0.0"]) {
    const run = { task_id: "BENCH-024", task_version: version };
    assert.equal(benchmarkVersion(run).status, "unknown");
    assert.equal(excludeRevisedRun(run), true);
  }
  assert.notEqual(
    taskRevisionKey({ task_id: "BENCH-001" }),
    taskRevisionKey({ task_id: "BENCH-001", task_version: "1.0.0" })
  );
  assert.equal(
    benchmarkVersion({ task_id: "BENCH-001" }, true).origin,
    "legacy-snapshot"
  );
});

test("actual pinned filter derives exact denominators, preserves cost guard, task and timeline scope, and restores default", () => {
  const original = JSON.stringify(hydrated);
  const included = projectBenchmarkVersions(
    comparison,
    observations,
    false,
    true
  );
  const filtered = projectBenchmarkVersions(
    comparison,
    observations,
    true,
    true
  );
  const restored = projectBenchmarkVersions(
    comparison,
    observations,
    false,
    true
  );
  assert.deepEqual(restored, included);
  assert.equal(JSON.stringify(hydrated), original);
  assert.equal(
    sha(bytes),
    "f578e51d2cbfdfb60fa9b1031e84565f09addfd1cc8e2e2a7f3fe76986e49775"
  );
  assert.equal(
    sha(JSON.stringify(compactDashboardPayload(raw))),
    "dfd2ca225d6bbbf5eabd762b3549b7b28b324e6fd700cdb0e1dacf8007a17432"
  );
  assert.deepEqual(included.summary.total, {
    count: 1602,
    passed: 1207,
    failed: 351,
    priced: 757,
  });
  assert.deepEqual(filtered.summary.excluded, {
    count: 327,
    passed: 100,
    failed: 220,
    priced: 122,
  });
  assert.deepEqual(filtered.summary.retainedHistorical, {
    count: 1106,
    passed: 948,
    failed: 121,
    priced: 635,
  });
  assert.deepEqual(filtered.summary.retainedProvisional, {
    count: 169,
    passed: 159,
    failed: 10,
    priced: 0,
  });
  assert.equal(included.data.runs.length, 1381);
  assert.ok(
    included.data.runs
      .filter((r) => r.task_id.startsWith("BENCH-"))
      .every(
        (r) =>
          r.task_version === "1.0.0" &&
          r.task_version_origin === "legacy-snapshot"
      )
  );
  assert.equal(included.observations.length, 221);
  assert.equal(filtered.data.runs.length, 1106);
  assert.equal(filtered.observations.length, 169);
  assert.deepEqual(included.data.cumulative, comparison.cumulative);
  assert.deepEqual(included.data.headline, comparison.headline);
  const versions = new Set(REVISED_BENCHMARKS);
  assert.ok(filtered.data.runs.every((r) => !versions.has(r.task_id)));
  assert.ok(filtered.data.tasks.every((t) => !versions.has(t.task_id)));
  assert.ok(filtered.data.timeline.every((t) => !versions.has(t.task_id)));
  assert.ok(
    filtered.observations.every(
      (r) => !versions.has(r.task_id) && r.cost_usd === null && !isPricedRun(r)
    )
  );
  const pair = matchedHeadlinePairScope(filtered.data.tasks);
  assert.ok(pair.reconstructable && pair.pairs < 149);
  assert.equal(
    filtered.data.cumulative.total_baseline_cost_usd,
    pair.baselineUsd
  );
  assert.equal(filtered.data.cumulative.total_icm_cost_usd, pair.governedUsd);
  assert.equal(filtered.data.headline.scope.total_run_count, 1106);
  assert.equal(filtered.data.headline.scope.priced_run_count, 635);
  assert.equal(
    filtered.data.headline.scope.paired_priced_task_count,
    pair.series
  );
  assert.ok(filtered.data.headline.stats.length === 1);
  assert.ok(filtered.data.timeline.every((r, i) => r.step === i + 1));
  const endpoint = filtered.data.timeline.at(-1);
  assert.ok(
    Math.abs(
      endpoint.cumulative_savings_usd -
        filtered.data.timeline.reduce((s, r) => s + r.delta_saved_usd, 0)
    ) < 1e-9
  );
  assert.deepEqual(filtered.data.cascade, []);
  assert.equal(filtered.data.operational, undefined);
  assert.equal(filtered.data.quality_rubric, null);
  assert.equal(filtered.data.iteration_lineage.has_data, false);
  assert.equal(filtered.summary.partlyRetainedSeries, 0);
  assert.equal(
    groupCampaigns(filtered.observations).campaigns.reduce(
      (s, g) => s + campaignStats(g, null).count,
      0
    ),
    169
  );
  assert.ok(
    groupCampaigns(filtered.observations).campaigns.every(
      (g) => campaignStats(g, null).total === null
    )
  );
  console.log(
    "Scoped pairs:",
    pair.pairs,
    "series:",
    pair.series,
    "baseline:",
    pair.baselineUsd,
    "governed:",
    pair.governedUsd,
    "timeline:",
    filtered.data.timeline.length
  );
});

test("explicit v2 remains, unknown is never inferred as current, contaminated precomputed series withheld", () => {
  const common = {
    task_id: "BENCH-024",
    model: "m",
    source_kind: "live",
    verification_status: "passed",
    cost_usd: 1,
    run_index: 1,
    execution_status: "completed",
    is_comparison_eligible: true,
  };
  const old = { ...common, id: 1, arm: "baseline", task_version: "1" };
  const fresh = {
    ...common,
    id: 2,
    arm: "icm_v3",
    notes: '{"task_version":"2.0.0"}',
  };
  const unknown = { ...common, id: 3, arm: "baseline", notes: "" };
  const task = {
    task_id: "BENCH-024",
    model: "m",
    has_measured_data: true,
    governed_arm: "icm_v3",
    savings: {},
    arms: { baseline: { runs: [old] }, icm_v3: { runs: [fresh] } },
    excluded_runs: [unknown],
  };
  const payload = {
    ...comparison,
    runs: [old, fresh, unknown],
    tasks: [task],
    timeline: [],
    cost_review: undefined,
  };
  const all = projectBenchmarkVersions(payload, [], false, false);
  const filtered = projectBenchmarkVersions(payload, [], true, false);
  assert.equal(all.data.tasks.length, 0);
  assert.equal(filtered.data.tasks.length, 0);
  assert.equal(filtered.summary.partlyRetainedSeries, 1);
  assert.deepEqual(
    filtered.data.runs.map((r) => r.id),
    [2]
  );
  assert.equal(filtered.data.runs[0].task_version, "2.0.0");
  assert.equal(filtered.data.headline, null);
  assert.equal(filtered.data.cumulative.total_baseline_cost_usd, null);
  assert.equal(filtered.data.cumulative.scheduled_count, 1);
  assert.equal(suitePairsDetailed(task, "icm_v3").pairs.length, 0);
  assert.equal(suiteBootstrapPairs(task, "icm_v3").length, 0);
  assert.equal(computeIdealZoneMetrics([old, fresh]).icm_v3.matchedSeries, 0);
  const gs = groupCampaigns([
    { ...old, manifest_id: "a" },
    { ...fresh, manifest_id: "b" },
  ]).campaigns;
  assert.equal(overlap(gs[0], gs[1]).length, 0);
  assert.notEqual(taskRevisionKey(old), taskRevisionKey(fresh));
  const zero = projectBenchmarkVersions(
    { ...payload, runs: [old], tasks: [] },
    [],
    true,
    false
  );
  assert.equal(zero.data.runs.length, 0);
  assert.equal(zero.data.cumulative.total_baseline_cost_usd, null);
  assert.equal(zero.data.has_data, false);
  assert.deepEqual(defaultPair([]), ["", ""]);
});

test("unknown benchmark revisions cannot match each other or enter stale precomputed comparisons", () => {
  const b = {
    id: 1001,
    task_id: "BENCH-024",
    model: "m",
    arm: "baseline",
    run_index: 1,
    cost_usd: 1,
    source_kind: "live",
    evidence_status: "verified",
    verification_status: "passed",
  };
  const g = { ...b, id: 1002, arm: "icm_v3" };
  const t = {
    task_id: b.task_id,
    model: b.model,
    has_measured_data: true,
    governed_arm: "icm_v3",
    savings: {},
    arms: { baseline: { runs: [b] }, icm_v3: { runs: [g] } },
  };
  assert.equal(suitePairsDetailed(t, "icm_v3").pairs.length, 0);
  assert.equal(suiteBootstrapPairs(t, "icm_v3").length, 0);
  assert.equal(computeIdealZoneMetrics([b, g]).icm_v3.matchedSeries, 0);
  assert.equal(matchedHeadlinePairScope([t]).reconstructable, false);
  const gs = groupCampaigns([
    { ...b, manifest_id: "a" },
    { ...g, manifest_id: "b" },
  ]).campaigns;
  assert.equal(overlap(gs[0], gs[1]).length, 0);
  const old = { ...b, task_version: "1.0.0" };
  const current = { ...g, task_version: "2.0.0" };
  const oldT = {
    ...t,
    arms: { baseline: { runs: [old] } },
    has_measured_data: false,
  };
  const currentT = {
    ...t,
    arms: { icm_v3: { runs: [current] } },
    has_measured_data: false,
  };
  const mixed = projectBenchmarkVersions(
    { ...comparison, runs: [old, current], tasks: [oldT, currentT] },
    [],
    false,
    false
  );
  assert.equal(mixed.summary.scopedProjection, true);
  assert.equal(mixed.data.tasks.length, 2);
  assert.notEqual(
    versionedSeriesKey(oldT, "m"),
    versionedSeriesKey(currentT, "m")
  );
  assert.deepEqual(mixed.data.cascade, []);
  assert.equal(mixed.data.iteration_lineage.has_data, false);
  assert.equal(mixed.data.headline, null);
  const stale = projectBenchmarkVersions(
    {
      ...comparison,
      runs: [current],
      tasks: [{ ...t, arms: { icm_v3: { runs: [g] } } }],
    },
    [],
    true,
    false
  );
  assert.equal(stale.data.tasks.length, 0);
});
test("revision scope renders an accessible controlled checkbox, explicit provenance and both selected counts", () => {
  const React = require("react");
  const { renderToStaticMarkup } = require("react-dom/server");
  const { outputFiles } = buildSync({
    entryPoints: [
      require.resolve("../src/components/workspace/BenchmarkVersionScope.tsx"),
    ],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    jsx: "automatic",
    external: ["react", "react-dom", "react/jsx-runtime"],
  });
  const m = new module.constructor();
  m.paths = module.paths;
  m._compile(outputFiles[0].text, "benchmark-scope.cjs");
  const { BenchmarkVersionScope, BenchmarkVersionBadge } = m.exports;
  for (const exclude of [false, true]) {
    const { summary } = projectBenchmarkVersions(
      comparison,
      observations,
      exclude,
      true
    );
    const html = renderToStaticMarkup(
      React.createElement(BenchmarkVersionScope, {
        summary,
        exclude,
        onChange: () => {},
      })
    );
    assert.match(html, /type="checkbox"/);
    assert.match(
      html,
      /aria-describedby="benchmark-version-scope-description"/
    );
    assert.match(html, /aria-live="polite"/);
    assert.match(html, /Exclude superseded benchmark versions/);
    assert.match(
      html,
      exclude
        ? /1,275 of 1,602 records in scope/
        : /1,602 of 1,602 records in scope/
    );
    assert.equal(/checked=""/.test(html), exclude);
  }
  const badge = renderToStaticMarkup(
    React.createElement(BenchmarkVersionBadge, {
      version: benchmarkVersion({ task_id: "BENCH-024" }, true),
    })
  );
  assert.match(badge, /Superseded v1.0.0/);
  assert.match(
    badge,
    /Original task contract from the pinned pre-revision snapshot/
  );
});
