const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { buildSync } = require("esbuild");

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
  UI_UNUSED_RUN_FIELDS,
  compactDashboardPayload,
  hydrateDashboardPayload,
} = require("../src/lib/hydrate.ts");

const makeRun = (overrides) => ({
  id: 1,
  task_id: "BENCH-001",
  arm: "baseline",
  model: "gemini-2.5-pro",
  run_index: 1,
  timestamp: "2026-11-22T12:00:00Z",
  input_tokens: 1000,
  output_tokens: 200,
  thinking_tokens: 0,
  cache_read_tokens: 0,
  total_tokens: 1200,
  num_turns: 3,
  duration_seconds: 10,
  cost_usd: 0.05,
  cost_status: "usage_estimate",
  source_kind: "live",
  evidence_status: "verified",
  is_comparison_eligible: true,
  verification_status: "passed",
  ...overrides,
});

test("hydrateDashboardPayload resolves normalized run IDs in arms and excluded_runs", () => {
  const run1 = makeRun({ id: 10, arm: "baseline", run_index: 1 });
  const run2 = makeRun({ id: 20, arm: "icm", run_index: 1 });
  const run3 = makeRun({
    id: 30,
    arm: "icm",
    run_index: 2,
    cost_usd: null,
    cost_status: "unavailable",
    is_comparison_eligible: false,
  });

  const raw = {
    generated_at: "2026-11-22T12:00:00Z",
    has_data: true,
    cumulative: {
      tasks_evaluated: 1,
      total_runs: 3,
      total_baseline_cost_usd: 0.05,
      total_icm_cost_usd: 0.03,
      cumulative_savings_usd: 0.02,
      cumulative_savings_percent: 40,
    },
    runs: [run1, run2, run3],
    tasks: [
      {
        task_id: "BENCH-001",
        total_runs: 3,
        arms: {
          baseline: { n: 1, model: "gemini-2.5-pro", runs: [10] },
          icm: { n: 1, model: "gemini-2.5-pro", runs: [20, 99999] },
        },
        excluded_runs: [30, 88888],
      },
    ],
    timeline: [],
    pricing: [],
  };

  const hydrated = hydrateDashboardPayload(raw);
  assert.deepEqual(hydrated.tasks[0].arms.baseline.runs, [run1]);
  assert.deepEqual(hydrated.tasks[0].arms.icm.runs, [run2]);
  assert.deepEqual(hydrated.tasks[0].excluded_runs, [run3]);
  // Original raw input must not be mutated
  assert.deepEqual(raw.tasks[0].arms.baseline.runs, [10]);
  assert.deepEqual(raw.tasks[0].excluded_runs, [30, 88888]);
});

test("hydrateDashboardPayload preserves legacy inline RunRecord objects and mixed arrays", () => {
  const run1 = makeRun({ id: 1, arm: "baseline", run_index: 1 });
  const run2 = makeRun({ id: 2, arm: "icm", run_index: 1 });
  const legacyExcluded = makeRun({
    id: 3,
    arm: "baseline",
    run_index: 2,
    is_comparison_eligible: false,
  });

  const legacyRaw = {
    generated_at: "2026-11-22T12:00:00Z",
    has_data: true,
    cumulative: {
      tasks_evaluated: 1,
      total_runs: 3,
      total_baseline_cost_usd: 0.05,
      total_icm_cost_usd: 0.03,
      cumulative_savings_usd: 0.02,
      cumulative_savings_percent: 40,
    },
    runs: [run1, run2, legacyExcluded],
    tasks: [
      {
        task_id: "BENCH-001",
        total_runs: 3,
        arms: {
          baseline: { n: 1, model: "gemini-2.5-pro", runs: [run1] },
          icm: { n: 1, model: "gemini-2.5-pro", runs: [2] },
        },
        excluded_runs: [legacyExcluded],
      },
    ],
    timeline: [
      {
        step: 1,
        label: "BENCH-001 Run 1",
        task_id: "BENCH-001",
        run_index: 1,
        timestamp: "2026-11-22T12:00:00Z",
        baseline_cost_usd: 0.05,
        icm_cost_usd: 0.03,
        delta_saved_usd: 0.02,
        cumulative_savings_usd: 0.02,
      },
    ],
    campaign: { campaign_id: "LEGACY-CAMP", status: "complete" },
    pricing: [],
  };

  const hydrated = hydrateDashboardPayload(legacyRaw);
  assert.equal(hydrated.tasks[0].arms.baseline.runs[0], run1);
  assert.equal(hydrated.tasks[0].arms.icm.runs[0], run2);
  assert.equal(hydrated.tasks[0].excluded_runs[0], legacyExcluded);
  assert.deepEqual(hydrated.timeline, legacyRaw.timeline);
  assert.deepEqual(hydrated.campaign, legacyRaw.campaign);
});

test("compactDashboardPayload strips unused fields, interns repeated strings, and compacts committed data.json under 3,000 KiB", () => {
  const rawText = fs.readFileSync(
    path.join(__dirname, "../public/data.json"),
    "utf8"
  );
  const original = JSON.parse(rawText);
  const compacted = compactDashboardPayload(original);
  const compactedText = JSON.stringify(compacted);
  const sizeBytes = Buffer.byteLength(compactedText, "utf8");

  assert.ok(
    sizeBytes < 3000 * 1024,
    `Expected compacted data.json < 3000 KiB (${original.runs.length} runs), got ${(sizeBytes / 1024).toFixed(1)} KiB`
  );
  assert.ok(
    Array.isArray(compacted._strings) && compacted._strings.length > 0,
    "compacted data.json should intern repeated run metadata into _strings"
  );
  assert.ok(
    !compactedText.includes("\n  "),
    "compacted data.json must not be pretty-printed"
  );
  assert.ok(
    !compactedText.includes("\n"),
    "compacted data.json must be single-line compact JSON"
  );
  assert.ok(
    !("tasks" in compacted.cumulative),
    "cumulative.tasks duplicate block must be omitted"
  );
  assert.ok(
    !("campaign" in compacted),
    "campaign block must be omitted from compacted payload"
  );
  assert.ok(
    !("timeline" in compacted),
    "timeline array must be omitted from compacted payload"
  );

  for (const run of compacted.runs) {
    for (const field of UI_UNUSED_RUN_FIELDS) {
      assert.ok(
        !(field in run),
        `Stripped RunRecord field ${field} must not appear in compacted runs`
      );
    }
  }

  const runIds = new Set(compacted.runs.map((r) => r.id));
  const refId = (ref) => (Array.isArray(ref) ? ref[0] : ref);
  let totalNormalizedRefs = 0;
  for (const task of compacted.tasks) {
    for (const ref of [
      ...Object.values(task.arms || {}).flatMap((arm) => arm.runs || []),
      ...(task.excluded_runs || []),
    ]) {
      assert.equal(typeof refId(ref), "number");
      assert.ok(
        runIds.has(refId(ref)),
        `Run ID ${refId(ref)} must exist in top-level runs`
      );
      totalNormalizedRefs += 1;
    }
  }
  // Provisional rows remain in the top-level export, intentionally not in historical task aggregates.
  assert.equal(
    totalNormalizedRefs,
    compacted.cost_review.historical_record_count
  );
  assert.equal(
    compacted.runs.length - totalNormalizedRefs,
    compacted.cost_review.provisional_record_count
  );

  const hydrated = hydrateDashboardPayload(JSON.parse(compactedText));
  const stripRun = (r) => {
    const copy = { ...r };
    for (const field of UI_UNUSED_RUN_FIELDS) delete copy[field];
    return copy;
  };
  const originalHydrated = hydrateDashboardPayload(original);
  assert.equal(Object.hasOwn(hydrated, "_strings"), false);
  assert.equal(Object.hasOwn(hydrated, "_reasons"), false);
  assert.deepEqual(hydrated.runs, originalHydrated.runs.map(stripRun));
  const expectedTasks = originalHydrated.tasks.map((task) => ({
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
  }));
  assert.deepEqual(hydrated.tasks, expectedTasks);
  const archivedTaskRun = hydrated.tasks
    .flatMap((task) => task.excluded_runs || [])
    .find((run) => run.id === 924);
  assert.equal(archivedTaskRun.provenance_valid, true);
  assert.equal(
    Object.hasOwn(
      hydrated.runs.find((run) => run.id === 924),
      "provenance_valid"
    ),
    false
  );
});

test("App.tsx fetches data.json with HTTP cache revalidation and vite.config.ts compacts dev and built snapshots", () => {
  const appSource = fs.readFileSync(
    path.join(__dirname, "../src/App.tsx"),
    "utf8"
  );
  assert.match(appSource, /cache:\s*"no-cache"/);
  assert.doesNotMatch(appSource, /cache:\s*"no-store"/);
  assert.match(appSource, /hydrateDashboardPayload/);

  const viteSource = fs.readFileSync(
    path.join(__dirname, "../vite.config.ts"),
    "utf8"
  );
  assert.match(viteSource, /compactDashboardPayload/);
  assert.match(viteSource, /configureServer/);
  assert.doesNotMatch(viteSource, /apply:\s*['"]build['"]/);
});

test("round-trip retains changed nested values, explicit nulls and absent keys while stripping unused fields", () => {
  const top = makeRun({
    id: 81,
    tokens: { input: 1, output: 2 },
    evidence_ref: "trace",
    notes: "top",
    manifest_id: "MAN-1",
    is_eligible: true,
    reporting_category: "measured",
  });
  const taskRun = {
    ...top,
    tokens: { input: 1, output: 3 },
    evidence_ref: null,
    provenance_valid: false,
  };
  delete taskRun.notes;
  const raw = {
    runs: [top],
    tasks: [{ arms: { baseline: { runs: [taskRun] } } }],
    campaign: { campaign_id: "C1" },
    timeline: [{ step: 1 }],
  };
  const compacted = compactDashboardPayload(raw);
  assert.ok(!("campaign" in compacted));
  assert.ok(!("timeline" in compacted));
  assert.deepEqual(compacted.tasks[0].arms.baseline.runs, [
    [
      81,
      {
        tokens: { input: 1, output: 3 },
        evidence_ref: null,
        provenance_valid: false,
      },
      ["notes"],
    ],
  ]);
  const stripUnused = (r) => {
    const copy = { ...r };
    for (const field of UI_UNUSED_RUN_FIELDS) delete copy[field];
    return copy;
  };
  assert.deepEqual(
    hydrateDashboardPayload(JSON.parse(JSON.stringify(compacted))),
    {
      runs: [stripUnused(top)],
      tasks: [{ arms: { baseline: { runs: [stripUnused(taskRun)] } } }],
    }
  );
});

test("built dist/data.json (when present) omits stripped fields and stays under 3,000 KiB", () => {
  const distSnapshot = path.join(__dirname, "../dist/data.json");
  if (!fs.existsSync(distSnapshot)) return;
  const distText = fs.readFileSync(distSnapshot, "utf8");
  const sizeBytes = Buffer.byteLength(distText, "utf8");
  assert.ok(
    sizeBytes < 3000 * 1024,
    `Expected dist/data.json < 3000 KiB, got ${(sizeBytes / 1024).toFixed(1)} KiB`
  );
  const parsed = JSON.parse(distText);
  assert.ok(!("campaign" in parsed), "dist/data.json must omit campaign");
  assert.ok(!("timeline" in parsed), "dist/data.json must omit timeline");
  for (const run of parsed.runs || []) {
    for (const field of UI_UNUSED_RUN_FIELDS) {
      assert.ok(!(field in run), `dist/data.json must omit RunRecord.${field}`);
    }
  }
});
