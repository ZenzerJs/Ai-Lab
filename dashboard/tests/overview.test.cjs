const assert = require("node:assert/strict");
const { test } = require("node:test");
const { buildSync } = require("esbuild");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

require.extensions[".tsx"] = (module, filename) => {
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
  module._compile(outputFiles[0].text, filename);
};

const { Overview } = require("../src/components/workspace/Overview.tsx");
const {
  WorkflowComparison,
  WorkflowCharts,
} = require("../src/components/workspace/WorkflowComparison.tsx");
const render = (component, props) =>
  renderToStaticMarkup(React.createElement(component, props));

function run(arm, status, model = "test") {
  return { arm, task_id: "A", model, verification_status: status };
}

test("Workflow pairs use their own matched baseline and percentage points", () => {
  const html = render(WorkflowComparison, {
    runs: [
      run("baseline", "passed"),
      run("baseline", "failed"),
      run("icm_lite", "passed"),
      run("icm_v3", "failed"),
      run("icm_staged", "passed", "unmatched"),
    ],
  });
  assert.equal(html.match(/<option /g).length, 5);
  const cards = html.match(/<article[\s\S]*?<\/article>/g);
  assert.equal(cards.length, 3);
  assert.match(cards[0], /\+50\.0 pp/);
  assert.match(cards[0], /1\/2 /);
  assert.match(cards[1], /−50\.0 pp/);
  assert.match(cards[1], /width:0%/);
  assert.match(cards[2], /No matched runs available/);
  assert.doesNotMatch(cards[2], /0\.0%|0\/0|pair-track/);
});

test("All metrics plots signed changes on shared scales and omits missing marks", () => {
  const html = render(WorkflowCharts, {
    zones: {
      icm_lite: {
        arm: "icm_lite",
        passDeltaPp: 5,
        toolSavingsPct: 20,
        durationSavingsPct: 0,
      },
      icm_v3: { arm: "icm_v3", passDeltaPp: -10, costPerPassSavingsPct: -40 },
      icm_staged: { arm: "icm_staged", runCostSavingsPct: 40 },
    },
  });
  const cards = html.match(/<article[\s\S]*?<\/article>/g);
  assert.equal(cards.length, 3);
  assert.equal(html.match(/class="delta-row"/g).length, 15);
  assert.equal(html.match(/class="delta-plot"/g).length, 6);
  assert.equal(html.match(/Unavailable/g).length, 9);
  assert.match(cards[0], /\+5\.0 pp/);
  assert.match(cards[0], /−20\.0%/);
  assert.match(cards[0], /0\.0%/);
  assert.match(cards[1], /−10\.0 pp/);
  assert.match(cards[1], /\+40\.0%/);
  assert.deepEqual(
    Array.from(html.matchAll(/<circle cx="([^"]+)"/g), (match) => match[1]),
    ["75%", "50%", "25%", "0%", "100%", "0%"]
  );
  assert.doesNotMatch(html, /NaN|Infinity/);
});

test("Overview distinguishes snapshot provenance and defers model telemetry", () => {
  const record = run("baseline", "passed");
  Object.defineProperty(record, "tool_errors_count", {
    get() {
      throw new Error("Inactive model tab aggregated tool errors");
    },
  });
  const data = {
    cumulative: { has_measured_data: true },
    tasks: [],
    runs: [
      record,
      { ...run("baseline", "passed", "archive"), source_kind: "imported" },
    ],
  };
  for (const [flags, label] of [
    [{}, "Measured results"],
    [{ is_demo_report: true }, "Demo snapshot"],
    [{ is_simulation: true }, "Simulation snapshot"],
    [{ cumulative: {} }, "Measurements unavailable"],
  ]) {
    const html = render(Overview, { data: { ...data, ...flags } });
    assert.ok(html.includes(label));
    assert.match(html, /By model \(1\)/);
    assert.doesNotMatch(html, /Cross-model performance summary/);
    assert.match(html, /aria-expanded="false" aria-controls="workflow-orbit"/);
    assert.match(html, /<strong>0<\/strong> priced runs/);
  }
});
