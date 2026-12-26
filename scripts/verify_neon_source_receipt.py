#!/usr/bin/env python3
"""Compare the original PR #105 measurement ledger with the pinned Neon export.

This is a read-only, offline corroboration tool. It cannot establish whether a
database was originally measured or reconstructed from the published data.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from typing import Any

PINNED_HEAD = "3b634087a23c8151a4dcaeaa88a1ecd06d5b03ae"
PINNED_SNAPSHOT_SHA256 = "cad617ab25ecd47026833574ba846e81a3aaefa98977de35fabf1840a3b11289"
PINNED_RUN_SHA256 = "6803f4e251cdd6b6de97630eb72416b9cdbdd0922106bb7ec1875403d2c7c540"
NEON_MODEL = "gemini-4-neon"
NEON_COUNT = 373
RUN_COUNT = 1381
VOLATILE_SECTIONS = {"generated_at", "build_identity"}
# Derived reporting eligibility/reasons are checked via the fresh export, not
# misidentified as original raw ledger fields.
ROW_FIELDS = (
    "arm", "task_id", "run_index", "model", "manifest_id",
    "execution_status", "verification_status", "source_kind", "is_simulation",
    "input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens",
    "total_tokens", "cost_usd", "evaluator_hash",
)
QUERY_FIELDS = ("notes", "evidence_ref", "evidence_hash", *ROW_FIELDS)


def canonical_digest(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def parse_slot_id(notes: Any) -> str | None:
    try:
        parsed = json.loads(notes)
    except (ValueError, TypeError):
        return None
    slot_id = parsed.get("slot_id") if isinstance(parsed, dict) else None
    return slot_id if isinstance(slot_id, str) and slot_id else None


def load_pinned_snapshot(checkout: Path) -> dict[str, Any]:
    """Reject a wrong revision, modified export or different cohort."""
    revision = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=checkout, check=True,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    ).stdout.strip()
    if revision != PINNED_HEAD:
        raise ValueError("unexpected revision")
    snapshot = json.loads((checkout / "dashboard/public/data.json").read_bytes())
    if (
        canonical_digest(snapshot) != PINNED_SNAPSHOT_SHA256
        or len(snapshot["runs"]) != RUN_COUNT
        or canonical_digest(snapshot["runs"]) != PINNED_RUN_SHA256
    ):
        raise ValueError("unexpected published snapshot")
    return snapshot


def expected_neon_slots(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    expected: dict[str, dict[str, Any]] = {}
    for row in snapshot["runs"]:
        if row["model"] != NEON_MODEL:
            continue
        slot_id = parse_slot_id(row["notes"])
        if slot_id is None or slot_id in expected:
            raise ValueError("missing or duplicated published slot")
        expected[slot_id] = row
    if len(expected) != NEON_COUNT:
        raise ValueError("unexpected Neon slot count")
    return expected


def backup_readonly(source: Path, destination: Path) -> None:
    """Copy the consistent SQLite contents (including committed WAL) privately."""
    # mode=ro rejects a missing database instead of creating one. Don't use
    # immutable=1: it can silently omit a live database's committed WAL.
    source_uri = source.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source_uri, uri=True)) as original:
        original.execute("PRAGMA query_only = ON")
        with closing(sqlite3.connect(destination)) as backup:
            original.backup(backup)


def evidence_match(
    evidence_dir: Path, expected_name: str, original_hash: str | None,
) -> str:
    if not original_hash:
        return "no_original_hash"
    if (
        not isinstance(expected_name, str)
        or Path(expected_name).name != expected_name
        or "/" in expected_name or "\\" in expected_name
        or expected_name in (".", "..")
    ):
        return "invalid_ref"
    path = evidence_dir / expected_name
    if not path.is_file() or path.is_symlink():
        return "missing_or_symlink"
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() == original_hash:
        return "as_committed"
    # Reproduce ordinary LF <-> CRLF working-tree conversion only; report a
    # separate class rather than calling converted bytes identical.
    lf = data.replace(b"\r\n", b"\n")
    crlf = lf.replace(b"\n", b"\r\n")
    if hashlib.sha256(lf).hexdigest() == original_hash:
        return "lf_equivalent"
    if hashlib.sha256(crlf).hexdigest() == original_hash:
        return "crlf_equivalent"
    return "mismatch"


def compare_source(
    conn: sqlite3.Connection,
    expected: dict[str, dict[str, Any]],
    evidence_dir: Path,
) -> dict[str, Any]:
    conn.row_factory = sqlite3.Row
    # Do not disclose SQLite's integrity error text or arbitrary stored values.
    integrity_ok = [r[0] for r in conn.execute("PRAGMA quick_check")] == ["ok"]
    discrepancies: Counter[str] = Counter()
    hash_formats: Counter[str] = Counter()
    found: set[str] = set()
    duplicates = extra = 0
    # SQL identifier list is fixed above; model selector is parameterized.
    for raw in conn.execute(
        "SELECT " + ",".join(QUERY_FIELDS) + " FROM runs WHERE model=?",
        (NEON_MODEL,),
    ):
        row = dict(raw)
        slot_id = parse_slot_id(row["notes"])
        if slot_id not in expected:
            extra += 1
            continue
        if slot_id in found:
            duplicates += 1
        found.add(slot_id)
        published = expected[slot_id]
        for field in ROW_FIELDS:
            if row[field] != published[field]:
                discrepancies[field] += 1
        basename = Path(str(row["evidence_ref"]).replace("\\", "/")).name
        if basename != published["evidence_ref"]:
            discrepancies["evidence_ref"] += 1
        hash_formats[evidence_match(
            evidence_dir, published["evidence_ref"], row["evidence_hash"],
        )] += 1

    missing = len(expected) - len(found)
    good_hashes = sum(
        hash_formats[key]
        for key in ("as_committed", "lf_equivalent", "crlf_equivalent")
    )
    return {
        "sqlite_quick_check_ok": integrity_ok,
        "source_total_rows": conn.execute("SELECT count(*) FROM runs").fetchone()[0],
        "expected_neon_slots": len(expected),
        "unique_expected_neon_slots_in_source": len(found),
        "missing_expected_slots": missing,
        "duplicate_expected_slots": duplicates,
        "extra_neon_rows": extra,
        "slot_field_discrepancies": dict(discrepancies),
        "source_evidence_hash_comparison": dict(hash_formats),
        "neon_rows_and_hashes_match": (
            integrity_ok and not (missing or duplicates or extra or discrepancies)
            and good_hashes == len(expected)
        ),
    }


def compare_exports(published: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    touched = sorted(
        key for key in set(published) | set(fresh)
        if key not in VOLATILE_SECTIONS and published.get(key) != fresh.get(key)
    )
    # Do not emit arbitrary unknown output keys (untrusted export).
    known_sections = [key for key in touched if key in published]
    return {
        "published_run_count": len(published["runs"]),
        "export_run_count": len(fresh["runs"]),
        "published_canonical_run_sha256": canonical_digest(published["runs"]),
        "fresh_canonical_run_sha256": canonical_digest(fresh["runs"]),
        "different_known_nonvolatile_sections": known_sections,
        "unknown_changed_section_count": len(touched) - len(known_sections),
        "nonvolatile_export_matches": not touched,
    }


def fresh_export(checkout: Path, backup: Path, output: Path) -> dict[str, Any]:
    """Call the repository's normal exporter against only the private copy."""
    env = os.environ.copy()
    env.update({"AI_LAB_DB_PATH": str(backup), "AI_LAB_OUTPUT_PATH": str(output)})
    subprocess.run(
        [sys.executable, "dashboard/build_data.py"], cwd=checkout, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True,
    )
    return json.loads(output.read_bytes())


def run_receipt(checkout: Path, source: Path, *, original_attested: bool) -> tuple[dict[str, Any], int]:
    checkout = checkout.resolve(strict=True)
    published = load_pinned_snapshot(checkout)
    expected = expected_neon_slots(published)
    with tempfile.TemporaryDirectory(prefix="neon-source-receipt-") as tmp_dir:
        tmp = Path(tmp_dir)
        backup = tmp / "private-backup.db"
        backup_readonly(source, backup)
        with closing(sqlite3.connect(backup)) as conn:
            receipt = compare_source(conn, expected, checkout / "experiments/evidence")
        receipt.update(compare_exports(
            published, fresh_export(checkout, backup, tmp / "fresh-export.json")
        ))
    receipt.update({
        "pinned_revision": PINNED_HEAD,
        "operator_attests_original_measurement_db": original_attested,
        "separate_operational_db_present": (checkout / "data/ops_exp005.db").is_file(),
        "provenance_independently_established_by_tool": False,
    })
    matches = bool(receipt["neon_rows_and_hashes_match"] and receipt["nonvolatile_export_matches"])
    receipt["all_offline_comparisons_match"] = matches
    return receipt, 0 if matches else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path, help="trusted checkout at pinned PR head")
    parser.add_argument("source_db", type=Path, help="original snapshot-time measurement DB")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--attest-original", action="store_true", help="operator attests DB is original")
    group.add_argument("--control", action="store_true", help="identify a test or rehydration control")
    args = parser.parse_args(argv)
    try:
        receipt, code = run_receipt(
            args.checkout, args.source_db, original_attested=args.attest_original,
        )
    except (OSError, sqlite3.Error, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        # Never include tracebacks, database paths, raw rows or child stderr.
        print(json.dumps({"error": "offline_receipt_failed", "all_offline_comparisons_match": False}))
        return 2
    print(json.dumps(receipt, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
