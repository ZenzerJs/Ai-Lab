// npm runs this file from dashboard/. A full clone is already used by CI.
import { execFileSync } from "node:child_process";
import { lstat, readFile, writeFile } from "node:fs/promises";
import * as prettier from "prettier";

const git = (...args) => execFileSync("git", args, { encoding: "utf8" });
const baseRef = process.env.FORMAT_BASE || "origin/main";
const base = /^0+$/.test(baseRef)
  ? execFileSync("git", ["hash-object", "-t", "tree", "--stdin"], {
      input: "",
      encoding: "utf8",
    }).trim()
  : git("merge-base", "HEAD", baseRef).trim();
const files = new Set([
  ...git(
    "diff",
    "--relative",
    "--name-only",
    "--diff-filter=ACMRT",
    "-z",
    base,
    "--",
    "."
  ).split("\0"),
  ...git("ls-files", "--others", "--exclude-standard", "-z", "--", ".").split(
    "\0"
  ),
]);

const write = process.argv.includes("--write");
let checked = 0;
for (const file of [...files].sort()) {
  if (!file || !(await lstat(file)).isFile()) continue;
  const info = await prettier.getFileInfo(file, {
    ignorePath: ".prettierignore",
  });
  if (info.ignored || !info.inferredParser) continue;
  const input = await readFile(file, "utf8");
  const options =
    (await prettier.resolveConfig(file, { editorconfig: true })) || {};
  checked++;
  let output;
  try {
    output = await prettier.format(input, { ...options, filepath: file });
  } catch (error) {
    console.error(`Cannot format ${JSON.stringify(file)}: ${error.message}`);
    process.exitCode = 1;
    continue;
  }
  if (input === output) continue;
  if (write) await writeFile(file, output);
  else {
    console.error(`Formatting drift: ${JSON.stringify(file)}`);
    process.exitCode = 1;
  }
}
console.log(`Checked ${checked} changed dashboard file(s).`);
