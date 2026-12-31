import { taskRevisionKey, taskRevisionResolved } from "./benchmarkVersions";
import type { RunRecord } from "../types";
import { isPricedRun } from "./analytics";
import type { LineageModelCohort, buildRunDerivedSupplement } from "./lineage";
import { finite } from "./workspace";

export type BenchmarkSuiteId =
  "all" | "core_21" | "hard_multi" | "large_staged";

export interface BenchmarkSuiteDef {
  id: BenchmarkSuiteId;
  label: string;
  shortLabel: string;
  description: string;
}

export const CORE_21_TASK_IDS = new Set<string>([
  "BENCH-007",
  "BENCH-008",
  "BENCH-014",
  "BENCH-017",
  "BENCH-018",
  "BENCH-021",
  "BENCH-023",
  "BENCH-024",
  "BENCH-025",
  "BENCH-026",
  "BENCH-029",
  "BENCH-030",
  "BENCH-031",
  "BENCH-032",
  "BENCH-034",
  "BENCH-035",
  "BENCH-036",
  "BENCH-037",
  "BENCH-038",
  "BENCH-039",
  "BENCH-040",
]);

export const BENCHMARK_SUITES: readonly BenchmarkSuiteDef[] = [
  {
    id: "all",
    label: "All matched",
    shortLabel: "All",
    description: "Every recorded live benchmark task in this snapshot.",
  },
  {
    id: "core_21",
    label: "Core-21 (600s)",
    shortLabel: "Core-21",
    description:
      "The 21 fair-budget (600s) multi-file tasks shared across Neon CLI and Neon High.",
  },
  {
    id: "hard_multi",
    label: "Hard multi-file (21–34)",
    shortLabel: "Hard 21–34",
    description:
      "High-difficulty multi-file engineering suites where pass rates separate workflows.",
  },
  {
    id: "large_staged",
    label: "Large multi-stage (35–40)",
    shortLabel: "Large 35–40",
    description:
      "15–51 file suites exercising all three auto-v3 tiers across 4 priced models.",
  },
];

function benchNumber(taskId: string | undefined | null): number | null {
  if (!taskId) return null;
  const match = /^BENCH-(\d+)$/i.exec(taskId.trim());
  return match ? Number.parseInt(match[1], 10) : null;
}

export function matchesBenchmarkSuite(
  taskId: string | undefined | null,
  suite: BenchmarkSuiteId
): boolean {
  if (suite === "all") return true;
  if (!taskId) return false;
  if (suite === "core_21") return CORE_21_TASK_IDS.has(taskId);
  const num = benchNumber(taskId);
  if (num === null) return false;
  if (suite === "hard_multi") return num >= 21 && num <= 34;
  if (suite === "large_staged") return num >= 35 && num <= 40;
  return true;
}

export function filterRunsBySuite(
  runs: RunRecord[] | undefined,
  suite: BenchmarkSuiteId
): RunRecord[] {
  const list = runs || [];
  if (suite === "all") return list;
  return list.filter((run) => matchesBenchmarkSuite(run.task_id, suite));
}

export function benchmarkSuiteDef(id: BenchmarkSuiteId): BenchmarkSuiteDef {
  return (
    BENCHMARK_SUITES.find((suite) => suite.id === id) ?? BENCHMARK_SUITES[0]
  );
}

/**
 * Deterministic `auto-v3` tier assignment matching `scripts/complexity_router.py`
 * across BENCH-001..BENCH-040:
 * - BENCH-038..040 (multi-stage 16-file and 51-file workspaces) -> icm_staged
 * - BENCH-035..037 (15-file single-stage workspaces) -> icm_v3
 * - BENCH-001..034 (<=12-file workspaces) -> icm_lite
 */
export function autoV3ExpectedArm(
  taskId: string | undefined | null
): "icm_lite" | "icm_v3" | "icm_staged" {
  const num = benchNumber(taskId);
  if (num !== null) {
    if (num >= 38 && num <= 40) return "icm_staged";
    if (num >= 35 && num <= 37) return "icm_v3";
    if (num >= 1 && num <= 34) return "icm_lite";
  }
  return "icm_v3";
}

export interface AutoV3StrategySummary {
  id: "baseline" | "auto_v3" | "always_v3";
  label: string;
  runs: number;
  passed: number;
  passRate: number | null;
  pricedRuns: number;
  pricedPassed: number;
  totalUsd: number;
  costPerPass: number | null;
  meanDuration: number | null;
}

export interface AutoV3RouterEvaluation {
  matchedSeries: number;
  pricedSeries: number;
  tierSeriesCounts: Record<"icm_lite" | "icm_v3" | "icm_staged", number>;
  strategies: Record<
    "baseline" | "auto_v3" | "always_v3",
    AutoV3StrategySummary
  >;
  autoCostPerPassDeltaPct: number | null;
  autoPassDeltaPp: number | null;
  v3CostPerPassDeltaPct: number | null;
  v3PassDeltaPp: number | null;
}

function summarizeStrategy(
  id: "baseline" | "auto_v3" | "always_v3",
  label: string,
  runs: RunRecord[]
): AutoV3StrategySummary {
  const passed = runs.filter((r) => r.verification_status === "passed").length;
  const passRate = runs.length > 0 ? (passed / runs.length) * 100 : null;
  const priced = runs.filter(isPricedRun);
  const pricedPassed = priced.filter(
    (r) => r.verification_status === "passed"
  ).length;
  const totalUsd = priced.reduce(
    (sum, r) => sum + (finite(r.cost_usd) ? r.cost_usd : 0),
    0
  );
  const costPerPass = pricedPassed > 0 ? totalUsd / pricedPassed : null;
  const durations = runs.map((r) => r.duration_seconds).filter(finite);
  const meanDuration = durations.length
    ? durations.reduce((sum, d) => sum + d, 0) / durations.length
    : null;
  return {
    id,
    label,
    runs: runs.length,
    passed,
    passRate,
    pricedRuns: priced.length,
    pricedPassed,
    totalUsd,
    costPerPass,
    meanDuration,
  };
}

/**
 * Empirically evaluates the deterministic `auto-v3` router against Always-Baseline
 * and Always-ICM-v3 strictly on live (task_id, model) series that recorded all
 * three required arms (`baseline`, the `auto-v3` routed arm, and `icm_v3`).
 */
export function evaluateAutoV3Router(
  runs: RunRecord[] | undefined
): AutoV3RouterEvaluation {
  const bySeries = new Map<string, RunRecord[]>();
  for (const run of runs || []) {
    if (
      run.source_kind !== "live" ||
      Boolean(run.is_simulation) ||
      !run.task_id ||
      !taskRevisionResolved(run) ||
      !run.model
    ) {
      continue;
    }
    const key = `${taskRevisionKey(run)}::${run.model}`;
    const list = bySeries.get(key) || [];
    list.push(run);
    bySeries.set(key, list);
  }

  let matchedSeries = 0;
  let pricedSeries = 0;
  const tierSeriesCounts: Record<"icm_lite" | "icm_v3" | "icm_staged", number> =
    {
      icm_lite: 0,
      icm_v3: 0,
      icm_staged: 0,
    };
  const baseRuns: RunRecord[] = [];
  const autoRuns: RunRecord[] = [];
  const v3Runs: RunRecord[] = [];

  for (const group of bySeries.values()) {
    const taskId = group[0].task_id;
    const routedArm = autoV3ExpectedArm(taskId);
    const b = group.filter((r) => r.arm === "baseline");
    const routed = group.filter((r) => r.arm === routedArm);
    const v3 = group.filter((r) => r.arm === "icm_v3");
    if (!b.length || !routed.length || !v3.length) continue;

    matchedSeries += 1;
    tierSeriesCounts[routedArm] += 1;
    baseRuns.push(...b);
    autoRuns.push(...routed);
    v3Runs.push(...v3);

    if (
      b.some(isPricedRun) &&
      routed.some(isPricedRun) &&
      v3.some(isPricedRun)
    ) {
      pricedSeries += 1;
    }
  }

  const baseline = summarizeStrategy("baseline", "Always Baseline", baseRuns);
  const auto_v3 = summarizeStrategy("auto_v3", "Auto-v3 Router", autoRuns);
  const always_v3 = summarizeStrategy("always_v3", "Always ICM v3", v3Runs);

  const deltaPct = (base: number | null, cand: number | null): number | null =>
    base != null && base > 0 && cand != null
      ? ((cand - base) / base) * 100
      : null;

  return {
    matchedSeries,
    pricedSeries,
    tierSeriesCounts,
    strategies: { baseline, auto_v3, always_v3 },
    autoCostPerPassDeltaPct: deltaPct(
      baseline.costPerPass,
      auto_v3.costPerPass
    ),
    autoPassDeltaPp:
      baseline.passRate != null && auto_v3.passRate != null
        ? auto_v3.passRate - baseline.passRate
        : null,
    v3CostPerPassDeltaPct: deltaPct(
      baseline.costPerPass,
      always_v3.costPerPass
    ),
    v3PassDeltaPp:
      baseline.passRate != null && always_v3.passRate != null
        ? always_v3.passRate - baseline.passRate
        : null,
  };
}

export interface HeadToHeadPreset {
  id: string;
  label: string;
  detail: string;
  modelA: string;
  modelB: string;
  version: string;
  suite: BenchmarkSuiteId;
}

export interface ResolvedHeadToHeadPreset extends HeadToHeadPreset {
  sharedTasks: number;
}

export const HEAD_TO_HEAD_PRESETS: readonly HeadToHeadPreset[] = [
  {
    id: "neon-harness",
    label: "Neon High vs Neon CLI",
    detail: "agy vs gemini CLI on shared Core-21 tasks",
    modelA: "gemini-4-neon-high",
    modelB: "gemini-4-neon",
    version: "icm_v3",
    suite: "core_21",
  },
  {
    id: "neon-vs-sonnet",
    label: "Neon High vs Sonnet 5.5",
    detail: "Cross-provider frontier on BENCH-035..040",
    modelA: "gemini-4-neon-high",
    modelB: "claude-sonnet-5-5-low",
    version: "icm_v3",
    suite: "large_staged",
  },
  {
    id: "neon-vs-hydrogen",
    label: "Neon High vs Hydrogen",
    detail: "High vs fast Gemini tier scaling",
    modelA: "gemini-4-neon-high",
    modelB: "gemini-4-hydrogen-low",
    version: "icm_v3",
    suite: "all",
  },
  {
    id: "hydrogen-vs-sonnet",
    label: "Hydrogen vs Sonnet 5.5",
    detail: "Low-latency tiers on BENCH-035..040",
    modelA: "gemini-4-hydrogen-low",
    modelB: "claude-sonnet-5-5-low",
    version: "icm_v3",
    suite: "large_staged",
  },
];

type Groups = ReturnType<typeof buildRunDerivedSupplement>;

/**
 * Filter curated head-to-head presets to pairs that exist in the current cohorts
 * and share at least one task for their workflow version (falling back to baseline).
 */
export function resolveHeadToHeadPresets(
  cohorts: LineageModelCohort[],
  groups: Groups
): ResolvedHeadToHeadPreset[] {
  const available = new Set(cohorts.map((c) => c.model));
  const resolved: ResolvedHeadToHeadPreset[] = [];
  for (const preset of HEAD_TO_HEAD_PRESETS) {
    if (!available.has(preset.modelA) || !available.has(preset.modelB)) {
      continue;
    }
    const candidateVersions =
      preset.version === "baseline"
        ? ["baseline"]
        : [preset.version, "baseline"];
    for (const ver of candidateVersions) {
      const aRuns = groups.get(preset.modelA)?.get(ver) ?? [];
      const bRuns = groups.get(preset.modelB)?.get(ver) ?? [];
      if (!aRuns.length || !bRuns.length) continue;
      const aTasks = new Set(
        aRuns
          .filter((r) => taskRevisionResolved(r))
          .map((r) => taskRevisionKey(r))
      );
      let shared = 0;
      const counted = new Set<string>();
      for (const r of bRuns) {
        if (
          taskRevisionResolved(r) &&
          aTasks.has(taskRevisionKey(r)) &&
          !counted.has(taskRevisionKey(r))
        ) {
          counted.add(taskRevisionKey(r));
          shared += 1;
        }
      }
      if (shared > 0) {
        resolved.push({ ...preset, version: ver, sharedTasks: shared });
        break;
      }
    }
  }
  return resolved;
}
