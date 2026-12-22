const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { test } = require('node:test');
const { buildSync } = require('esbuild');

for (const extension of ['.ts', '.tsx']) {
  require.extensions[extension] = (module, filename) => {
    const { outputFiles } = buildSync({
      entryPoints: [filename],
      bundle: true,
      write: false,
      platform: 'node',
      format: 'cjs',
      jsx: 'automatic',
      define: { 'import.meta.env.BASE_URL': JSON.stringify('/Ai-Lab/') },
      external: ['react', 'react-dom', 'react/jsx-runtime'],
    });
    module._compile(outputFiles[0].text, `${filename}.cjs`);
  };
}

const {
  compactDashboardPayload,
  hydrateDashboardPayload,
} = require('../src/lib/hydrate.ts');

const makeRun = (overrides) => ({
  id: 1,
  task_id: 'BENCH-001',
  arm: 'baseline',
  model: 'gemini-2.5-pro',
  run_index: 1,
  timestamp: '2026-11-22T12:00:00Z',
  input_tokens: 1000,
  output_tokens: 200,
  thinking_tokens: 0,
  cache_read_tokens: 0,
  total_tokens: 1200,
  num_turns: 3,
  duration_seconds: 10,
  cost_usd: 0.05,
  cost_status: 'usage_estimate',
  source_kind: 'live',
  evidence_status: 'verified',
  is_comparison_eligible: true,
  verification_status: 'passed',
  ...overrides,
});

test('hydrateDashboardPayload resolves normalized run IDs in arms and excluded_runs', () => {
  const run1 = makeRun({ id: 10, arm: 'baseline', run_index: 1 });
  const run2 = makeRun({ id: 20, arm: 'icm', run_index: 1 });
  const run3 = makeRun({
    id: 30,
    arm: 'icm',
    run_index: 2,
    cost_usd: null,
    cost_status: 'unavailable',
    is_comparison_eligible: false,
  });

  const raw = {
    generated_at: '2026-11-22T12:00:00Z',
    has_data: true,
    cumulative: { tasks_evaluated: 1, total_runs: 3, total_baseline_cost_usd: 0.05, total_icm_cost_usd: 0.03, cumulative_savings_usd: 0.02, cumulative_savings_percent: 40 },
    runs: [run1, run2, run3],
    tasks: [
      {
        task_id: 'BENCH-001',
        total_runs: 3,
        arms: {
          baseline: { n: 1, model: 'gemini-2.5-pro', runs: [10] },
          icm: { n: 1, model: 'gemini-2.5-pro', runs: [20, 99999] },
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

test('hydrateDashboardPayload preserves legacy inline RunRecord objects and mixed arrays', () => {
  const run1 = makeRun({ id: 1, arm: 'baseline', run_index: 1 });
  const run2 = makeRun({ id: 2, arm: 'icm', run_index: 1 });
  const legacyExcluded = makeRun({ id: 3, arm: 'baseline', run_index: 2, is_comparison_eligible: false });

  const legacyRaw = {
    generated_at: '2026-11-22T12:00:00Z',
    has_data: true,
    cumulative: { tasks_evaluated: 1, total_runs: 3, total_baseline_cost_usd: 0.05, total_icm_cost_usd: 0.03, cumulative_savings_usd: 0.02, cumulative_savings_percent: 40 },
    runs: [run1, run2, legacyExcluded],
    tasks: [
      {
        task_id: 'BENCH-001',
        total_runs: 3,
        arms: {
          baseline: { n: 1, model: 'gemini-2.5-pro', runs: [run1] },
          icm: { n: 1, model: 'gemini-2.5-pro', runs: [2] },
        },
        excluded_runs: [legacyExcluded],
      },
    ],
    timeline: [],
    pricing: [],
  };

  const hydrated = hydrateDashboardPayload(legacyRaw);
  assert.equal(hydrated.tasks[0].arms.baseline.runs[0], run1);
  assert.equal(hydrated.tasks[0].arms.icm.runs[0], run2);
  assert.equal(hydrated.tasks[0].excluded_runs[0], legacyExcluded);
});

test('compactDashboardPayload compacts committed data.json under 3,000 KiB and round-trips cleanly', () => {
  const rawText = fs.readFileSync(path.join(__dirname, '../public/data.json'), 'utf8');
  const original = JSON.parse(rawText);
  const compacted = compactDashboardPayload(original);
  const compactedText = JSON.stringify(compacted);
  const sizeBytes = Buffer.byteLength(compactedText, 'utf8');

  assert.ok(
    sizeBytes < 3000 * 1024,
    `Expected compacted data.json < 3000 KiB, got ${(sizeBytes / 1024).toFixed(1)} KiB`,
  );
  assert.ok(!compactedText.includes('\n  '), 'compacted data.json must not be pretty-printed');
  assert.ok(!compactedText.includes('\n'), 'compacted data.json must be single-line compact JSON');
  assert.ok(!('tasks' in compacted.cumulative), 'cumulative.tasks duplicate block must be omitted');
  if (compacted.campaign) {
    assert.ok(!('all_attempts' in compacted.campaign), 'campaign.all_attempts must be omitted');
    assert.ok(!('by_task' in compacted.campaign), 'campaign.by_task must be omitted');
  }

  const runIds = new Set(compacted.runs.map((r) => r.id));
  let totalNormalizedRefs = 0;
  for (const task of compacted.tasks) {
    for (const arm of Object.values(task.arms || {})) {
      for (const ref of arm.runs || []) {
        assert.equal(typeof ref, 'number', 'tasks[].arms[].runs must store numeric run IDs');
        assert.ok(runIds.has(ref), `Run ID ${ref} must exist in top-level runs`);
        totalNormalizedRefs += 1;
      }
    }
    for (const ref of task.excluded_runs || []) {
      assert.equal(typeof ref, 'number', 'tasks[].excluded_runs must store numeric run IDs');
      assert.ok(runIds.has(ref), `Excluded run ID ${ref} must exist in top-level runs`);
      totalNormalizedRefs += 1;
    }
  }
  assert.equal(totalNormalizedRefs, compacted.runs.length);

  const hydrated = hydrateDashboardPayload(compacted);
  let hydratedRefs = 0;
  for (const task of hydrated.tasks) {
    for (const arm of Object.values(task.arms || {})) {
      for (const rec of arm.runs || []) {
        assert.equal(typeof rec, 'object');
        assert.equal(typeof rec.id, 'number');
        assert.equal(typeof rec.task_id, 'string');
        hydratedRefs += 1;
      }
    }
    for (const rec of task.excluded_runs || []) {
      assert.equal(typeof rec, 'object');
      assert.equal(typeof rec.id, 'number');
      hydratedRefs += 1;
    }
  }
  assert.equal(hydratedRefs, compacted.runs.length);
});

test('App.tsx fetches data.json with HTTP cache revalidation and vite.config.ts compacts built snapshot', () => {
  const appSource = fs.readFileSync(path.join(__dirname, '../src/App.tsx'), 'utf8');
  assert.match(appSource, /cache:\s*"no-cache"/);
  assert.doesNotMatch(appSource, /cache:\s*"no-store"/);
  assert.match(appSource, /hydrateDashboardPayload/);

  const viteSource = fs.readFileSync(path.join(__dirname, '../vite.config.ts'), 'utf8');
  assert.match(viteSource, /compactDashboardPayload/);
});
