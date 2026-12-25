const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const INDEX_CSS_PATH = path.join(__dirname, "../src/index.css");
const ENHANCEMENTS_CSS_PATH = path.join(
  __dirname,
  "../src/workspace-enhancements.css"
);

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function stripComments(css) {
  return css.replace(/\/\*[\s\S]*?\*\//g, "");
}

function extractCssBlock(css, selector) {
  const withoutComments = stripComments(css);
  const pattern = new RegExp(
    `(?:^|\\n)\\s*${escapeRegExp(selector)}\\s*\\{([^}]*)\\}`,
    "m"
  );
  const match = withoutComments.match(pattern);
  assert.ok(match, `Expected CSS block for selector "${selector}"`);
  return match[1];
}

function extractMediaBlock(css, query) {
  const withoutComments = stripComments(css);
  const headerPattern = new RegExp(
    `@media\\s*${escapeRegExp(query)}\\s*\\{`,
    "m"
  );
  const match = headerPattern.exec(withoutComments);
  assert.ok(match, `Expected @media ${query} block`);

  let depth = 1;
  let index = match.index + match[0].length;
  while (index < withoutComments.length && depth > 0) {
    const ch = withoutComments[index];
    if (ch === "{") depth += 1;
    else if (ch === "}") depth -= 1;
    index += 1;
  }

  assert.equal(depth, 0, `Unclosed @media ${query} block`);
  return withoutComments.slice(match.index + match[0].length, index - 1);
}

function parseDeclarations(block) {
  const declarations = {};
  const pattern = /([a-z-]+)\s*:\s*([^;]+);/gi;
  let match;
  while ((match = pattern.exec(block)) !== null) {
    declarations[match[1].toLowerCase()] = match[2].trim();
  }
  return declarations;
}

test(".table-scroll establishes a containing block to trap sr-only spans inside the scroll region", () => {
  const indexCss = fs.readFileSync(INDEX_CSS_PATH, "utf8");
  const decls = parseDeclarations(extractCssBlock(indexCss, ".table-scroll"));

  assert.equal(decls["position"], "relative");
  assert.equal(decls["overflow-x"], "auto");
  assert.equal(decls["max-width"], "100%");
});

test(".ledger-toolbar-actions and its buttons constrain width and allow text wrapping", () => {
  const enhancementsCss = fs.readFileSync(ENHANCEMENTS_CSS_PATH, "utf8");

  const toolbarDecls = parseDeclarations(
    extractCssBlock(enhancementsCss, ".ledger-toolbar-actions")
  );
  assert.equal(toolbarDecls["min-width"], "0");
  assert.equal(toolbarDecls["max-width"], "100%");

  const buttonDecls = parseDeclarations(
    extractCssBlock(enhancementsCss, ".ledger-toolbar-actions .button")
  );
  assert.equal(buttonDecls["max-width"], "100%");
  assert.equal(buttonDecls["white-space"], "normal");
  assert.equal(buttonDecls["text-align"], "center");
});

test("narrow-viewport .button rules allow wrapping while base .button preserves 44px touch height", () => {
  const indexCss = fs.readFileSync(INDEX_CSS_PATH, "utf8");

  const baseButtonDecls = parseDeclarations(
    extractCssBlock(indexCss, ".button")
  );
  assert.equal(baseButtonDecls["min-height"], "44px");

  const mobileBlock = extractMediaBlock(indexCss, "(max-width: 767px)");
  const mobileButtonDecls = parseDeclarations(
    extractCssBlock(mobileBlock, ".button")
  );
  assert.equal(mobileButtonDecls["max-width"], "100%");
  assert.equal(mobileButtonDecls["white-space"], "normal");
  assert.equal(mobileButtonDecls["text-align"], "center");
});
