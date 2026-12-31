const assert = require("node:assert/strict");
const { test } = require("node:test");
const { buildSync } = require("esbuild");
const React = require("react");
const { renderToStaticMarkup } = require("react-dom/server");

for (const extension of [".ts", ".tsx"]) {
  require.extensions[extension] = (module, filename) => {
    const output = buildSync({
      entryPoints: [filename],
      bundle: true,
      write: false,
      platform: "node",
      format: "cjs",
      jsx: "automatic",
      define: { "import.meta.env.BASE_URL": JSON.stringify("/Ai-Lab/") },
      external: ["react", "react-dom", "react/jsx-runtime"],
    });
    module._compile(output.outputFiles[0].text, filename + ".cjs");
  };
}
const Analytics = require("../src/components/workspace/Analytics.tsx").default;
const { ParetoPlot } = require("../src/components/workspace/ParetoPlot.tsx");
const { computeParetoFrontier } = require("../src/lib/lineage.ts");
const { hydrateDashboardPayload } = require("../src/lib/hydrate.ts");
const raw = hydrateDashboardPayload(require("../public/data.json"));
const { splitReviewedCostPayload } = require("../src/lib/costReview.ts");
const {
  projectBenchmarkVersions,
} = require("../src/lib/benchmarkVersionProjection.ts");
const review = splitReviewedCostPayload(raw);
const data = projectBenchmarkVersions(
  review.comparison,
  review.observations,
  false,
  true
).data;
const render = (component, props) =>
  renderToStaticMarkup(React.createElement(component, props));

test("Visible intervals and changes agree with the corresponding paired table cells", () => {
  const html = render(Analytics, { data });
  const values = [
    ...html.matchAll(
      /class="effect-value"><strong>([^<]*)<\/strong><small>([^<]*)<\/small>/g
    ),
  ];
  const table = html
    .split('aria-label="Per-suite paired effect sizes"')[1]
    .split("</table>")[0];
  const rows = table.split("<tbody>")[1].split("<tr>").slice(1);
  assert.equal(values.length, 10);
  assert.equal(values.length, rows.length);
  assert.ok(values.some(([, , ci]) => ci.includes(" to ")));
  for (const [i, [, value, ci]] of values.entries()) {
    const cells = rows[i]
      .split(/<td[^>]*>/)
      .slice(1)
      .map((s) => s.split("</td>")[0]);
    assert.equal(cells[3], value);
    assert.equal(cells[4], ci === "CI unavailable" ? "—" : ci);
  }
  for (const [, pct] of html.matchAll(/<circle cx="([\d.]+)%"/g))
    assert.ok(+pct >= 2 && +pct <= 98);
  assert.doesNotMatch(html, /NaN|Infinity/);
});
test("An empty snapshot has no estimate or filled coverage ring", () => {
  const html = render(Analytics, { data: { ...data, tasks: [], runs: [] } });
  assert.match(html, /0 runs in scope/);
  assert.match(html, /No paired runs/);
  assert.doesNotMatch(html, /effect-interval|stroke-dasharray/);
});
test("The frontier follows the selected measure, including a single survivor and zero passes", () => {
  const points = [
    { version: "baseline", label: "Baseline", pass_rate: 0.5, cost: 1 },
    { version: "icm_v1", label: "ICM v1", pass_rate: 1, cost: 1.5 },
    { version: "icm_v2", label: "ICM v2", pass_rate: 0, cost: 2 },
  ];
  function draw(xValue, axis) {
    const frontier = computeParetoFrontier(points, xValue);
    return render(ParetoPlot, {
      points,
      model: "test",
      axis,
      priced: true,
      xValue,
      frontier,
      active: "icm_v1",
      locked: "icm_v1",
      regression: () => false,
    });
  }
  const run = draw((p) => p.cost, "Cost per run");
  const pass = draw(
    (p) => (p.pass_rate ? p.cost / p.pass_rate : null),
    "Cost per verified pass"
  );
  assert.equal(run.match(/Pareto optimal/g).length, 2);
  assert.equal(pass.match(/Pareto optimal/g).length, 1);
  assert.match(pass, /Cost per verified pass/);
  assert.match(pass, /aria-pressed="true"/);
  assert.match(pass, /class="pareto-frontier-path"/);
  assert.doesNotMatch(pass, /ICM v2|NaN|Infinity|marker-end=/);
  assert.match(run, /ICM v2/);
});
