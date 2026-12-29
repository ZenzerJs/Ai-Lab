const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const INDEX_CSS_PATH = path.join(__dirname, "../src/index.css");
const ENHANCEMENTS_CSS_PATH = path.join(
  __dirname,
  "../src/workspace-enhancements.css"
);

const SURFACE_TOKENS = ["--paper", "--canvas", "--subtle"];
const WCAG_AA_NON_TEXT_RATIO = 3.0;

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function extractCssBlock(css, selector) {
  const withoutComments = css
    .replace(/\r\n/g, "\n")
    .replace(/\/\*[\s\S]*?\*\//g, "");
  const pattern = new RegExp(
    `(?:^|\\n)\\s*${escapeRegExp(selector)}\\s*\\{([^}]*)\\}`,
    "m"
  );
  const match = withoutComments.match(pattern);
  assert.ok(match, `Expected CSS block for selector "${selector}"`);
  return match[1];
}

function parseCustomProperties(block) {
  const tokens = {};
  const declarationPattern = /(--[a-z0-9-]+)\s*:\s*([^;]+);/gi;
  let match;
  while ((match = declarationPattern.exec(block)) !== null) {
    tokens[match[1]] = match[2].trim();
  }
  return tokens;
}

function parseHexColor(hex) {
  const normalized = hex.trim().toLowerCase();
  const shortMatch = /^#([0-9a-f]{3})$/.exec(normalized);
  if (shortMatch) {
    const [r, g, b] = shortMatch[1]
      .split("")
      .map((ch) => parseInt(ch + ch, 16));
    return [r, g, b];
  }
  const fullMatch = /^#([0-9a-f]{6})$/.exec(normalized);
  if (fullMatch) {
    const raw = fullMatch[1];
    return [
      parseInt(raw.slice(0, 2), 16),
      parseInt(raw.slice(2, 4), 16),
      parseInt(raw.slice(4, 6), 16),
    ];
  }
  throw new Error(`Unsupported hex color format: "${hex}"`);
}

function relativeLuminance(hex) {
  const [r, g, b] = parseHexColor(hex).map((channel) => {
    const srgb = channel / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(foregroundHex, backgroundHex) {
  const l1 = relativeLuminance(foregroundHex);
  const l2 = relativeLuminance(backgroundHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

test("light-mode --control-border and --control-border-hover meet WCAG 2.2 SC 1.4.11 without altering --line", () => {
  const indexCss = fs.readFileSync(INDEX_CSS_PATH, "utf8");
  const lightTokens = parseCustomProperties(extractCssBlock(indexCss, ":root"));

  assert.equal(lightTokens["--line"].toLowerCase(), "#e5e8f0");
  assert.equal(lightTokens["--control-border"].toLowerCase(), "#7a8499");
  assert.equal(lightTokens["--control-border-hover"].toLowerCase(), "#525d73");

  for (const token of [
    "--control-border",
    "--control-border-hover",
    "--iris",
  ]) {
    for (const surface of SURFACE_TOKENS) {
      const ratio = contrastRatio(lightTokens[token], lightTokens[surface]);
      assert.ok(
        ratio >= WCAG_AA_NON_TEXT_RATIO,
        `Expected light-mode ${token} (${lightTokens[token]}) on ${surface} (${lightTokens[surface]}) >= ${WCAG_AA_NON_TEXT_RATIO}:1, got ${ratio.toFixed(2)}:1`
      );
    }
  }
});

test("dark-mode --control-border and --control-border-hover meet WCAG 2.2 SC 1.4.11 without altering --line", () => {
  const enhancementsCss = fs.readFileSync(ENHANCEMENTS_CSS_PATH, "utf8");
  const darkTokens = parseCustomProperties(
    extractCssBlock(enhancementsCss, ':root[data-theme="dark"]')
  );

  assert.equal(darkTokens["--line"].toLowerCase(), "#40364b");
  assert.equal(darkTokens["--control-border"].toLowerCase(), "#827791");
  assert.equal(darkTokens["--control-border-hover"].toLowerCase(), "#b8afbf");

  for (const token of [
    "--control-border",
    "--control-border-hover",
    "--iris",
  ]) {
    for (const surface of SURFACE_TOKENS) {
      const ratio = contrastRatio(darkTokens[token], darkTokens[surface]);
      assert.ok(
        ratio >= WCAG_AA_NON_TEXT_RATIO,
        `Expected dark-mode ${token} (${darkTokens[token]}) on ${surface} (${darkTokens[surface]}) >= ${WCAG_AA_NON_TEXT_RATIO}:1, got ${ratio.toFixed(2)}:1`
      );
    }
  }
});

test("shared form control rules apply --control-border, hover/focus-visible states, global focus outline, and forced-colors", () => {
  const indexCss = fs.readFileSync(INDEX_CSS_PATH, "utf8");

  const focusBlock = extractCssBlock(indexCss, ":focus-visible");
  assert.match(focusBlock, /outline:\s*2px\s+solid\s+var\(--iris\)/);
  assert.match(focusBlock, /outline-offset:\s*2px/);

  const baseControlBlock = extractCssBlock(
    indexCss,
    "input,\nselect,\ntextarea"
  );
  assert.match(
    baseControlBlock,
    /border:\s*1px\s+solid\s+var\(--control-border\)/
  );

  const hoverControlBlock = extractCssBlock(
    indexCss,
    "input:hover,\nselect:hover,\ntextarea:hover"
  );
  assert.match(
    hoverControlBlock,
    /border-color:\s*var\(--control-border-hover\)/
  );

  const focusControlBlock = extractCssBlock(
    indexCss,
    "input:focus-visible,\nselect:focus-visible,\ntextarea:focus-visible"
  );
  assert.match(focusControlBlock, /border-color:\s*var\(--iris\)/);

  assert.match(
    indexCss,
    /@media\s*\(forced-colors:\s*active\)\s*\{[\s\S]*border-color:\s*ButtonText;[\s\S]*outline-color:\s*Highlight;/
  );
});
