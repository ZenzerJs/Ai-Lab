import { taskRevisionKey, taskRevisionResolved } from "./benchmarkVersions";
import { RunRecord, TaskSummaryItem } from "../types";

export type Destination =
  "overview" | "tasks" | "simulator" | "sandboxes" | "audit" | "analytics";
export const destinations: Destination[] = [
  "overview",
  "tasks",
  "analytics",
  "simulator",
  "sandboxes",
  "audit",
];

export interface RouteMeta {
  label: string;
  titleTemplate: string;
}

export const DEFAULT_DOCUMENT_TITLE = "AI-Lab — Context, considered.";

export const ROUTE_META: Record<Destination, RouteMeta> = {
  overview: { label: "Overview", titleTemplate: "{title} — AI-Lab" },
  tasks: { label: "Experiments", titleTemplate: "{title} — AI-Lab" },
  analytics: { label: "Deep analytics", titleTemplate: "{title} — AI-Lab" },
  simulator: { label: "Model simulator", titleTemplate: "{title} — AI-Lab" },
  sandboxes: { label: "Sandboxes", titleTemplate: "{title} — AI-Lab" },
  audit: { label: "Evidence ledger", titleTemplate: "{title} — AI-Lab" },
};

export const HASH_PARAMS_CHANGE_EVENT = "ai-lab:hashparamschange";

export function formatDocumentTitle(
  destination?: Destination | string,
  context?: string | null
): string {
  if (!destination || !(destination in ROUTE_META)) {
    return DEFAULT_DOCUMENT_TITLE;
  }
  const meta = ROUTE_META[destination as Destination];
  const trimmedContext = context?.trim();
  const viewTitle = trimmedContext
    ? `${meta.label}: ${trimmedContext}`
    : meta.label;
  return meta.titleTemplate.replace("{title}", viewTitle);
}

export function readRouteContext(
  destination: Destination,
  params: URLSearchParams = readHashParams()
): string | null {
  const tab = params.get("tab")?.trim();
  if (destination === "overview") {
    const cohort = params.get("cohort")?.trim();
    if (cohort) return cohort;
    if (params.get("unpriced") === "1") return "Unpriced cohorts";
  }
  if (destination === "audit") {
    if (params.get("unpriced") === "1") return "Unpriced runs";
  }
  return tab || null;
}

export function readDestination(): Destination {
  if (typeof window === "undefined") return "overview";
  const hash = window.location.hash.slice(1).split("?")[0];
  return destinations.includes(hash as Destination)
    ? (hash as Destination)
    : "overview";
}

export function readHashParams(): URLSearchParams {
  if (typeof window === "undefined") return new URLSearchParams();
  const raw = window.location.hash.slice(1);
  const qIndex = raw.indexOf("?");
  if (qIndex === -1) return new URLSearchParams();
  return new URLSearchParams(raw.slice(qIndex + 1));
}

export function writeHashParams(
  destination: Destination,
  patch: Record<string, string | null | undefined>
): void {
  if (typeof window === "undefined") return;
  if (readDestination() !== destination) return;
  const params = readHashParams();
  for (const [key, value] of Object.entries(patch)) {
    if (value === null || value === undefined || value === "") {
      params.delete(key);
    } else {
      params.set(key, value);
    }
  }
  const query = params.toString();
  const nextHash = query ? `#${destination}?${query}` : `#${destination}`;
  if (window.location.hash !== nextHash) {
    window.history.replaceState(null, "", nextHash);
    if (typeof window.dispatchEvent === "function") {
      const event =
        typeof CustomEvent === "function"
          ? new CustomEvent(HASH_PARAMS_CHANGE_EVENT)
          : ({ type: HASH_PARAMS_CHANGE_EVENT } as Event);
      window.dispatchEvent(event);
    }
  }
}

// Match build_data.GOVERNED_ARMS and preserve the exporter-selected comparison.
export function selectGovernedArmName(
  arms: Record<string, unknown>,
  preferred?: string
) {
  if (preferred && preferred !== "baseline" && arms[preferred])
    return preferred;
  return (
    [
      "icm-subagents",
      "icm",
      "delegation",
      "governed",
      "icm_v3",
      "icm_staged",
      "icm_v2",
      "icm_lite",
    ].find((key) => arms[key]) ||
    Object.keys(arms).find((key) => key !== "baseline" && arms[key])
  );
}

export function governedArmName(task: TaskSummaryItem) {
  return selectGovernedArmName(task.arms, task.governed_arm);
}

export function governedArm(task: TaskSummaryItem) {
  const name = governedArmName(task);
  return name ? task.arms[name] : undefined;
}

// Every populated arm on a task, baseline first, then governed arms in
// precedence order (icm before icm_lite), then any extras alphabetically.
export function armNames(task: TaskSummaryItem): string[] {
  const order = [
    "baseline",
    "icm",
    "icm_v3",
    "icm_staged",
    "icm_v2",
    "icm_lite",
  ];
  const present = Object.keys(task.arms).filter((n) => task.arms[n]);
  return present.sort(
    (a, b) =>
      (order.indexOf(a) === -1 ? order.length : order.indexOf(a)) -
        (order.indexOf(b) === -1 ? order.length : order.indexOf(b)) ||
      a.localeCompare(b)
  );
}

const BOOTSTRAP_CACHE_MAX = 512;
const bootstrapRefCache = new WeakMap<
  [number, number][],
  [number, number] | null
>();
const bootstrapValueCache = new Map<string, [number, number] | null>();

// Deterministic paired bootstrap: resamples run pairs (baseline, governed)
// with a seeded LCG, returning a 95% CI on the percent cost change.
export function bootstrapPercentCI(
  pairs: [number, number][]
): [number, number] | null {
  const n = pairs.length;
  if (n < 2) return null;
  if (bootstrapRefCache.has(pairs)) {
    const cached = bootstrapRefCache.get(pairs) ?? null;
    return cached ? [cached[0], cached[1]] : null;
  }
  const bs = new Float64Array(n);
  const gs = new Float64Array(n);
  let baseSum = 0;
  let valueKey = `${n}:`;
  for (let i = 0; i < n; i++) {
    const bVal = pairs[i][0];
    const gVal = pairs[i][1];
    bs[i] = bVal;
    gs[i] = gVal;
    baseSum += bVal;
    valueKey += `${bVal},${gVal};`;
  }
  if (!(baseSum / n)) {
    bootstrapRefCache.set(pairs, null);
    return null;
  }
  if (bootstrapValueCache.has(valueKey)) {
    const cached = bootstrapValueCache.get(valueKey) ?? null;
    bootstrapRefCache.set(pairs, cached);
    return cached ? [cached[0], cached[1]] : null;
  }
  let seed = 9 >>> 0;
  const samples = new Float64Array(2000);
  let count = 0;
  for (let i = 0; i < 2000; i++) {
    let b = 0,
      g = 0;
    for (let j = 0; j < n; j++) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const k = Math.floor((seed / 4294967296) * n);
      b += bs[k];
      g += gs[k];
    }
    if (b > 0) {
      samples[count++] = ((g / n - b / n) / (b / n)) * 100;
    }
  }
  const sorted = samples.subarray(0, count).sort();
  const result: [number, number] = [
    sorted[Math.floor(0.025 * count)],
    sorted[Math.floor(0.975 * count)],
  ];
  bootstrapRefCache.set(pairs, result);
  if (bootstrapValueCache.size >= BOOTSTRAP_CACHE_MAX) {
    const oldestKey = bootstrapValueCache.keys().next().value;
    if (oldestKey !== undefined) bootstrapValueCache.delete(oldestKey);
  }
  bootstrapValueCache.set(valueKey, result);
  return [result[0], result[1]];
}

// Strict pairing of comparison-eligible priced runs for one arm vs baseline
// on (task_id, model, run_index, evaluator_hash).
export function suiteBootstrapPairs(
  task: TaskSummaryItem,
  armName: string
): [number, number][] {
  const base = task.arms.baseline?.runs || [];
  const gov = task.arms[armName]?.runs || [];
  const eligible = (r: RunRecord) =>
    r.is_comparison_eligible !== false &&
    finite(r.cost_usd) &&
    taskRevisionResolved(r, task.task_id);
  const key = (r: RunRecord) =>
    `${taskRevisionKey(r, task.task_id)}\0${r.model || task.model || ""}\0${r.run_index}\0${r.evaluator_hash ?? ""}`;
  const baseByKey = new Map(
    base.filter(eligible).map((r) => [key(r), r.cost_usd as number])
  );
  const pairs: [number, number][] = [];
  for (const r of gov) {
    if (!eligible(r)) continue;
    const b = baseByKey.get(key(r));
    if (b !== undefined) pairs.push([b, r.cost_usd as number]);
  }
  return pairs;
}

// Per-suite bootstrap CI for one arm vs baseline: strictly pairs
// comparison-eligible priced runs on (task_id, model, run_index, evaluator_hash).
export function suiteBootstrapCI(
  task: TaskSummaryItem,
  armName: string
): [number, number] | null {
  return bootstrapPercentCI(suiteBootstrapPairs(task, armName));
}

export const experimentNames: Record<string, string> = {
  "BENCH-001": "Date range boundaries",
  "BENCH-002": "Cross-file API contract",
  "BENCH-003": "Event parser refactor",
  "BENCH-004": "Stateful filter table",
  "BENCH-005": "Config precedence scope",
  "BENCH-006": "Accounting mutation suite",
  "BENCH-007": "Cache & billing precision",
  "BENCH-008": "Worker lease & rollback",
  "BENCH-009": "Token-bucket rate limiter",
  "BENCH-010": "DAG scheduler & failure propagation",
  "BENCH-011": "Versioned event store & replay",
  "BENCH-012": "RBAC policy engine & audit",
  "BENCH-013": "Distributed lock & fencing leases",
  "BENCH-014": "Filter AST & safe SQL compiler",
  "BENCH-015": "Signed webhook ingress gateway",
  "BENCH-016": "Streaming ETL & dead-letter queue",
  "BENCH-017": "Cron parser & timezone scheduler",
  "BENCH-018": "Multi-currency FX ledger",
  "BENCH-019": "Checksummed WAL KV store",
  "BENCH-020": "Circuit breaker & retry client",
  "BENCH-021": "B+Tree index & range scan",
  "BENCH-022": "Multi-window quota chain",
  "BENCH-023": "Raft-Lite election & log core",
  "BENCH-024": "Priority DAG resource scheduler",
  "BENCH-025": "Recursive-descent expression engine",
  "BENCH-026": "LSM-style key-value store",
  "BENCH-027": "Merkle-tree anti-entropy sync",
  "BENCH-028": "Convergent CRDT replicated store",
  "BENCH-029": "Thompson NFA regex engine",
  "BENCH-030": "MVCC transactional KV store",
  "BENCH-031": "Content-addressed version store",
  "BENCH-032": "Glitch-free reactive dataflow",
  "BENCH-033": "Watermarked stream aggregator",
  "BENCH-034": "Interval algebra constraint solver",
  "BENCH-035": "Async DAG queue & worker pool",
  "BENCH-036": "L1/L2 cache & tag invalidator",
  "BENCH-037": "Config cascade & flag rollout",
  "BENCH-038": "Schema migration & backfill engine",
  "BENCH-039": "Rate-limiter & circuit gateway",
  "BENCH-040": "Modular analytics & query pipeline",
  "EXP-001": "Text normalization",
  "EXP-002": "Rate limiting",
  "EXP-003": "Code analysis",
  "EXP-004": "Resilient transport",
  "EXP-005": "Marketing website",
  "EXP-006": "Transactional ledger",
  "EXP-007": "API gateway topology",
  "EXP-008": "Interview intelligence",
  "EXP-009": "Event-driven job queue",
  "EXP-010": "Knowledge graph & BM25",
  "EXP-011": "Policy API gateway",
};

export function finite(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

export function downloadJson(value: unknown, name: string) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" })
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function snapshotDate(value?: string) {
  if (!value || Number.isNaN(Date.parse(value))) return "Date unavailable";
  return new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(new Date(value));
}
