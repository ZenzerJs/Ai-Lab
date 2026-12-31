"""Build the pinned interim #121 correction without importing or touching any DB."""

import argparse
import copy
import hashlib
import json
from pathlib import Path

SOURCE_COMMIT = "d54e4df143e9be6cb5055f7040a38c7344a83c1e"
SOURCE_SHA = "fb2f29278371f3f02b678de68b17066f530cbf11ef4a3fe852df0d4c47a0120d"
COMPARISON_COMMIT = "19156f436ec87f894cac4795e8a506b20497d6be"
COMPARISON_SHA = "fc1416d47e2ff36c702c43b2c698b6ad80524f2f58120e386876c4459a4b0a75"
POLICY = "historical-cost-review-2026-12-31-v1"
CAMPAIGNS = {
    "cmp_20261228_215146_401": 31,
    "cmp_20261228_215146_402": 47,
    "cmp_20261228_215802_403": 48,
    "cmp_20261228_221320_404": 24,
    "cmp_20261229_072339_505": 36,
    "cmp_20261229_184301_506": 24,
    "cmp_20261229_185939_508": 11,
}
COST_FIELDS = (
    "cost_usd",
    "cost_status",
    "reporting_category",
    "is_eligible",
    "is_comparison_eligible",
    "exclusion_reasons",
)


def carries_cost_review(snapshot: dict) -> bool:
    """Detect the projection even when a review marker is empty or removed."""
    return "cost_review" in snapshot or any(
        isinstance(row, dict) and "provisional_cost" in row
        for row in (snapshot.get("runs") or [])
    )


def _load_pinned(raw: bytes, expected: str) -> dict:
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(
            "Source snapshot hash differs from the reviewed pin; do not regenerate this correction."
        )
    return json.loads(raw)


def prepare(raw_bytes: bytes, old_bytes: bytes) -> dict:
    """Keep all record metadata and old aggregates; segregate newly provisional cost."""
    raw = _load_pinned(raw_bytes, SOURCE_SHA)
    old = _load_pinned(old_bytes, COMPARISON_SHA)
    before = {r["id"]: r for r in old["runs"]}
    after = {r["id"]: r for r in raw["runs"]}
    if (
        len(before) != 1381
        or len(after) != 1602
        or len(after) != len(raw["runs"])
        or not before.keys() <= after.keys()
    ):
        raise ValueError("Reviewed row membership changed")
    new = [r for r in raw["runs"] if r["id"] not in before]
    counts = {
        campaign: sum(r["manifest_id"] == campaign for r in new)
        for campaign in CAMPAIGNS
    }
    if counts != CAMPAIGNS or any(
        r["manifest_id"] in CAMPAIGNS for r in before.values()
    ):
        raise ValueError("Reviewed cohort membership changed")
    for key, orig in before.items():
        current = copy.deepcopy(after[key])
        if sorted(current["exclusion_reasons"]) != sorted(orig["exclusion_reasons"]):
            raise ValueError("Historical exclusion reasons changed")
        current["exclusion_reasons"] = orig["exclusion_reasons"]
        if current != orig:
            raise ValueError("Historical row changed")
    result = copy.deepcopy(old)
    # Preserve current record ordering and the 24 harmless exclusion-order changes.
    result["runs"] = []
    for r in raw["runs"]:
        row = copy.deepcopy(r)
        if row["manifest_id"] in CAMPAIGNS:
            row["provisional_cost"] = {k: copy.deepcopy(row[k]) for k in COST_FIELDS}
            row["cost_usd"] = None
            row["cost_status"] = "incomplete"
            row["reporting_category"] = "historical"
            row["is_eligible"] = row["is_comparison_eligible"] = False
            row["exclusion_reasons"] = list(
                dict.fromkeys(
                    [
                        *row["exclusion_reasons"],
                        "resolved_model_unverified",
                        "telemetry_conflict",
                        "cost_incomplete",
                    ]
                )
            )
        result["runs"].append(row)
    result["cost_review"] = {
        "policy": POLICY,
        "source_commit": SOURCE_COMMIT,
        "source_sha256": SOURCE_SHA,
        "source_generated_at": raw["generated_at"],
        "historical_comparison_commit": COMPARISON_COMMIT,
        "historical_comparison_sha256": COMPARISON_SHA,
        "historical_record_count": 1381,
        "record_count": 1602,
        "provisional_campaign_counts": CAMPAIGNS,
        "provisional_record_count": 221,
        "manifest_hash_linked_count": 176,
        "manifest_unreconciled_count": 45,
        "terminal_identity_verified_count": 0,
        "rate_schema_complete_count": 0,
        "note": "Top-level aggregates/tasks/timeline are the December 25 historical estimates, not independently reconciled under current receipt rules. The 221 other rows are observations with provisional recorded amounts only; no source DB reconciliation.",
    }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--historical", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() in {args.raw.resolve(), args.historical.resolve()}:
        parser.error("Output must be a new file; do not overwrite either source")
    payload = prepare(args.raw.read_bytes(), args.historical.read_bytes())
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    print(
        f"Prepared historical-review projection: {len(payload['runs'])} records; all original evidence untouched."
    )


if __name__ == "__main__":
    main()
