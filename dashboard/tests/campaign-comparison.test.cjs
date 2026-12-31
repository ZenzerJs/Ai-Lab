const { test } = require("node:test");
const assert = require("node:assert/strict");
const { buildSync } = require("esbuild");
const { outputFiles } = buildSync({
  entryPoints: [require.resolve("../src/lib/campaignComparison.ts")],
  bundle: true,
  write: false,
  platform: "node",
  format: "cjs",
  define: { "import.meta.env.BASE_URL": JSON.stringify("/Ai-Lab/") },
});
const mod = new module.constructor();
mod._compile(outputFiles[0].text, "campaigns.cjs");
const { groupCampaigns, campaignStats, defaultPair, overlap } = mod.exports;
const run = (id, task, fields = {}) => ({
  manifest_id: id,
  source_kind: "live",
  task_id: task,
  timestamp: "2026-11-0" + id,
  verification_status: "passed",
  cost_usd: 2,
  ...fields,
});
test("Group only real live attempts with a manifest, preserving repetitions", () => {
  const { campaigns, unassigned } = groupCampaigns([
    run("1", "x"),
    run("1", "x", { verification_status: "failed", cost_usd: 4 }),
    run("2", "x", { is_simulation: true }),
    run("3", "x", { source_kind: "imported" }),
    run(null, "x"),
    run(" ", "x"),
  ]);
  assert.equal(unassigned, 2);
  assert.equal(campaigns.length, 1);
  assert.deepEqual(campaignStats(campaigns[0], null), {
    count: 2,
    passed: 1,
    rate: 50,
    priced: 2,
    total: 6,
    mean: 3,
  });
});
test("Shared tasks retain all attempts and distinguish zero prices from absent or incomplete estimates", () => {
  const {
    campaigns: [b, a],
  } = groupCampaigns([
    run("1", "x", { cost_usd: 0 }),
    run("1", "y"),
    run("2", "x", { cost_status: "incomplete" }),
    run("2", "x", { cost_usd: null }),
  ]);
  const shared = overlap(a, b);
  assert.deepEqual(shared, ["x"]);
  assert.equal(campaignStats(a, shared).total, 0);
  assert.equal(campaignStats(b, shared).total, null);
  assert.equal(campaignStats(b, shared).mean, null);
  assert.equal(campaignStats(b, shared).count, 2);
  assert.equal(campaignStats(b, []).rate, null);
});
test("Default campaigns prefer repeated task sets and handle missing or disjoint groups", () => {
  const { campaigns } = groupCampaigns([
    run("1", "x"),
    run("2", "x"),
    run("3", "y"),
  ]);
  assert.deepEqual(defaultPair(campaigns), ["1", "2"]);
  assert.deepEqual(defaultPair(campaigns.slice(0, 2)), ["2", "3"]);
  assert.deepEqual(overlap(campaigns[0], campaigns[1]), []);
  assert.deepEqual(defaultPair([]), ["", ""]);
  assert.deepEqual(defaultPair([campaigns[0]]), ["", "3"]);
});
