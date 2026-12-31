const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");

const INDEX_CSS_PATH = path.join(__dirname, "../src/index.css");
const ENHANCEMENTS_CSS_PATH = path.join(
  __dirname,
  "../src/workspace-enhancements.css"
);

const REQUIRED_TOKENS = [
  "--sea",
  "--paper",
  "--canvas",
  "--subtle",
  "--sea-soft",
  "--iris-soft",
];

const SURFACE_TOKENS = [
  "--paper",
  "--canvas",
  "--subtle",
  "--sea-soft",
  "--iris-soft",
];

const WCAG_AA_NORMAL_TEXT_RATIO = 4.5;

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function extractCssBlock(css, selector) {
  const withoutComments = css.replace(/\/\*[\s\S]*?\*\//g, "");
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

test("light-mode --sea meets WCAG AA 4.5:1 contrast across all light surfaces", () => {
  const indexCss = fs.readFileSync(INDEX_CSS_PATH, "utf8");
  const lightTokens = parseCustomProperties(extractCssBlock(indexCss, ":root"));

  for (const token of REQUIRED_TOKENS) {
    assert.ok(
      lightTokens[token],
      `Missing light-mode token ${token} in index.css`
    );
  }

  for (const surface of SURFACE_TOKENS) {
    const ratio = contrastRatio(lightTokens["--sea"], lightTokens[surface]);
    assert.ok(
      ratio >= WCAG_AA_NORMAL_TEXT_RATIO,
      `Expected light-mode --sea (${lightTokens["--sea"]}) on ${surface} (${lightTokens[surface]}) to have >= ${WCAG_AA_NORMAL_TEXT_RATIO}:1 contrast, got ${ratio.toFixed(2)}:1`
    );
  }
});

test("dark-mode --sea remains isolated and meets WCAG AA 4.5:1 contrast across all dark surfaces", () => {
  const enhancementsCss = fs.readFileSync(ENHANCEMENTS_CSS_PATH, "utf8");
  const darkTokens = parseCustomProperties(
    extractCssBlock(enhancementsCss, ':root[data-theme="dark"]')
  );

  for (const token of REQUIRED_TOKENS) {
    assert.ok(
      darkTokens[token],
      `Missing dark-mode token ${token} in workspace-enhancements.css`
    );
  }

  assert.equal(darkTokens["--sea"].toLowerCase(), "#67d2ae");
  assert.equal(darkTokens["--iris-soft"].toLowerCase(), "#342a46");
  assert.equal(darkTokens["--sea-soft"].toLowerCase(), "#20352f");

  for (const surface of SURFACE_TOKENS) {
    const ratio = contrastRatio(darkTokens["--sea"], darkTokens[surface]);
    assert.ok(
      ratio >= WCAG_AA_NORMAL_TEXT_RATIO,
      `Expected dark-mode --sea (${darkTokens["--sea"]}) on ${surface} (${darkTokens[surface]}) to have >= ${WCAG_AA_NORMAL_TEXT_RATIO}:1 contrast, got ${ratio.toFixed(2)}:1`
    );
  }
});
