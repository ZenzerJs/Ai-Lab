#!/usr/bin/env python3
"""
scripts/hydrate_db.py - Lossless SQLite Hydration from Published Dashboard Snapshot

Rebuilds a working SQLite telemetry database (`data/usage.db`) from a committed
`dashboard/public/data.json` snapshot and its companion `experiments/evidence/*.ndjson`
files, including SHA-256 evidence hashes and backfilled NDJSON cache diagnostics.
"""

import argparse
import hashlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ledger  # noqa: E402
from prepare_historical_cost_review import carries_cost_review  # noqa: E402

_MAX_IO_WORKERS = min(4, max(2, (os.cpu_count() or 2) // 2))
_PARALLEL_THRESHOLD = 16


def _io_worker_count(item_count: int) -> int:
    if item_count < _PARALLEL_THRESHOLD:
        return 1
    return min(item_count, _MAX_IO_WORKERS)


def _read_and_process_evidence(
    ev_file: Path,
    needs_hash: bool,
    diag_tool_counts: Tuple[Any, ...],
) -> Tuple[Optional[str], Dict[Any, Optional[Dict[str, Any]]]]:
    """Read an evidence file once and compute its SHA-256 hash and/or cache diagnostics."""
    if not diag_tool_counts:
        return (ledger._hash_evidence_file(ev_file) if needs_hash else None, {})

    try:
        raw_bytes = ev_file.read_bytes()
    except Exception:
        if needs_hash:
            raise
        return (None, {})

    ev_hash = hashlib.sha256(raw_bytes).hexdigest() if needs_hash else None
    diagnostics_by_tool_count: Dict[Any, Optional[Dict[str, Any]]] = {}
    if diag_tool_counts and (b"agent_response" in raw_bytes or b"\\u" in raw_bytes):
        for tcc in diag_tool_counts:
            try:
                diag = ledger.extract_ndjson_cache_diagnostics(
                    raw_bytes,
                    tool_calls_count=tcc,
                )
            except Exception:
                diag = None
            diagnostics_by_tool_count[tcc] = diag
    return (ev_hash, diagnostics_by_tool_count)


def _process_evidence_chunk(
    chunk: List[Tuple[str, Path, bool, Tuple[Any, ...]]],
) -> List[Tuple[str, Tuple[Optional[str], Dict[Any, Optional[Dict[str, Any]]]]]]:
    return [
        (key, _read_and_process_evidence(ev_path, needs_hash, tcc_tuple))
        for key, ev_path, needs_hash, tcc_tuple in chunk
    ]


def _remove_sqlite_files(db_path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        candidate = Path(f"{db_path}{suffix}")
        if candidate.exists():
            candidate.unlink()


def hydrate_db_from_snapshot(
    snapshot_path: Path,
    db_path: Path,
    *,
    evidence_dir: Optional[Path] = None,
    pricing_path: Optional[Path] = None,
    workspace_root: Optional[Path] = None,
    overwrite: bool = False,
) -> Dict[str, int]:
    """Hydrate a SQLite usage ledger database from a snapshot JSON + evidence dir."""
    snapshot_file = Path(snapshot_path)
    target_db = Path(db_path)
    if not snapshot_file.is_file():
        raise FileNotFoundError(f"Snapshot file not found: {snapshot_file}")

    snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
    if carries_cost_review(snapshot):
        raise ValueError(
            "This historical cost-review projection is not a source ledger. "
            "Hydration would lose provisional metadata and may reconstruct unverified costs. "
            "Use the pinned original snapshot only for an isolated diagnostic, not source attestation."
        )

    if target_db.exists():
        if not overwrite:
            raise FileExistsError(
                f"Target database already exists: {target_db} (pass overwrite=True or --force)"
            )
        _remove_sqlite_files(target_db)

    target_db.parent.mkdir(parents=True, exist_ok=True)
    ws_root = Path(workspace_root) if workspace_root is not None else WORKSPACE_ROOT
    ws_root_resolved = ws_root.resolve()
    ev_dir = (
        Path(evidence_dir)
        if evidence_dir is not None
        else (ws_root / "experiments" / "evidence")
    )
    ev_dir_files: Dict[str, Tuple[Path, bool]] = {}
    ev_dir_rel: Optional[str] = None
    if ev_dir.is_dir():
        ev_dir_resolved = ev_dir.resolve()
        try:
            ev_dir_rel = ev_dir_resolved.relative_to(ws_root_resolved).as_posix()
        except ValueError:
            ev_dir_rel = None
        with os.scandir(ev_dir_resolved) as entries:
            for entry in entries:
                if entry.is_file(follow_symlinks=True):
                    ev_dir_files[entry.name] = (Path(entry.path), entry.is_symlink())
    price_file = (
        Path(pricing_path)
        if pricing_path is not None
        else (ws_root / "config" / "PRICING.json")
    )

    runs = snapshot.get("runs") or []

    conn = ledger.get_connection(target_db)
    try:
        ledger.init_db(conn)
        if price_file.is_file():
            ledger.seed_pricing(price_file, conn=conn)

        db_cols = [row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()]
        has_cache_diag_cols = "llm_calls_count" in db_cols

        # Plan deduplicated single-read file I/O per unique resolved evidence file
        # while preserving deterministic per-run ordering.
        run_specs: List[
            Tuple[
                Dict[str, Any], Optional[str], Optional[str], bool, Optional[str], Any
            ]
        ] = []
        file_tasks: Dict[str, Tuple[Path, bool, List[Any]]] = {}
        ordered_file_keys: List[str] = []

        for run in runs:
            rec = dict(run)
            ref = rec.get("evidence_ref")
            needs_backfill = (
                has_cache_diag_cols
                and rec.get("llm_calls_count") is None
                and ref is not None
                and str(ref) != ""
            )
            tcc = rec.get("tool_calls_count")

            hash_key: Optional[str] = None
            normalized_ref: Optional[str] = None
            diag_key: Optional[str] = None

            if ref and ev_dir_files:
                ev_name = Path(str(ref)).name
                entry_info = ev_dir_files.get(ev_name)
                if entry_info is not None:
                    ev_file, is_symlink = entry_info
                    if is_symlink:
                        ev_resolved = ev_file.resolve()
                        try:
                            normalized_ref = ev_resolved.relative_to(
                                ws_root_resolved
                            ).as_posix()
                        except ValueError:
                            normalized_ref = f"experiments/evidence/{ev_name}"
                        hash_key = str(ev_resolved)
                    else:
                        if ev_dir_rel is not None:
                            normalized_ref = (
                                f"{ev_dir_rel}/{ev_name}"
                                if ev_dir_rel != "."
                                else ev_name
                            )
                        else:
                            normalized_ref = f"experiments/evidence/{ev_name}"
                        hash_key = str(ev_file)
                    if hash_key not in file_tasks:
                        file_tasks[hash_key] = (ev_file, True, [])
                        ordered_file_keys.append(hash_key)
                    else:
                        existing_path, _, existing_tccs = file_tasks[hash_key]
                        file_tasks[hash_key] = (existing_path, True, existing_tccs)
                    if needs_backfill:
                        diag_key = hash_key
                        existing_tccs = file_tasks[hash_key][2]
                        if tcc not in existing_tccs:
                            existing_tccs.append(tcc)

            if needs_backfill and diag_key is None:
                fallback_path = ledger._resolve_evidence_path(
                    str(ref), workspace_root=ws_root
                )
                if fallback_path is not None:
                    fb_resolved = fallback_path.resolve()
                    diag_key = str(fb_resolved)
                    if diag_key not in file_tasks:
                        file_tasks[diag_key] = (fallback_path, False, [tcc])
                        ordered_file_keys.append(diag_key)
                    else:
                        existing_tccs = file_tasks[diag_key][2]
                        if tcc not in existing_tccs:
                            existing_tccs.append(tcc)

            run_specs.append(
                (rec, hash_key, normalized_ref, needs_backfill, diag_key, tcc)
            )

        # Execute deduplicated evidence file reads/hashes/parses concurrently
        processed_files: Dict[
            str, Tuple[Optional[str], Dict[Any, Optional[Dict[str, Any]]]]
        ] = {}
        ordered_items = [
            (key, file_tasks[key][0], file_tasks[key][1], tuple(file_tasks[key][2]))
            for key in ordered_file_keys
        ]
        # The diagnostic parser buffers a whole trace. Keep that path serial so
        # only fixed-size hash reads ever run concurrently.
        hash_items = []
        for key, ev_path, needs_hash, tcc_tuple in ordered_items:
            if tcc_tuple:
                processed_files[key] = _read_and_process_evidence(
                    ev_path, needs_hash, tcc_tuple
                )
            else:
                hash_items.append((key, ev_path, needs_hash, tcc_tuple))

        workers = _io_worker_count(len(hash_items))
        if workers <= 1:
            for key, ev_path, needs_hash, tcc_tuple in hash_items:
                processed_files[key] = _read_and_process_evidence(
                    ev_path, needs_hash, tcc_tuple
                )
        else:
            chunk_size = (len(hash_items) + workers - 1) // workers
            chunks = [
                hash_items[i : i + chunk_size]
                for i in range(0, len(hash_items), chunk_size)
            ]
            with ThreadPoolExecutor(max_workers=len(chunks)) as executor:
                for chunk_results in executor.map(_process_evidence_chunk, chunks):
                    for key, result in chunk_results:
                        processed_files[key] = result

        inserted = 0
        hashed_evidence = 0
        backfilled = 0

        for rec, hash_key, normalized_ref, needs_backfill, diag_key, tcc in run_specs:
            if hash_key is not None:
                if normalized_ref is not None:
                    rec["evidence_ref"] = normalized_ref
                ev_hash, _ = processed_files[hash_key]
                rec["evidence_hash"] = ev_hash
                hashed_evidence += 1

            if needs_backfill and diag_key is not None:
                _, diag_map = processed_files[diag_key]
                diag = diag_map.get(tcc)
                if diag is not None and diag["llm_calls_count"] is not None:
                    rec["llm_calls_count"] = diag["llm_calls_count"]
                    rec["peak_context_tokens"] = diag["peak_context_tokens"]
                    rec["avg_fresh_input_per_call"] = diag["avg_fresh_input_per_call"]
                    rec["cache_bust_count"] = diag["cache_bust_count"]
                    rec["tools_per_llm_call"] = diag["tools_per_llm_call"]
                    backfilled += 1

            for json_field in ("exclusion_reasons", "notes"):
                if isinstance(rec.get(json_field), (list, dict)):
                    rec[json_field] = json.dumps(rec[json_field])

            rec["is_simulation"] = 1 if rec.get("is_simulation") else 0
            rec["loop_detected"] = 1 if rec.get("loop_detected") else 0

            row_cols = [col for col in db_cols if col in rec and col != "id"]
            placeholders = ",".join("?" for _ in row_cols)
            conn.execute(
                f"INSERT INTO runs ({','.join(row_cols)}) VALUES ({placeholders})",
                [rec[col] for col in row_cols],
            )
            inserted += 1

        conn.commit()
        total = int(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0])
        priced = int(
            conn.execute(
                "SELECT COUNT(*) FROM runs WHERE cost_usd IS NOT NULL"
            ).fetchone()[0]
        )
        return {
            "inserted": inserted,
            "total": total,
            "priced": priced,
            "hashed_evidence": hashed_evidence,
            "backfilled_cache_diag": backfilled,
        }
    finally:
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Hydrate a SQLite usage database from dashboard/public/data.json."
    )
    parser.add_argument(
        "--from-snapshot",
        type=Path,
        default=WORKSPACE_ROOT / "dashboard" / "public" / "data.json",
        help="Path to snapshot JSON (default: dashboard/public/data.json)",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=WORKSPACE_ROOT / "data" / "usage.db",
        help="Output SQLite database path (default: data/usage.db)",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=None,
        help="Directory holding NDJSON evidence files (default: experiments/evidence)",
    )
    parser.add_argument(
        "--pricing",
        type=Path,
        default=None,
        help="Pricing configuration JSON (default: config/PRICING.json)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing target database if present",
    )
    args = parser.parse_args()
    summary = hydrate_db_from_snapshot(
        snapshot_path=args.from_snapshot,
        db_path=args.db,
        evidence_dir=args.evidence_dir,
        pricing_path=args.pricing,
        overwrite=args.force,
    )
    print(
        f"✓ Hydrated {summary['total']} runs ({summary['priced']} priced, "
        f"{summary['hashed_evidence']} evidence hashes, "
        f"{summary['backfilled_cache_diag']} cache backfills) -> {args.db}"
    )


if __name__ == "__main__":
    main()
