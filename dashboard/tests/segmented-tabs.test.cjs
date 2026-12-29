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
  SegmentedTabs,
  SegmentedTabPanel,
  getTabId,
  getTabPanelId,
} = require("../src/components/workspace/SegmentedTabs.tsx");
const { Overview } = require("../src/components/workspace/Overview.tsx");
const Experiments =
  require("../src/components/workspace/Experiments.tsx").default;
const { hydrateDashboardPayload } = require("../src/lib/hydrate.ts");
const snapshot = hydrateDashboardPayload(
  JSON.parse(
    fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
  )
);

test("SegmentedTabs renders WAI-ARIA tablist with roving tabIndex and no aria-pressed", () => {
  const html = renderToStaticMarkup(
    React.createElement(
      React.Fragment,
      null,
      React.createElement(SegmentedTabs, {
        idPrefix: "demo",
        ariaLabel: "Demo tabs",
        value: "first",
        onChange: () => {},
        tabs: [
          { value: "first", label: "First" },
          { value: "second", label: "Second" },
        ],
      }),
      React.createElement(
        SegmentedTabPanel,
        {
          idPrefix: "demo",
          value: "first",
          activeValue: "first",
          className: "panel-a",
        },
        React.createElement("p", null, "Panel one")
      ),
      React.createElement(
        SegmentedTabPanel,
        {
          idPrefix: "demo",
          value: "second",
          activeValue: "first",
          className: "panel-b",
        },
        React.createElement("p", null, "Panel two")
      )
    )
  );

  assert.match(
    html,
    /class="segmented-control" role="tablist" aria-label="Demo tabs"/
  );
  assert.doesNotMatch(html, /aria-pressed/);

  const firstTabId = getTabId("demo", "first");
  const secondTabId = getTabId("demo", "second");
  const firstPanelId = getTabPanelId("demo", "first");
  const secondPanelId = getTabPanelId("demo", "second");

  assert.match(
    html,
    new RegExp(
      `<button id="${firstTabId}" type="button" role="tab" aria-selected="true" aria-controls="${firstPanelId}" tabindex="0">First</button>`
    )
  );
  assert.match(
    html,
    new RegExp(
      `<button id="${secondTabId}" type="button" role="tab" aria-selected="false" aria-controls="${secondPanelId}" tabindex="-1">Second</button>`
    )
  );
  assert.match(
    html,
    new RegExp(
      `<div id="${firstPanelId}" role="tabpanel" aria-labelledby="${firstTabId}" class="panel-a"><p>Panel one</p></div>`
    )
  );
  assert.match(
    html,
    new RegExp(
      `<div id="${secondPanelId}" role="tabpanel" aria-labelledby="${secondTabId}" hidden="" class="panel-b"></div>`
    )
  );
});

test('Overview renders WAI-ARIA tabs and tabpanels without aria-pressed on role="tab"', () => {
  const html = renderToStaticMarkup(
    React.createElement(Overview, { data: snapshot })
  );

  assert.match(html, /role="tablist" aria-label="Overview chart sections"/);
  assert.match(
    html,
    /id="overview-hub-tab-cost" type="button" role="tab" aria-selected="true" aria-controls="overview-hub-panel-cost" tabindex="0"/
  );
  assert.match(
    html,
    /id="overview-hub-tab-models" type="button" role="tab" aria-selected="false" aria-controls="overview-hub-panel-models" tabindex="-1"/
  );
  assert.match(
    html,
    /id="overview-hub-panel-cost" role="tabpanel" aria-labelledby="overview-hub-tab-cost" class="hub-tab-body"/
  );
  assert.match(
    html,
    /id="overview-hub-panel-models" role="tabpanel" aria-labelledby="overview-hub-tab-models" hidden="" class="hub-tab-body"/
  );

  const tabButtons = html.match(/<button[^>]*role="tab"[^>]*>/g) || [];
  assert.equal(tabButtons.length, 5);
  for (const key of ["matrix", "compare", "evolution"]) {
    assert.ok(html.includes(`id="model-explorer-tab-${key}"`));
    assert.ok(
      html.includes(
        `id="model-explorer-panel-${key}" role="tabpanel" aria-labelledby="model-explorer-tab-${key}"`
      )
    );
  }
  for (const btn of tabButtons) {
    assert.doesNotMatch(btn, /aria-pressed/);
  }
});

test("Overview ContextOrbit renders keyboard-accessible pause toggle safely during SSR", () => {
  const html = renderToStaticMarkup(
    React.createElement(Overview, { data: snapshot })
  );

  assert.match(html, /<div class="context-orbit">/);
  assert.doesNotMatch(html, /data-motion-paused="true"/);

  const toggleMatch = html.match(
    /<button[^>]*class="orbit-motion-toggle"[^>]*>[\s\S]*?<\/button>/
  );
  assert.ok(toggleMatch, "Expected ContextOrbit pause toggle button to render");

  const toggleHtml = toggleMatch[0];
  assert.match(toggleHtml, /type="button"/);
  assert.match(toggleHtml, /aria-pressed="false"/);
  assert.doesNotMatch(toggleHtml, /aria-label(?:ledby)?=/);
  assert.match(toggleHtml, /aria-hidden="true"/);
  assert.match(toggleHtml, />Pause orbit motion<\/button>$/);
  assert.doesNotMatch(toggleHtml, /\bdisabled\b/);

  const css = fs.readFileSync(
    path.join(__dirname, "../src/workspace-enhancements.css"),
    "utf8"
  );
  assert.match(
    css,
    /\.context-orbit\[data-motion-paused="true"\]\s+\.orbit-ring-outer,[\s\S]*?\.context-orbit\[data-motion-paused="true"\]\s+\.orbit-ring-inner,[\s\S]*?\.context-orbit\[data-motion-paused="true"\]\s+\.orbit-satellites,[\s\S]*?\.context-orbit\[data-motion-paused="true"\]\s+\.orbit-core-halo\s*\{[\s\S]*?animation-play-state:\s*paused;/
  );
});

test('Experiments renders WAI-ARIA tabs and tabpanels without aria-pressed on role="tab"', () => {
  const html = renderToStaticMarkup(
    React.createElement(Experiments, { data: snapshot })
  );

  assert.match(html, /role="tablist" aria-label="Experiment views"/);
  assert.match(
    html,
    /id="experiments-views-tab-runs" type="button" role="tab" aria-selected="true" aria-controls="experiments-views-panel-runs" tabindex="0"/
  );
  assert.match(
    html,
    /id="experiments-views-tab-quality" type="button" role="tab" aria-selected="false" aria-controls="experiments-views-panel-quality" tabindex="-1"/
  );
  assert.match(
    html,
    /id="experiments-views-panel-runs" role="tabpanel" aria-labelledby="experiments-views-tab-runs"/
  );
  assert.match(
    html,
    /id="experiments-views-panel-quality" role="tabpanel" aria-labelledby="experiments-views-tab-quality" hidden=""/
  );

  const tabButtons = html.match(/<button[^>]*role="tab"[^>]*>/g) || [];
  assert.equal(tabButtons.length, 2);
  for (const btn of tabButtons) {
    assert.doesNotMatch(btn, /aria-pressed/);
  }
});
