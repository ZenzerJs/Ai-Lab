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

const { hydrateDashboardPayload } = require("../src/lib/hydrate.ts");
const rawSnapshot = hydrateDashboardPayload(
  JSON.parse(
    fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
  )
);
const { splitReviewedCostPayload } = require("../src/lib/costReview.ts");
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

const {
  armNames,
  bootstrapPercentCI,
  finite,
  governedArm,
  selectGovernedArmName,
  suiteBootstrapCI,
  suiteBootstrapPairs,
} = require("../src/lib/workspace.ts");
const {
  attachBootstrapCI,
  isPricedRun,
  matchedArmComparison,
  pairedDiffStats,
  suitePairsDetailed,
} = require("../src/lib/analytics.ts");
const { deriveDataForModel } = require("../src/lib/recalculate.ts");
const ExperimentsMod = require("../src/components/workspace/Experiments.tsx");
const Experiments = ExperimentsMod.default;
const { computeSingleTaskArmMetrics, computeTaskArmMetrics } = ExperimentsMod;
const { Overview } = require("../src/components/workspace/Overview.tsx");
const Analytics = require("../src/components/workspace/Analytics.tsx").default;
const Simulator = require("../src/components/workspace/Simulator.tsx").default;
const Evidence = require("../src/components/workspace/Evidence.tsx").default;
const Workbench = require("../src/components/workspace/Workbench.tsx").default;
const AdaptiveICM =
  require("../src/components/workspace/AdaptiveICM.tsx").default;
const IterationLineage =
  require("../src/components/workspace/IterationLineage.tsx").default;

const REACT_MEMO_TYPE = Symbol.for("react.memo");

function referenceDeriveDataForModel(data, selectedModel) {
  if (
    !data ||
    !data.has_data ||
    !selectedModel ||
    selectedModel === "recorded"
  ) {
    return data;
  }
  const rate = data.pricing.find((p) => p.model === selectedModel);
  if (!rate) return data;

  const computeCost = (input, cache, output) =>
    (input * rate.input_usd_per_mtok +
      cache * rate.cache_read_usd_per_mtok +
      output * rate.output_usd_per_mtok) /
    1_000_000;

  const updatedRuns = data.runs.map((r) => {
    const isCostUnavailable =
      r.cost_status === "incomplete" ||
      r.cost_status === "unavailable" ||
      r.input_tokens === null ||
      r.output_tokens === null ||
      r.cost_usd === null;
    return {
      ...r,
      model: selectedModel,
      is_simulation: true,
      cost_usd: isCostUnavailable
        ? null
        : computeCost(r.input_tokens, r.cache_read_tokens, r.output_tokens),
      cost_status: isCostUnavailable ? r.cost_status : "simulation",
    };
  });

  const updatedTasks = data.tasks.map((t) => {
    const taskRuns = updatedRuns.filter((r) => r.task_id === t.task_id);
    const updateArm = (armRuns, prevArm) => {
      if (!prevArm || armRuns.length === 0) return prevArm;
      const qualifyingCosts = armRuns
        .filter((r) => r.is_comparison_eligible && r.cost_usd !== null)
        .map((r) => r.cost_usd);
      return {
        ...prevArm,
        model: selectedModel,
        mean_cost_usd:
          qualifyingCosts.length > 0
            ? qualifyingCosts.reduce((a, b) => a + b, 0) /
              qualifyingCosts.length
            : null,
        min_cost_usd:
          qualifyingCosts.length > 0 ? Math.min(...qualifyingCosts) : null,
        max_cost_usd:
          qualifyingCosts.length > 0 ? Math.max(...qualifyingCosts) : null,
        runs: armRuns,
      };
    };

    const updatedArms = {};
    for (const [armName, armStats] of Object.entries(t.arms)) {
      if (!armStats) continue;
      const armRuns = taskRuns.filter(
        (r) => r.arm.toLowerCase() === armName.toLowerCase()
      );
      updatedArms[armName] = updateArm(armRuns, armStats);
    }

    const baselineArm = updatedArms.baseline;
    const govArmName = selectGovernedArmName(updatedArms, t.governed_arm);
    const govArm = govArmName ? updatedArms[govArmName] : undefined;

    let newSavings = t.savings;
    if (
      baselineArm &&
      govArm &&
      baselineArm.mean_cost_usd !== null &&
      govArm.mean_cost_usd !== null
    ) {
      const costDiff = baselineArm.mean_cost_usd - govArm.mean_cost_usd;
      const costPct =
        baselineArm.mean_cost_usd > 0
          ? (costDiff / baselineArm.mean_cost_usd) * 100
          : null;
      const baseTokens = baselineArm.mean_total_tokens;
      const icmTokens = govArm.mean_total_tokens;
      const costPerMtokBase =
        baseTokens && baseTokens > 0
          ? (baselineArm.mean_cost_usd / baseTokens) * 1_000_000
          : null;
      const costPerMtokIcm =
        icmTokens && icmTokens > 0
          ? (govArm.mean_cost_usd / icmTokens) * 1_000_000
          : null;
      const savingsPerMtok =
        costPerMtokBase !== null && costPerMtokIcm !== null
          ? costPerMtokBase - costPerMtokIcm
          : null;
      newSavings = {
        ...t.savings,
        mean_savings_usd: costDiff,
        mean_savings_percent: costPct,
        cost_per_mtok_baseline: costPerMtokBase,
        cost_per_mtok_icm: costPerMtokIcm,
        savings_usd_per_mtok: savingsPerMtok,
        projected_savings_10m:
          savingsPerMtok !== null ? savingsPerMtok * 10 : null,
        projected_savings_100m:
          savingsPerMtok !== null ? savingsPerMtok * 100 : null,
      };
    }

    return {
      ...t,
      is_simulation: true,
      arms: { ...t.arms, ...updatedArms },
      savings: newSavings,
    };
  });

  let totalBaselineCost = 0;
  let totalIcmCost = 0;
  let totalBaselineTokens = 0;
  let totalIcmTokens = 0;
  let totalRunsCount = 0;
  const taskPairs = {};
  for (const r of updatedRuns) {
    if (!r.is_comparison_eligible || r.cost_usd === null) continue;
    const tid = r.task_id;
    const ridx = r.run_index;
    const arm = r.arm.toLowerCase();
    if (!taskPairs[tid]) taskPairs[tid] = {};
    if (!taskPairs[tid][ridx]) taskPairs[tid][ridx] = {};
    taskPairs[tid][ridx][arm] = r;
  }

  const updatedTimeline = [];
  let runningSaved = 0;
  let step = 1;
  let hasValidPairs = false;

  for (const tid of Object.keys(taskPairs).sort()) {
    const indexes = taskPairs[tid];
    for (const ridxStr of Object.keys(indexes).sort(
      (a, b) => Number(a) - Number(b)
    )) {
      const ridx = Number(ridxStr);
      const arms = indexes[ridx];
      const bRun = arms.baseline;
      const preferred = data.tasks.find(
        (task) => task.task_id === tid
      )?.governed_arm;
      const gArmName = selectGovernedArmName(arms, preferred);
      const gRun = gArmName ? arms[gArmName] : undefined;
      if (bRun && gRun && bRun.cost_usd !== null && gRun.cost_usd !== null) {
        hasValidPairs = true;
        const bCost = bRun.cost_usd;
        const iCost = gRun.cost_usd;
        const delta = bCost - iCost;
        runningSaved += delta;
        totalBaselineCost += bCost;
        totalIcmCost += iCost;
        totalBaselineTokens += bRun.total_tokens || 0;
        totalIcmTokens += gRun.total_tokens || 0;
        totalRunsCount += 2;
        updatedTimeline.push({
          step,
          label: `${tid} Run ${ridx}`,
          task_id: tid,
          run_index: ridx,
          governed_arm: gArmName,
          timestamp: gRun.timestamp,
          baseline_cost_usd: bCost,
          icm_cost_usd: iCost,
          delta_saved_usd: delta,
          cumulative_savings_usd: runningSaved,
        });
        step++;
      }
    }
  }

  const measuredSavings = hasValidPairs
    ? totalBaselineCost - totalIcmCost
    : null;
  const savingsPct =
    hasValidPairs && totalBaselineCost > 0
      ? (measuredSavings / totalBaselineCost) * 100
      : null;
  const costPerMtokBase =
    hasValidPairs && totalBaselineTokens > 0
      ? (totalBaselineCost / totalBaselineTokens) * 1_000_000
      : null;
  const costPerMtokIcm =
    hasValidPairs && totalIcmTokens > 0
      ? (totalIcmCost / totalIcmTokens) * 1_000_000
      : null;
  const savingsPerMtok =
    costPerMtokBase !== null && costPerMtokIcm !== null
      ? costPerMtokBase - costPerMtokIcm
      : null;

  return {
    ...data,
    is_simulation: true,
    runs: updatedRuns,
    tasks: updatedTasks,
    timeline: updatedTimeline,
    cumulative: {
      ...data.cumulative,
      is_simulation: true,
      total_runs: totalRunsCount,
      total_baseline_cost_usd: hasValidPairs ? totalBaselineCost : null,
      total_icm_cost_usd: hasValidPairs ? totalIcmCost : null,
      total_baseline_tokens: hasValidPairs ? totalBaselineTokens : null,
      total_icm_tokens: hasValidPairs ? totalIcmTokens : null,
      cumulative_savings_usd: measuredSavings,
      cumulative_savings_percent: savingsPct,
      cost_per_mtok_baseline: costPerMtokBase,
      cost_per_mtok_icm: costPerMtokIcm,
      savings_usd_per_mtok: savingsPerMtok,
      projected_savings_10m:
        savingsPerMtok !== null ? savingsPerMtok * 10 : null,
      projected_savings_100m:
        savingsPerMtok !== null ? savingsPerMtok * 100 : null,
      tasks: updatedTasks,
    },
  };
}

test("computeTaskArmMetrics matches unmodified pairedDiffStats and suiteBootstrapCI on every task-arm pair in data.json", () => {
  const metricsMap = computeTaskArmMetrics(
    snapshot.tasks,
    snapshot.is_demo_report,
    snapshot.is_simulation
  );
  assert.equal(metricsMap.size, snapshot.tasks.length);

  let checkedArms = 0;
  for (const task of snapshot.tasks) {
    const entry = metricsMap.get(task);
    assert.ok(entry, `Missing metrics entry for ${task.task_id}`);
    const baseline = task.arms.baseline;
    const governed = governedArm(task);
    const measured =
      !snapshot.is_demo_report &&
      !snapshot.is_simulation &&
      !task.is_simulation &&
      Boolean(task.has_measured_data);
    const isTokenOnly =
      !measured &&
      (finite(baseline?.tokens_per_passing_patch) ||
        finite(governed?.tokens_per_passing_patch));
    const arms = armNames(task);
    const governedNames = arms.filter((n) => n !== "baseline");

    assert.deepEqual(entry.arms, arms);
    assert.deepEqual(entry.governedNames, governedNames);

    for (const n of governedNames) {
      const expectedPairMatch = suitePairsDetailed(
        task,
        n,
        isTokenOnly
          ? (r) => (finite(r.total_tokens) ? r.total_tokens : null)
          : (r) => (isPricedRun(r) ? r.cost_usd : null)
      );
      const expectedStats = pairedDiffStats(expectedPairMatch.pairs);
      const expectedCI = suiteBootstrapCI(task, n);

      assert.deepEqual(entry.pairMatchByArm[n], expectedPairMatch);
      assert.deepEqual(entry.statsByArm[n], expectedStats);
      assert.deepEqual(entry.ciByArm[n], expectedCI);
      checkedArms += 1;
    }
  }
  assert.ok(checkedArms > 0, "Expected at least one governed arm in snapshot");
});

test("computeTaskArmMetrics falls back to suiteBootstrapCI when excluded_runs or is_comparison_eligible diverges", () => {
  const makeRun = (overrides) => ({
    id: 1,
    task_id: "BENCH-DIV",
    arm: "baseline",
    model: "test-model",
    run_index: 1,
    timestamp: "2026-11-22T00:00:00Z",
    input_tokens: 1000,
    output_tokens: 200,
    thinking_tokens: 0,
    cache_read_tokens: 0,
    total_tokens: 1200,
    num_turns: 4,
    duration_seconds: 10,
    cost_usd: 0.2,
    cost_status: "usage_estimate",
    source_kind: "live",
    evaluator_hash: "h1",
    is_comparison_eligible: true,
    verification_status: "passed",
    ...overrides,
  });

  const task = {
    task_id: "BENCH-DIV",
    model: "test-model",
    has_measured_data: true,
    is_simulation: false,
    total_runs: 6,
    arms: {
      baseline: {
        runs: [
          makeRun({ id: 1, run_index: 1, cost_usd: 0.2 }),
          makeRun({ id: 2, run_index: 2, cost_usd: 0.3 }),
          makeRun({
            id: 3,
            run_index: 3,
            cost_usd: 0.9,
            is_comparison_eligible: false,
          }),
        ],
      },
      icm: {
        runs: [
          makeRun({ id: 4, arm: "icm", run_index: 1, cost_usd: 0.1 }),
          makeRun({ id: 5, arm: "icm", run_index: 2, cost_usd: 0.15 }),
          makeRun({
            id: 6,
            arm: "icm",
            run_index: 3,
            cost_usd: 0.1,
            is_comparison_eligible: false,
          }),
        ],
      },
    },
    excluded_runs: [
      makeRun({ id: 7, arm: "baseline", run_index: 4, cost_usd: 0.8 }),
      makeRun({ id: 8, arm: "icm", run_index: 4, cost_usd: 0.05 }),
    ],
  };

  const entry = computeTaskArmMetrics([task], false, false).get(task);
  const directPairMatch = suitePairsDetailed(task, "icm");
  const directCI = suiteBootstrapCI(task, "icm");
  const ciPairs = suiteBootstrapPairs(task, "icm");

  assert.notEqual(directPairMatch.pairs.length, ciPairs.length);
  assert.deepEqual(
    entry.statsByArm.icm,
    pairedDiffStats(directPairMatch.pairs)
  );
  assert.deepEqual(entry.ciByArm.icm, directCI);
});

test("deriveDataForModel produces identical output to O(T x R) reference implementation on data.json", () => {
  const modelsToTest = snapshot.pricing.slice(0, 3).map((p) => p.model);
  assert.ok(modelsToTest.length > 0, "Expected pricing entries in snapshot");

  for (const model of modelsToTest) {
    const actual = deriveDataForModel(snapshot, model);
    const expected = referenceDeriveDataForModel(snapshot, model);
    assert.deepEqual(actual, expected);
  }

  assert.equal(deriveDataForModel(snapshot, "recorded"), snapshot);
  assert.equal(deriveDataForModel(snapshot, "nonexistent-model"), snapshot);
  assert.equal(
    deriveDataForModel({ ...snapshot, has_data: false }, modelsToTest[0])
      .has_data,
    false
  );
});

test("Evidence memoized summary counts and sorted dropdown options match baseline scans", () => {
  const html = renderToStaticMarkup(
    React.createElement(Evidence, { data: rawSnapshot })
  );
  const expectedVerified = rawSnapshot.runs.filter(
    (r) => r.evidence_status === "verified"
  ).length;
  const expectedEligible = rawSnapshot.runs.filter(
    (r) => r.is_comparison_eligible
  ).length;
  assert.ok(
    html.includes(
      `<span>Recorded verified evidence status</span><strong>${expectedVerified}</strong>`
    )
  );
  assert.ok(
    html.includes(
      `<span>Recorded comparison eligible</span><strong>${expectedEligible}</strong>`
    )
  );

  const expectedTasks = Array.from(
    new Set(rawSnapshot.runs.map((r) => r.task_id))
  ).sort();
  const firstTask = expectedTasks[0];
  const lastTask = expectedTasks[expectedTasks.length - 1];
  assert.ok(html.includes(`value="${firstTask}"`));
  assert.ok(html.includes(`value="${lastTask}"`));
  assert.ok(
    html.indexOf(`value="${firstTask}"`) < html.indexOf(`value="${lastTask}"`)
  );
});

test("Workspace tab components and heavy subcomponents are wrapped in React.memo and hidden tabs do not re-render on active tab switch", () => {
  const tabs = [
    ["Overview", Overview],
    ["Experiments", Experiments],
    ["Analytics", Analytics],
    ["Simulator", Simulator],
    ["Evidence", Evidence],
    ["Workbench", Workbench],
    ["AdaptiveICM", AdaptiveICM],
    ["IterationLineage", IterationLineage],
  ];

  for (const [name, Component] of tabs) {
    assert.equal(
      Component.$$typeof,
      REACT_MEMO_TYPE,
      `${name} must be wrapped in React.memo`
    );
    assert.equal(
      Component.compare,
      null,
      `${name} should use default shallow prop comparison`
    );
  }

  // Verify App.tsx keeps visited tabs mounted with hidden={active !== page}
  // and passes stable memoized analysis props (only the revision switch and refresh
  // change scope), while the evidence ledger always receives the complete snapshot.
  const appSource = fs.readFileSync(
    path.join(__dirname, "../src/App.tsx"),
    "utf8"
  );
  assert.match(appSource, /hidden=\{active !== page\}/);
  assert.match(appSource, /<Overview data=\{analysisData \|\| data\} \/>/);
  assert.match(appSource, /<Experiments data=\{analysisData \|\| data\} \/>/);
  assert.match(appSource, /<Analytics data=\{analysisData \|\| data\} \/>/);
  assert.match(
    appSource,
    /<Simulator\s+data=\{analysisData \|\| data\}\s+versionFiltered=\{Boolean\(\s*projected\?\.summary\.scopedProjection\s*\)\}\s*\/>/
  );
  assert.match(
    appSource,
    /<Evidence\s+data=\{fullData \|\| data\}\s+pinnedLegacy=\{Boolean\(fullData\?\.cost_review\)\}\s*\/>/
  );
  assert.match(
    appSource,
    /useMemo\([\s\S]*?projectBenchmarkVersions\([\s\S]*?\[data, observations, excludeLegacy, fullData\]/
  );

  // Simulate React.memo shallow prop comparison across active tab transitions
  // with the same data reference: hidden tabs must record zero re-renders.
  const renderCounts = {
    overview: 0,
    tasks: 0,
    analytics: 0,
    simulator: 0,
    audit: 0,
  };
  const MemoTab = React.memo(function TabSpy({ id, data }) {
    renderCounts[id] += 1;
    return React.createElement("div", null, `${id}:${data.runs.length}`);
  });

  // Track previous props per mounted tab just as React's MemoComponent fiber does.
  const prevProps = new Map();
  function reconcileVisited(visited, active, data) {
    for (const page of visited) {
      const nextProps = { id: page, data };
      const prev = prevProps.get(page);
      const isEqual =
        prev !== undefined &&
        Object.keys(prev).length === Object.keys(nextProps).length &&
        Object.keys(prev).every((k) => Object.is(prev[k], nextProps[k]));
      if (!isEqual) {
        MemoTab.type(nextProps);
        prevProps.set(page, nextProps);
      }
    }
    return active;
  }

  const visited = ["overview", "tasks", "analytics", "simulator", "audit"];
  reconcileVisited(visited, "overview", snapshot);
  assert.deepEqual(renderCounts, {
    overview: 1,
    tasks: 1,
    analytics: 1,
    simulator: 1,
    audit: 1,
  });

  // Switch active tab multiple times with the same data reference
  reconcileVisited(visited, "tasks", snapshot);
  reconcileVisited(visited, "simulator", snapshot);
  reconcileVisited(visited, "audit", snapshot);
  reconcileVisited(visited, "overview", snapshot);

  assert.deepEqual(renderCounts, {
    overview: 1,
    tasks: 1,
    analytics: 1,
    simulator: 1,
    audit: 1,
  });
});

function referenceBootstrapPercentCI(pairs) {
  const n = pairs.length;
  if (n < 2) return null;
  const baseMean = pairs.reduce((s, [b]) => s + b, 0) / n;
  if (!baseMean) return null;
  let seed = 9 >>> 0;
  const next = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
  const samples = [];
  for (let i = 0; i < 2000; i++) {
    let b = 0,
      g = 0;
    for (let j = 0; j < n; j++) {
      const k = Math.floor(next() * n);
      b += pairs[k][0];
      g += pairs[k][1];
    }
    if (b > 0) samples.push(((g / n - b / n) / (b / n)) * 100);
  }
  samples.sort((a, b) => a - b);
  return [
    samples[Math.floor(0.025 * samples.length)],
    samples[Math.floor(0.975 * samples.length)],
  ];
}

test("bootstrapPercentCI produces bit-for-bit identical output to reference LCG implementation and safely deduplicates cached calls", () => {
  let checked = 0;
  for (const task of snapshot.tasks) {
    for (const arm of armNames(task).filter((n) => n !== "baseline")) {
      const pairs = suiteBootstrapPairs(task, arm);
      const actual = bootstrapPercentCI(pairs);
      const expected = referenceBootstrapPercentCI(pairs);
      assert.deepEqual(actual, expected);
      // Fresh array with identical values should hit value cache and match bit-for-bit.
      const cloned = pairs.map(([b, g]) => [b, g]);
      const cached = bootstrapPercentCI(cloned);
      assert.deepEqual(cached, expected);
      // Mutating a returned tuple must not corrupt cached results.
      if (cached) {
        const orig0 = cached[0];
        cached[0] = 999999;
        assert.equal(bootstrapPercentCI(cloned)[0], orig0);
      }
      checked += 1;
    }
  }
  assert.ok(checked > 0);
  assert.equal(bootstrapPercentCI([]), null);
  assert.equal(bootstrapPercentCI([[1, 2]]), null);
  assert.equal(
    bootstrapPercentCI([
      [0, 1],
      [0, 2],
    ]),
    null
  );
});

test("pairedDiffStats with includeCI: false plus attachBootstrapCI matches eager pairedDiffStats", () => {
  const samplePairs = [
    [10, 7],
    [12, 8],
    [11, 7],
    [13, 9],
    [14, 9],
  ];
  const eager = pairedDiffStats(samplePairs);
  const deferred = pairedDiffStats(samplePairs, { includeCI: false });
  assert.equal(deferred.ci95, null);
  assert.equal(deferred.significant, null);
  assert.equal(deferred.meanDeltaPct, eager.meanDeltaPct);
  assert.equal(deferred.pValue, eager.pValue);
  assert.equal(deferred.cohensDz, eager.cohensDz);

  const attached = attachBootstrapCI(deferred, samplePairs);
  assert.deepEqual(attached, eager);

  // Single-pair case has no CI and stays unchanged.
  const single = pairedDiffStats([[10, 8]], { includeCI: false });
  assert.deepEqual(
    attachBootstrapCI(single, [[10, 8]]),
    pairedDiffStats([[10, 8]])
  );
});

test("matchedArmComparison with includeCI: false preserves all non-CI stats", () => {
  const eager = matchedArmComparison(
    snapshot.tasks,
    "icm_lite",
    "baseline",
    "all"
  );
  const deferred = matchedArmComparison(
    snapshot.tasks,
    "icm_lite",
    "baseline",
    "all",
    {
      includeCI: false,
    }
  );
  assert.deepEqual(deferred.sharedTaskIds, eager.sharedTaskIds);
  assert.equal(deferred.sharedSeriesCount, eager.sharedSeriesCount);
  assert.equal(
    deferred.excludedUnsharedTaskCount,
    eager.excludedUnsharedTaskCount
  );
  assert.equal(deferred.tokenStats?.n, eager.tokenStats?.n);
  assert.equal(
    deferred.tokenStats?.meanDeltaPct,
    eager.tokenStats?.meanDeltaPct
  );
  assert.equal(deferred.tokenStats?.pValue, eager.tokenStats?.pValue);
  assert.equal(deferred.tokenStats?.ci95, null);
  if (eager.costStats) {
    assert.equal(
      deferred.costStats?.meanDeltaPct,
      eager.costStats.meanDeltaPct
    );
    assert.equal(deferred.costStats?.ci95, null);
  }
});

test("computeSingleTaskArmMetrics matches computeTaskArmMetrics and Overview/Analytics/Experiments render cleanly", () => {
  const firstTask = snapshot.tasks[0];
  const single = computeSingleTaskArmMetrics(
    firstTask,
    snapshot.is_demo_report,
    snapshot.is_simulation
  );
  const full = computeTaskArmMetrics(
    [firstTask],
    snapshot.is_demo_report,
    snapshot.is_simulation
  ).get(firstTask);
  assert.deepEqual(single, full);

  const overviewHtml = renderToStaticMarkup(
    React.createElement(Overview, { data: snapshot })
  );
  const analyticsHtml = renderToStaticMarkup(
    React.createElement(Analytics, { data: snapshot })
  );
  const experimentsHtml = renderToStaticMarkup(
    React.createElement(Experiments, { data: snapshot })
  );
  assert.match(overviewHtml, /Cost per run by task/);
  assert.match(analyticsHtml, /95% CI Δ \(exploratory\)/);
  assert.match(experimentsHtml, /Every experiment tells a story\./);
});
