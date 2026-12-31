const assert = require("node:assert/strict");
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
  compareModels,
  correlation,
  signals,
  histogram,
  matrixMetrics,
  versions,
} = load("exploration");
const { resolveLineageModels, buildRunDerivedSupplement } = load("lineage");
const { hydrateDashboardPayload } = load("hydrate");
test("Head-to-head uses shared tasks separately for each measure and never divides by zero passes", () => {
  const row = (task_id, cost_usd, verification_status = "passed") => ({
    task_id,
    cost_usd,
    verification_status,
  });
  const rows = compareModels(
    [row("a", 1), row("a", 2, "failed"), row("b", 5), row("left", 999)],
    [row("a", 4, "failed"), row("b", null), row("right", 0)]
  );
  assert.equal(rows[0].tasks, 2);
  assert.deepEqual(rows[0].counts, [3, 2]);
  assert.deepEqual(rows[0].values, [200 / 3, 50]);
  const cost = rows.find((r) => r.label === "Cost");
  assert.equal(cost.tasks, 1);
  assert.deepEqual(cost.values, [1.5, 4]);
  assert.deepEqual(rows.find((r) => r.label === "Cost / pass").values, [
    3,
    null,
  ]);
  assert.deepEqual(rows[1].values, [null, null]);
  assert.equal(compareModels([row("left", 1)], [row("right", 1)])[0].tasks, 0);
});
test("Pearson values use pairwise observations and suppress constant or undersampled inputs", () => {
  const rows = [1, 2, 3, 4].map((n) => ({
    total_tokens: n,
    tool_calls_count: 10 - 2 * n,
    duration_seconds: 12,
  }));
  rows.push({ total_tokens: 1000, tool_calls_count: null });
  assert.deepEqual(correlation(rows, signals[0], signals[1]), {
    n: 4,
    value: -1,
  });
  assert.equal(correlation(rows, signals[0], signals[2]).value, null);
  assert.equal(
    correlation(rows.slice(0, 2), signals[0], signals[1]).value,
    null
  );
  assert.equal(
    signals[4].read({ input_tokens: 0, cache_read_tokens: 0 }),
    null
  );
});
test("Histogram bins include zero and the maximum and skip missing telemetry", () => {
  const h = histogram([null, NaN, 0, 1, 2, 3, 4], 2);
  assert.deepEqual(h.bins, [2, 3]);
  assert.equal(h.median, 2);
  assert.deepEqual(histogram([7, 7]).bins, [2]);
  assert.equal(histogram([undefined, null]), null);
});
test("Tool calls per verified pass uses recorded calls on successful and failed runs", () => {
  const read = matrixMetrics.find(
    (m) => m.label === "Tool calls per verified pass"
  ).read;
  const failed = { tool_calls_count: 12, verification_status: "failed" };
  const passed = { tool_calls_count: 4, verification_status: "passed" };
  const missing = { ...passed, tool_calls_count: null };
  assert.equal(read({}, [failed, missing]), null);
  assert.equal(read({}, [failed, missing, passed, passed]), 10);
  assert.equal(read({}, [{ ...passed, tool_calls_count: 0 }]), 0);
});
test("Matrix reconciles all live cohorts and distinct missing measurements", () => {
  // The production matrix reads only the historical comparison projection.
  const { splitReviewedCostPayload } = require("../src/lib/costReview.ts");
  const data = splitReviewedCostPayload(
    hydrateDashboardPayload(require("../public/data.json"))
  ).comparison;
  const groups = buildRunDerivedSupplement(data.runs);
  const cohorts = resolveLineageModels(data, groups);
  assert.equal(cohorts.length, groups.size);
  for (const c of cohorts)
    for (const p of c.points) {
      const rows = groups.get(c.model).get(p.version);
      assert.ok(versions.some(([id]) => id === p.version));
      assert.equal(rows.length, p.n_runs);
      assert.equal(
        rows.filter((r) => r.verification_status === "passed").length,
        p.passed_count
      );
      assert.equal(matrixMetrics[5].read(p, rows), rows.length);
      const tokens = rows.map((r) => r.total_tokens).filter(Number.isFinite);
      assert.equal(
        matrixMetrics[2].read(p, rows),
        tokens.length ? tokens.reduce((a, b) => a + b, 0) / tokens.length : null
      );
      if (!p.priced_n_runs) assert.equal(matrixMetrics[1].read(p, rows), null);
    }
});
