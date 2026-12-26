"""Recalculate the December 2026 Neon campaign from the public snapshot, offline.

This reads the published observations and the original plan; it never runs a
model, opens a ledger, or rewrites the dashboard. Costs are recorded estimates,
not invoices. Unpriced rows remain missing and are counted explicitly.
"""

from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import random

from complexity_router import classify_mode

ROOT = Path(__file__).resolve().parents[1]
MANIFESTS = (
    "wave1a_gemini_neon_10tasks_4arms.json",  # pre-shared-timeout pilot
    "wave1b_gemini_neon_15hard_4arms_rep2.json",
    "wave2_gemini_neon_6large_4arms_rep2.json",
    "wave3_gemini_neon_21tasks_4arms_rep3_4.json",
)
ARMS = ("baseline", "icm_lite", "icm_v3", "icm_staged")


def summarize(rows):
    costs = [r["cost_usd"] for r in rows if r["cost_usd"] is not None]
    passes = sum(r["verification_status"] == "passed" for r in rows)
    spend = math.fsum(costs) if costs else None
    return {
        "attempts": len(rows),
        "passes": passes,
        "pass_pct": round(100 * passes / len(rows), 2) if rows else None,
        "timeouts": sum(r["execution_status"] == "timed_out" for r in rows),
        "unpriced": len(rows) - len(costs),
        "recorded_usd": round(spend, 6) if spend is not None else None,
        "recorded_usd_per_pass": round(spend / passes, 6)
        if passes and spend is not None
        else None,
    }


def clustered_deltas(rows, seed=105, draws=5000):
    """Paired whole-task percentile bootstrap: pooled rates/ratios in each draw."""
    task_ids = sorted({r["task_id"] for r in rows})
    cells = {
        arm: [
            summarize([r for r in rows if r["task_id"] == t and r["arm"] == arm])
            for t in task_ids
        ]
        for arm in ARMS
    }
    samples = {arm: [[], []] for arm in ARMS[1:]}
    rng = random.Random(seed)
    for _ in range(draws):
        idx = rng.choices(range(len(task_ids)), k=len(task_ids))
        metrics = {}
        for arm in ARMS:
            group = [cells[arm][i] for i in idx]
            passed = sum(x["passes"] for x in group)
            known = [x["recorded_usd"] for x in group if x["recorded_usd"] is not None]
            attempted = sum(x["attempts"] for x in group)
            metrics[arm] = (
                100 * passed / attempted if attempted else None,
                math.fsum(known) / passed if passed and known else None,
            )
        for arm in ARMS[1:]:
            for j in (0, 1):
                a, b = metrics[arm][j], metrics["baseline"][j]
                if a is not None and b is not None:
                    samples[arm][j].append(a - b)

    def interval(values):
        # Empirical inverse CDF: sorted[ceil(p*n)-1].
        seq = sorted(values)
        return (
            [round(seq[math.ceil(len(seq) * p) - 1], 4) for p in (0.025, 0.975)]
            if seq
            else None
        )

    return {
        arm: {
            "pass_delta_pp_95": interval(s[0]),
            "recorded_usd_per_pass_delta_95": interval(s[1]),
        }
        for arm, s in samples.items()
    }


def main():
    data = json.loads((ROOT / "dashboard/public/data.json").read_text(encoding="utf-8"))
    plans = [
        json.loads((ROOT / "experiments/manifests" / name).read_text(encoding="utf-8"))
        for name in MANIFESTS
    ]
    ids = {m["campaign_id"] for m in plans}
    neon = [r for r in data["runs"] if r["manifest_id"] in ids]
    if any(
        r["model"] != "gemini-4-neon"
        or r["source_kind"] != "live"
        or r["is_simulation"]
        for r in neon
    ):
        raise ValueError("Unexpected model or source in campaign")
    rows = [r for r in neon if r["manifest_id"] != plans[0]["campaign_id"]]
    # Match the actual persisted task, repetition and arm to the planned slot.
    expected = {
        (s["task_id"], s["repetition_index"], s["arm"]): s["slot_id"]
        for m in plans[1:]
        for s in m["slots"]
    }
    if len(expected) != sum(len(m["slots"]) for m in plans[1:]):
        raise ValueError("Overlapping planned cells")
    keys = set()
    blocks = defaultdict(list)
    for r in rows:
        k = (r["task_id"], r["run_index"], r["arm"])
        if (
            k in keys
            or k not in expected
            or json.loads(r["notes"]).get("slot_id") != expected[k]
        ):
            raise ValueError(f"Duplicate or unplanned observation: {k}")
        keys.add(k)
        blocks[k[:2]].append(r)
    complete = [
        r
        for group in blocks.values()
        if {x["arm"] for x in group} == set(ARMS)
        for r in group
    ]
    task_ids = sorted({s[0] for s in expected})
    route = {}
    for t in task_ids:
        suite = ROOT / "benchmarks" / t
        metadata = json.loads((suite / "task.json").read_text(encoding="utf-8"))
        route[t] = classify_mode("auto-v3", metadata, suite / "workspace").arm

    def arms(group):
        return {arm: summarize([r for r in group if r["arm"] == arm]) for arm in ARMS}

    n_models = {r["model"] for r in data["runs"] if r["source_kind"] == "live"}
    print(
        json.dumps(
            {
                "snapshot": {
                    "runs": len(data["runs"]),
                    "task_ids": len({r["task_id"] for r in data["runs"]}),
                    "task_series": len(data["tasks"]),
                    "live_models": len(n_models),
                    "source_kinds": Counter(r["source_kind"] for r in data["runs"]),
                },
                "all_four_waves": summarize(neon),
                "fair_budget": {
                    "planned": len(expected),
                    "observed": len(rows),
                    "tasks": len(task_ids),
                    "missing": sorted(set(expected) - keys),
                    "fixed_arms": arms(rows),
                },
                "complete_blocks": {
                    "blocks": len(complete) // len(ARMS),
                    "fixed_arms": arms(complete),
                },
                "bootstrap_5000_seed_105": clustered_deltas(rows),
                "offline_auto_v3": {
                    "task_to_arm": route,
                    "selected_outcomes": summarize(
                        [r for r in rows if r["arm"] == route[r["task_id"]]]
                    ),
                },
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
