const assert = require("node:assert/strict");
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
  DEFAULT_DOCUMENT_TITLE,
  HASH_PARAMS_CHANGE_EVENT,
  ROUTE_META,
  destinations,
  formatDocumentTitle,
  readDestination,
  readRouteContext,
  writeHashParams,
} = require("../src/lib/workspace.ts");
const { useDocumentTitle } = require("../src/hooks/useDocumentTitle.ts");
const { Shell } = require("../src/components/workspace/Shell.tsx");

function withMockWindow(mockWindow, fn) {
  const prevWindow = global.window;
  global.window = mockWindow;
  try {
    return fn();
  } finally {
    if (prevWindow === undefined) {
      delete global.window;
    } else {
      global.window = prevWindow;
    }
  }
}

test("ROUTE_META defines label and titleTemplate for every destination", () => {
  assert.deepEqual(Object.keys(ROUTE_META).sort(), [...destinations].sort());
  for (const dest of destinations) {
    assert.ok(ROUTE_META[dest].label.length > 0);
    assert.ok(ROUTE_META[dest].titleTemplate.includes("{title}"));
    assert.ok(ROUTE_META[dest].titleTemplate.endsWith("— AI-Lab"));
  }
});

test("formatDocumentTitle formats base routes, optional context, and safe fallback", () => {
  assert.equal(formatDocumentTitle("overview"), "Overview — AI-Lab");
  assert.equal(formatDocumentTitle("tasks"), "Experiments — AI-Lab");
  assert.equal(formatDocumentTitle("analytics"), "Deep analytics — AI-Lab");
  assert.equal(formatDocumentTitle("simulator"), "Model simulator — AI-Lab");
  assert.equal(formatDocumentTitle("sandboxes"), "Sandboxes — AI-Lab");
  assert.equal(formatDocumentTitle("audit"), "Evidence ledger — AI-Lab");

  assert.equal(
    formatDocumentTitle("overview", "gemini-3.8-flash-low"),
    "Overview: gemini-3.8-flash-low — AI-Lab"
  );
  assert.equal(
    formatDocumentTitle("audit", "  Unpriced runs  "),
    "Evidence ledger: Unpriced runs — AI-Lab"
  );
  assert.equal(formatDocumentTitle("tasks", "   "), "Experiments — AI-Lab");
  assert.equal(formatDocumentTitle("tasks", null), "Experiments — AI-Lab");

  assert.equal(formatDocumentTitle("nonexistent"), DEFAULT_DOCUMENT_TITLE);
  assert.equal(formatDocumentTitle(undefined), DEFAULT_DOCUMENT_TITLE);
  assert.equal(DEFAULT_DOCUMENT_TITLE, "AI-Lab — Context, considered.");
});

test("unknown hash fragments resolve to overview and Overview — AI-Lab title", () => {
  withMockWindow({ location: { hash: "#unknown-route" } }, () => {
    const dest = readDestination();
    assert.equal(dest, "overview");
    assert.equal(
      formatDocumentTitle(dest, readRouteContext(dest)),
      "Overview — AI-Lab"
    );
  });

  withMockWindow({ location: { hash: "" } }, () => {
    const dest = readDestination();
    assert.equal(dest, "overview");
    assert.equal(
      formatDocumentTitle(dest, readRouteContext(dest)),
      "Overview — AI-Lab"
    );
  });
});

test("readRouteContext extracts cohort, unpriced, and tab qualifiers", () => {
  assert.equal(
    readRouteContext(
      "overview",
      new URLSearchParams("cohort=gemini-3.8-flash-low")
    ),
    "gemini-3.8-flash-low"
  );
  assert.equal(
    readRouteContext("overview", new URLSearchParams("unpriced=1")),
    "Unpriced cohorts"
  );
  assert.equal(
    readRouteContext("audit", new URLSearchParams("unpriced=1")),
    "Unpriced runs"
  );
  assert.equal(
    readRouteContext("tasks", new URLSearchParams("tab=quality")),
    "quality"
  );
  assert.equal(readRouteContext("tasks", new URLSearchParams("")), null);
});

test("writeHashParams updates hash via replaceState and dispatches change event", () => {
  const events = [];
  const replaced = [];
  const mockWindow = {
    location: { hash: "#overview" },
    history: {
      replaceState(_state, _title, url) {
        replaced.push(url);
        mockWindow.location.hash = url;
      },
    },
    dispatchEvent(event) {
      events.push(event.type);
    },
  };

  withMockWindow(mockWindow, () => {
    writeHashParams("overview", { cohort: "gemini-3.8-flash-low" });
  });

  assert.deepEqual(replaced, ["#overview?cohort=gemini-3.8-flash-low"]);
  assert.deepEqual(events, [HASH_PARAMS_CHANGE_EVENT]);
});

test("useDocumentTitle returns formatted title cleanly during SSR", () => {
  let renderedTitle = "";
  function Probe({ route, context }) {
    renderedTitle = useDocumentTitle(route, context);
    return React.createElement("span", null, renderedTitle);
  }

  const html = renderToStaticMarkup(
    React.createElement(Probe, { route: "audit", context: "Unpriced runs" })
  );
  assert.equal(renderedTitle, "Evidence ledger: Unpriced runs — AI-Lab");
  assert.equal(html, "<span>Evidence ledger: Unpriced runs — AI-Lab</span>");
});

test("Shell renders ROUTE_META labels and a separate empty route-announcer live region on initial load", () => {
  const prevDocument = global.document;
  global.document = {
    documentElement: { dataset: { theme: "light" } },
    title: "",
  };
  let html = "";
  try {
    html = renderToStaticMarkup(
      React.createElement(
        Shell,
        {
          active: "audit",
          generatedAt: "2026-12-01T00:00:00Z",
          loading: false,
          canExport: true,
          onRefresh: () => {},
          onExport: () => {},
        },
        React.createElement("p", null, "Ledger content")
      )
    );
  } finally {
    if (prevDocument === undefined) {
      delete global.document;
    } else {
      global.document = prevDocument;
    }
  }

  for (const dest of destinations) {
    assert.ok(
      html.includes(`<span>${ROUTE_META[dest].label}</span>`),
      `Sidebar nav should render ROUTE_META label for ${dest}`
    );
  }
  assert.match(html, /<strong>Evidence ledger<\/strong>/);

  // Export status region and dedicated route announcer region must both exist and be separate.
  assert.match(html, /<span class="sr-only" role="status"><\/span>/);
  assert.match(
    html,
    /<span class="sr-only" role="status" aria-atomic="true" data-testid="route-announcer"><\/span>/
  );
});
