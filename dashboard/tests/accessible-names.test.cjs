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
  SrOnly,
  AccessibleLabel,
} = require("../src/components/workspace/SrOnly.tsx");
const { Shell } = require("../src/components/workspace/Shell.tsx");
const Simulator = require("../src/components/workspace/Simulator.tsx").default;
const Evidence = require("../src/components/workspace/Evidence.tsx").default;
const IterationLineage =
  require("../src/components/workspace/IterationLineage.tsx").default;
const { hydrateDashboardPayload } = require("../src/lib/hydrate.ts");
const snapshot = JSON.parse(
  fs.readFileSync(path.join(__dirname, "../public/data.json"), "utf8")
);

function decodeEntities(text) {
  return text
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#x27;|&#39;/g, "'");
}

function normalizeWhitespace(text) {
  return decodeEntities(text).replace(/\s+/g, " ").trim();
}

function stripTags(html) {
  return normalizeWhitespace(
    html.replace(/<svg\b[\s\S]*?<\/svg>/gi, "").replace(/<[^>]+>/g, "")
  );
}

function extractVisibleText(innerHtml) {
  const withoutSvgAndSrOnly = innerHtml
    .replace(/<svg\b[\s\S]*?<\/svg>/gi, "")
    .replace(
      /<span\b[^>]*class="[^"]*\bsr-only\b[^"]*"[^>]*>[\s\S]*?<\/span>/gi,
      ""
    );
  return stripTags(withoutSvgAndSrOnly);
}

function extractElements(html, tagName) {
  const regex = new RegExp(
    `<${tagName}\\b([^>]*)>([\\s\\S]*?)<\\/${tagName}>`,
    "gi"
  );
  const results = [];
  let match;
  while ((match = regex.exec(html)) !== null) {
    const attrs = match[1];
    const innerHtml = match[2];
    const ariaLabelMatch = attrs.match(/\baria-label="([^"]*)"/i);
    results.push({
      tag: tagName,
      attrs,
      innerHtml,
      ariaLabel: ariaLabelMatch ? decodeEntities(ariaLabelMatch[1]) : null,
      visibleText: extractVisibleText(innerHtml),
      fullText: stripTags(innerHtml),
    });
  }
  return results;
}

function assertNoLabelContentNameMismatch(html, componentName) {
  for (const tag of ["a", "button", "summary"]) {
    const elements = extractElements(html, tag);
    for (const el of elements) {
      if (!el.visibleText) {
        continue;
      }
      if (el.ariaLabel !== null) {
        const normalizedAria = normalizeWhitespace(el.ariaLabel).toLowerCase();
        const normalizedVisible = el.visibleText.toLowerCase();
        assert.ok(
          normalizedAria.includes(normalizedVisible),
          `${componentName}: <${tag}> sets aria-label="${el.ariaLabel}" which omits visible text "${el.visibleText}" (WCAG 2.5.3 / F96)`
        );
      }
    }
  }
}

test("SrOnly and AccessibleLabel render native visible text with separated sr-only suffix", () => {
  const srOnlyHtml = renderToStaticMarkup(
    React.createElement(SrOnly, { role: "status" }, "Updated")
  );
  assert.equal(
    srOnlyHtml,
    '<span class="sr-only" role="status">Updated</span>'
  );

  const labelHtml = renderToStaticMarkup(
    React.createElement(AccessibleLabel, {
      visible: "Simulate",
      srSuffix: "claude-3-5-sonnet",
    })
  );
  assert.equal(
    labelHtml,
    'Simulate<span class="sr-only"> claude-3-5-sonnet</span>'
  );
  assert.equal(stripTags(labelHtml), "Simulate claude-3-5-sonnet");

  const withoutSuffixHtml = renderToStaticMarkup(
    React.createElement(AccessibleLabel, { visible: "Export report" })
  );
  assert.equal(withoutSuffixHtml, "Export report");
});

test("Shell keeps visible text in accessible names for .lab-brand and .export-button", () => {
  const html = renderToStaticMarkup(
    React.createElement(
      Shell,
      {
        active: "overview",
        generatedAt: snapshot.generated_at,
        loading: false,
        canExport: true,
        onRefresh: () => {},
        onExport: () => {},
      },
      React.createElement("p", null, "Overview content")
    )
  );

  assertNoLabelContentNameMismatch(html, "Shell");

  const links = extractElements(html, "a");
  const brandLink = links.find((el) => el.attrs.includes('class="lab-brand"'));
  assert.ok(brandLink, "Expected .lab-brand link to render");
  assert.equal(
    brandLink.ariaLabel,
    null,
    ".lab-brand must not override accessible name with aria-label"
  );
  assert.equal(brandLink.visibleText, "AI-Lab Context, considered.");
  assert.equal(brandLink.fullText, "AI-Lab Context, considered. overview");
  assert.ok(brandLink.fullText.startsWith("AI-Lab Context, considered."));
  assert.ok(brandLink.fullText.includes("overview"));

  const buttons = extractElements(html, "button");
  const exportBtn = buttons.find((el) => el.attrs.includes("export-button"));
  assert.ok(exportBtn, "Expected .export-button to render");
  assert.equal(
    exportBtn.ariaLabel,
    null,
    ".export-button must not override accessible name with aria-label"
  );
  assert.equal(exportBtn.fullText, "Export report");

  // Icon-only controls retain their aria-label.
  const refreshBtn = buttons.find((el) => el.attrs.includes("refresh-button"));
  assert.ok(refreshBtn, "Expected .refresh-button to render");
  assert.equal(refreshBtn.ariaLabel, "Refresh data");
});

test("Simulator model toggle buttons use native visible text with sr-only model name and preserve aria-pressed", () => {
  const html = renderToStaticMarkup(
    React.createElement(Simulator, { data: snapshot })
  );

  assertNoLabelContentNameMismatch(html, "Simulator");

  const buttons = extractElements(html, "button");
  const modelButtons = buttons.filter(
    (el) => el.attrs.includes("aria-pressed=") && el.visibleText === "Simulate"
  );
  assert.ok(
    modelButtons.length > 0,
    "Expected at least one Simulator model toggle button"
  );

  for (const btn of modelButtons) {
    assert.equal(
      btn.ariaLabel,
      null,
      "Simulator toggle button must not set aria-label"
    );
    assert.match(btn.attrs, /aria-pressed="false"/);
    assert.match(
      btn.fullText,
      /^Simulate \S+/,
      "Accessible name must start with Simulate followed by a space and model name"
    );
  }
});

test("Evidence inspect summaries use native visible text with sr-only run id", () => {
  const html = renderToStaticMarkup(
    React.createElement(Evidence, { data: snapshot })
  );

  assertNoLabelContentNameMismatch(html, "Evidence");

  const summaries = extractElements(html, "summary");
  assert.ok(
    summaries.length > 0,
    "Expected at least one Evidence inspect summary"
  );

  for (const summary of summaries) {
    assert.equal(
      summary.ariaLabel,
      null,
      "Evidence inspect summary must not set aria-label"
    );
    assert.equal(summary.visibleText, "Inspect");
    assert.match(summary.fullText, /^Inspect run \d+$/);
  }
});

test("IterationLineage bar rows keep native visible text leading and expose sr-only token breakdown", () => {
  const hydrated = hydrateDashboardPayload(snapshot);
  const html = renderToStaticMarkup(
    React.createElement(IterationLineage, { data: hydrated })
  );

  assertNoLabelContentNameMismatch(html, "IterationLineage");

  const buttons = extractElements(html, "button");
  const barButtons = buttons.filter((el) =>
    el.attrs.includes('class="lineage-bar-row')
  );
  assert.ok(
    barButtons.length > 0,
    "Expected at least one .lineage-bar-row button"
  );

  for (const btn of barButtons) {
    assert.equal(
      btn.ariaLabel,
      null,
      ".lineage-bar-row must not override accessible name with aria-label"
    );
    assert.match(
      btn.innerHtml,
      /<div class="lineage-bar-track"[^>]*aria-hidden="true">/,
      ".lineage-bar-track must be hidden from assistive technologies"
    );
    assert.match(
      btn.fullText,
      /Fresh input [\d,]+ \(\d+\.\d%\), Cache read [\d,]+ \(\d+\.\d%\), Output [\d,]+ \(\d+\.\d%\)\./,
      "Accessible name must expose formatted Fresh input, Cache read, and Output counts and shares"
    );
    assert.ok(
      btn.fullText.startsWith(btn.visibleText.split(" ")[0]),
      "Accessible name must begin with native visible text"
    );
  }
});
