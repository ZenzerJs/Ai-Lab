import { taskRevisionKey, taskRevisionResolved } from "./benchmarkVersions";
import type { RunRecord } from "../types";
import { isPricedRun } from "./analytics";

export interface Campaign {
  id: string;
  start: string;
  models: string[];
  tasks: Map<string, RunRecord[]>;
  runs: RunRecord[];
}

export function groupCampaigns(runs: RunRecord[]) {
  const groups = new Map<string, Campaign>();
  let unassigned = 0;
  for (const run of runs) {
    if (run.source_kind !== "live" || run.is_simulation) continue;
    const id = run.manifest_id?.trim();
    if (!id) {
      unassigned++;
      continue;
    }
    const group: Campaign = groups.get(id) ?? {
      id,
      start: "",
      models: [],
      tasks: new Map(),
      runs: [],
    };
    if (run.timestamp && (!group.start || run.timestamp < group.start))
      group.start = run.timestamp;
    if (!group.models.includes(run.model)) group.models.push(run.model);
    const key = taskRevisionKey(run);
    const bucket = group.tasks.get(key) ?? [];
    bucket.push(run);
    group.tasks.set(key, bucket);
    group.runs.push(run);
    groups.set(id, group);
  }
  const campaigns = [...groups.values()].sort(
    (a, b) => b.start.localeCompare(a.start) || b.id.localeCompare(a.id)
  );
  return { campaigns, unassigned };
}

export function overlap(a: Campaign, b: Campaign) {
  return [...a.tasks.keys()]
    .filter(
      (id) =>
        b.tasks.has(id) &&
        a.tasks.get(id)?.every((r) => taskRevisionResolved(r)) &&
        b.tasks.get(id)?.every((r) => taskRevisionResolved(r))
    )
    .sort();
}

// Prefer the newest repeat of a complete task set, then the closest overlap.
export function defaultPair(groups: Campaign[]) {
  for (let i = 0; i < groups.length; i++) {
    const a = groups[i];
    const b = groups
      .slice(i + 1)
      .find(
        (g) =>
          g.tasks.size === a.tasks.size && overlap(a, g).length === a.tasks.size
      );
    if (b) return [b.id, a.id];
  }
  const latest = groups[0];
  if (!latest) return ["", ""];
  const previous = groups
    .slice(1)
    .sort((x, y) => overlap(latest, y).length - overlap(latest, x).length)[0];
  return [previous?.id ?? "", latest?.id ?? ""];
}

export function campaignStats(group: Campaign, tasks: string[] | null) {
  const runs =
    tasks === null
      ? group.runs
      : tasks.flatMap((id) => group.tasks.get(id) ?? []);
  const priced = runs.filter(isPricedRun);
  const cost = priced.reduce((sum, r) => sum + (r.cost_usd ?? 0), 0);
  const passed = runs.filter((r) => r.verification_status === "passed").length;
  const provisional = runs.filter((r) => r.provisional_cost);
  const provisionalAmount = provisional.reduce(
    (sum, r) => sum + (r.provisional_cost?.cost_usd ?? 0),
    0
  );
  return {
    count: runs.length,
    passed,
    priced: priced.length,
    rate: runs.length ? (100 * passed) / runs.length : null,
    mean: priced.length ? cost / priced.length : null,
    total: priced.length ? cost : null,
    ...(provisional.length
      ? { provisionalCount: provisional.length, provisionalAmount }
      : {}),
  };
}
