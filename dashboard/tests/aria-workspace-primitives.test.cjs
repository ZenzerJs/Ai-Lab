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
  LabeledSummaryRegion,
} = require("../src/components/workspace/LabeledSummaryRegion.tsx");
const {
  SegmentedToggleGroup,
} = require("../src/components/workspace/SegmentedToggleGroup.tsx");
const AdaptiveICM =
  require("../src/components/workspace/AdaptiveICM.tsx").default;
const IterationLineage =
  require("../src/components/workspace/IterationLineage.tsx").default;
const Analytics = require("../src/components/workspace/Analytics.tsx").default;
const Workbench = require("../src/components/workspace/Workbench.tsx").default;

const snapshot = JSON.parse(
  fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
);

function assertNoUnroledLabeledDivs(html, componentName) {
  const divs = html.match(/<div\b[^>]*>/g) || [];
  for (const tag of divs) {
    const hasAriaName = /\baria-label=|\baria-labelledby=/.test(tag);
    if (hasAriaName) {
      assert.match(
        tag,
        /\brole="(group|region|status|tablist|tabpanel|dialog|alert|toolbar|navigation|radiogroup|listbox|menu|menubar|tree|grid)"/,
        `${componentName} rendered a generic <div> with an ARIA name but no valid role: ${tag}`
      );
    }
  }
}

test("LabeledSummaryRegion renders div with explicit role and accessible label", () => {
  const groupHtml = renderToStaticMarkup(
    React.createElement(
      LabeledSummaryRegion,
      {
        role: "group",
        ariaLabel: "Summary totals",
        className: "custom-summary",
      },
      React.createElement("span", null, "42 runs")
    )
  );
  assert.equal(
    groupHtml,
    '<div class="custom-summary" role="group" aria-label="Summary totals"><span>42 runs</span></div>'
  );

  const statusHtml = renderToStaticMarkup(
    React.createElement(
      LabeledSummaryRegion,
      {
        role: "status",
        ariaLabelledBy: "status-heading",
        ariaLive: "polite",
      },
      "Ready"
    )
  );
  assert.equal(
    statusHtml,
    '<div role="status" aria-labelledby="status-heading" aria-live="polite">Ready</div>'
  );
});

test("LabeledSummaryRegion renders section with implicit region role and optional aria-live", () => {
  const sectionHtml = renderToStaticMarkup(
    React.createElement(
      LabeledSummaryRegion,
      {
        as: "section",
        ariaLabel: "Live readout",
        ariaLive: "polite",
        className: "readout-panel",
      },
      React.createElement("p", null, "Details")
    )
  );
  assert.equal(
    sectionHtml,
    '<section class="readout-panel" aria-label="Live readout" aria-live="polite"><p>Details</p></section>'
  );
  assert.doesNotMatch(sectionHtml, /\brole=/);
});

test('SegmentedToggleGroup renders .segmented-control with role="group", aria-label, type="button", and aria-pressed', () => {
  const html = renderToStaticMarkup(
    React.createElement(SegmentedToggleGroup, {
      ariaLabel: "View mode",
      className: "extra-class",
      value: "b",
      onChange: () => {},
      options: [
        { value: "a", label: "Option A" },
        { value: "b", label: "Option B" },
      ],
    })
  );

  assert.equal(
    html,
    '<div class="segmented-control extra-class" role="group" aria-label="View mode">' +
      '<button type="button" aria-pressed="false">Option A</button>' +
      '<button type="button" aria-pressed="true">Option B</button>' +
      "</div>"
  );
});

test('AdaptiveICM renders measured arm totals with role="group" and no unlabeled generic divs', () => {
  const html = renderToStaticMarkup(
    React.createElement(AdaptiveICM, { data: snapshot })
  );
  assert.match(
    html,
    /<div class="adaptive-measured" role="group" aria-label="Measured arm totals">/
  );
  assertNoUnroledLabeledDivs(html, "AdaptiveICM");
});

test('IterationLineage renders section readout with aria-live="polite" and SegmentedToggleGroup for cost axis', () => {
  const html = renderToStaticMarkup(
    React.createElement(IterationLineage, { data: snapshot })
  );

  assert.match(
    html,
    /<div class="segmented-control" role="group" aria-label="Pareto X-axis cost metric">/
  );
  assert.match(
    html,
    /<button type="button" aria-pressed="true">Cost \/ Run \(USD\)<\/button>/
  );
  assert.match(
    html,
    /<button type="button" aria-pressed="false">Cost \/ Verified Pass \(USD\)<\/button>/
  );
  assert.match(
    html,
    /<section class="lineage-readout" aria-label="Selected harness version details" aria-live="polite">/
  );
  assertNoUnroledLabeledDivs(html, "IterationLineage");
});

test('Analytics renders matched ICM-Lite summary with role="group" and no generic labeled divs', () => {
  const html = renderToStaticMarkup(
    React.createElement(Analytics, { data: snapshot })
  );
  assert.match(
    html,
    /<div class="ledger-summary" role="group" aria-label="Matched ICM-Lite summary">/
  );
  assertNoUnroledLabeledDivs(html, "Analytics");
});

test('Workbench renders sandbox comparison arm SegmentedToggleGroup with role="group", aria-label, type="button", and aria-pressed', () => {
  const html = renderToStaticMarkup(
    React.createElement(Workbench, { active: true })
  );
  assert.match(
    html,
    /<div class="segmented-control" role="group" aria-label="Sandbox comparison arm">/
  );
  assert.match(
    html,
    /<button type="button" aria-pressed="true">Governed<\/button><button type="button" aria-pressed="false">Baseline<\/button>/
  );
  assertNoUnroledLabeledDivs(html, "Workbench");
});
