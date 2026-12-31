import { taskRevisionKey, taskRevisionResolved } from "./benchmarkVersions";
import type { RunRecord } from "../types";
import { finite } from "./workspace";
import { isPricedRun } from "./analytics";
import type { LineagePoint } from "./lineage";
import {
  formatCurrency,
  formatDecimal,
  formatPercent,
  formatTokens,
} from "./formatters";

export const versions = [
  ["baseline", "Baseline", "Plain prompt"],
  ["icm_v1", "ICM v1", "Five stages"],
  ["icm_lite", "ICM-Lite", "Single stage"],
  ["icm_v2", "ICM v2", "AST context"],
  ["icm_v3", "ICM v3", "Batched tools"],
  ["icm_staged", "ICM Staged", "Split sessions"],
] as const;

export function average(values: (number | null | undefined)[]) {
  const recorded = values.filter(finite);
  return recorded.length
    ? recorded.reduce((a, b) => a + b, 0) / recorded.length
    : null;
}
export const matrixMetrics = [
  {
    label: "Verified pass rate",
    read: (p: LineagePoint) => (finite(p.pass_rate) ? p.pass_rate * 100 : null),
    format: formatPercent,
  },
  {
    label: "Cost per verified pass",
    read: (p: LineagePoint) =>
      p.priced_n_runs ? p.cost_per_passing_patch_usd : null,
    format: formatCurrency,
  },
  {
    label: "Tokens per run",
    read: (_p: LineagePoint, runs: RunRecord[]) =>
      average(runs.map((r) => r.total_tokens)),
    format: formatTokens,
  },
  {
    label: "Tool calls per run",
    read: (p: LineagePoint) => p.mean_tools,
    format: formatDecimal,
  },
  {
    label: "Cache hit rate",
    read: (p: LineagePoint) =>
      finite(p.mean_cache_hit_ratio) ? p.mean_cache_hit_ratio * 100 : null,
    format: formatPercent,
  },
  {
    label: "Sample size",
    read: (p: LineagePoint) => p.n_runs,
    format: formatTokens,
  },
  {
    label: "Tool calls per verified pass",
    read: (_p: LineagePoint, runs: RunRecord[]) => {
      const recorded = runs.filter((r) => finite(r.tool_calls_count));
      const passes = recorded.filter(
        (r) => r.verification_status === "passed"
      ).length;
      return passes
        ? recorded.reduce((sum, r) => sum + (r.tool_calls_count ?? 0), 0) /
            passes
        : null;
    },
    format: formatDecimal,
  },
];

export const signals = [
  {
    label: "Tokens",
    read: (r: RunRecord) => r.total_tokens,
    fmt: formatTokens,
  },
  {
    label: "Tools",
    read: (r: RunRecord) => r.tool_calls_count,
    fmt: formatDecimal,
  },
  {
    label: "Time (s)",
    read: (r: RunRecord) => r.duration_seconds,
    fmt: formatDecimal,
  },
  {
    label: "Cost",
    read: (r: RunRecord) => (isPricedRun(r) ? r.cost_usd : null),
    fmt: formatCurrency,
  },
  {
    label: "Cache %",
    read: (r: RunRecord) => {
      const a = r.input_tokens,
        b = r.cache_read_tokens;
      return finite(a) && finite(b) && a + b > 0 ? (100 * b) / (a + b) : null;
    },
    fmt: formatPercent,
  },
];
type Signal = (typeof signals)[number];
export function correlation(runs: RunRecord[], a: Signal, b: Signal) {
  let n = 0,
    mx = 0,
    my = 0,
    xx = 0,
    yy = 0,
    xy = 0;
  for (const r of runs) {
    const x = a.read(r),
      y = b.read(r);
    if (!finite(x) || !finite(y)) continue;
    n++;
    const dx = x - mx,
      dy = y - my;
    mx += dx / n;
    my += dy / n;
    xx += dx * (x - mx);
    yy += dy * (y - my);
    xy += dx * (y - my);
  }
  const raw = n >= 3 && xx > 0 && yy > 0 ? xy / Math.sqrt(xx * yy) : null;
  return { n, value: finite(raw) ? Math.max(-1, Math.min(1, raw)) : null };
}
export function histogram(input: (number | null | undefined)[], count = 12) {
  const values = input.filter(finite).sort((a, b) => a - b);
  if (!values.length) return null;
  const low = values[0],
    high = values[values.length - 1];
  const bins = Array<number>(high === low ? 1 : count).fill(0);
  const step = (high - low) / bins.length;
  for (const v of values)
    bins[step ? Math.min(bins.length - 1, Math.floor((v - low) / step)) : 0]++;
  const middle = Math.floor(values.length / 2);
  const median =
    values.length % 2
      ? values[middle]
      : (values[middle - 1] + values[middle]) / 2;
  return { low, high, median, step, bins, n: values.length };
}

// Each axis uses only tasks with a recorded value for both models.
// The percentage chart is descriptive, never an inferred model ranking.
export function compareModels(left: RunRecord[], right: RunRecord[]) {
  const pair = (read: (r: RunRecord) => number | null | undefined) => {
    const groups = [left, right].map((rows) => {
      const byTask = new Map<string, number[]>();
      for (const row of rows) {
        const v = read(row);
        if (!taskRevisionResolved(row) || !finite(v)) continue;
        const id = taskRevisionKey(row);
        const list = byTask.get(id) ?? [];
        list.push(v);
        byTask.set(id, list);
      }
      return byTask;
    });
    const common = [...groups[0].keys()].filter((id) => groups[1].has(id));
    const samples = groups.map((group) =>
      common.flatMap((id) => group.get(id) ?? [])
    );
    return {
      tasks: common.length,
      values: samples.map(average),
      counts: samples.map((s) => s.length),
    };
  };
  const costPasses = pair((r) =>
    isPricedRun(r) ? Number(r.verification_status === "passed") : null
  );
  const costs = pair((r) => (isPricedRun(r) ? r.cost_usd : null));
  return [
    {
      label: "Pass rate",
      fmt: formatPercent,
      ...pair((r) => (r.verification_status === "passed" ? 100 : 0)),
    },
    ...signals.map((s) => ({ label: s.label, fmt: s.fmt, ...pair(s.read) })),
    {
      ...costs,
      label: "Cost / pass",
      fmt: formatCurrency,
      values: costs.values.map((v, i) => {
        const rate = costPasses.values[i];
        return finite(v) && finite(rate) && rate > 0 ? v / rate : null;
      }),
    },
  ];
}
