#!/usr/bin/env python3
"""Unit and round-trip tests for scripts/hydrate_db.py."""

import json
import sys
from pathlib import Path

import pytest

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = WORKSPACE_ROOT / "scripts"
DASHBOARD_DIR = WORKSPACE_ROOT / "dashboard"
for p in (str(SCRIPTS_DIR), str(DASHBOARD_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_data  # noqa: E402
import hydrate_db  # noqa: E402


def test_hydrate_round_trip_matches_snapshot(tmp_path):
    snapshot_path = WORKSPACE_ROOT / "dashboard" / "public" / "data.json"
    original = json.loads(snapshot_path.read_text(encoding="utf-8"))
    # The active correction is intentionally not a DB-hydration format. The
    # existing historical SQLite replay remains tested using its exact earlier
    # comparison scope copied into a disposable diagnostic fixture.
    review = original.pop("cost_review", None)
    if review:
        original["runs"] = [
            r
            for r in original["runs"]
            if r["manifest_id"] not in review["provisional_campaign_counts"]
        ]
        assert len(original["runs"]) == review["historical_record_count"]
        snapshot_path = tmp_path / "historical-diagnostic.json"
        snapshot_path.write_text(json.dumps(original), encoding="utf-8")
    db_path = tmp_path / "usage.db"

    summary = hydrate_db.hydrate_db_from_snapshot(
        snapshot_path=snapshot_path,
        db_path=db_path,
        workspace_root=WORKSPACE_ROOT,
        overwrite=True,
    )

    expected_runs = len(original["runs"])
    expected_priced = sum(1 for r in original["runs"] if r.get("cost_usd") is not None)
    assert summary["inserted"] == expected_runs
    assert summary["total"] == expected_runs
    assert summary["priced"] == expected_priced
    assert summary["hashed_evidence"] == expected_runs

    rebuilt = build_data.build_data_payload(db_path=db_path)
    assert len(rebuilt["runs"]) == expected_runs
    assert (
        sum(1 for r in rebuilt["runs"] if r.get("cost_usd") is not None)
        == expected_priced
    )
    assert rebuilt["iteration_lineage"]["has_data"] is True
    assert rebuilt["headline"]["sentence"] == original["headline"]["sentence"]


def test_hydrate_refuses_overwrite_without_force(tmp_path):
    snapshot_path = tmp_path / "ordinary-snapshot.json"
    snapshot_path.write_text('{"runs":[]}', encoding="utf-8")
    db_path = tmp_path / "existing.db"
    db_path.write_text("placeholder", encoding="utf-8")

    with pytest.raises(FileExistsError):
        hydrate_db.hydrate_db_from_snapshot(
            snapshot_path=snapshot_path, db_path=db_path
        )


def test_hydrate_single_read_parallel_dedup_and_backfill_parity(tmp_path, monkeypatch):
    """Hydration reads each unique evidence file once, backfills cache diagnostics, and preserves deterministic order."""
    import hashlib
    import threading
    import ledger

    ws_root = tmp_path / "ws"
    ev_dir = ws_root / "experiments" / "evidence"
    ev_dir.mkdir(parents=True)

    ndjson_with_diag = (
        "\n".join(
            [
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_index": 1,
                            "step_type": "agent_response",
                            "usage": {"input_tokens": 1000, "cache_read_tokens": 200},
                        },
                    }
                ),
                json.dumps(
                    {
                        "event": "step_update",
                        "step_update": {
                            "step_index": 2,
                            "step_type": "agent_response",
                            "usage": {"input_tokens": 500, "cache_read_tokens": 800},
                        },
                    }
                ),
            ]
        )
        + "\n"
    )
    ndjson_no_diag = '{"event":"done","status":"ok"}\n'
    ndjson_malformed = (
        '{not valid json\n{"event":"step_update","step_type":"agent_response"}\n'
    )

    shared_file = ev_dir / "shared_diag.ndjson"
    shared_file.write_text(ndjson_with_diag, encoding="utf-8")
    malformed_file = ev_dir / "malformed.ndjson"
    malformed_file.write_text(ndjson_malformed, encoding="utf-8")

    runs = [
        # Run 0: shared file, llm_calls_count is None -> should backfill
        {
            "task_id": "HYD-SHARED-1",
            "arm": "baseline",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "timestamp": "2026-12-01T00:00:01+00:00",
            "input_tokens": 1500,
            "output_tokens": 200,
            "total_tokens": 1700,
            "num_turns": 2,
            "duration_seconds": 5.0,
            "source_kind": "live",
            "evidence_status": "verified",
            "evidence_ref": "shared_diag.ndjson",
            "tool_calls_count": 4,
            "llm_calls_count": None,
            "is_simulation": False,
            "loop_detected": False,
        },
        # Run 1: same shared file, llm_calls_count already set -> must NOT overwrite or re-read
        {
            "task_id": "HYD-SHARED-2",
            "arm": "icm",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "timestamp": "2026-12-01T00:00:02+00:00",
            "input_tokens": 1500,
            "output_tokens": 200,
            "total_tokens": 1700,
            "num_turns": 2,
            "duration_seconds": 4.0,
            "source_kind": "live",
            "evidence_status": "verified",
            "evidence_ref": "shared_diag.ndjson",
            "tool_calls_count": 4,
            "llm_calls_count": 99,
            "is_simulation": False,
            "loop_detected": False,
        },
        # Run 2: malformed NDJSON -> hashed cleanly, no crash, no backfill
        {
            "task_id": "HYD-MALFORMED",
            "arm": "baseline",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "timestamp": "2026-12-01T00:00:03+00:00",
            "input_tokens": 100,
            "output_tokens": 50,
            "total_tokens": 150,
            "num_turns": 1,
            "duration_seconds": 1.0,
            "source_kind": "live",
            "evidence_status": "verified",
            "evidence_ref": "malformed.ndjson",
            "tool_calls_count": 1,
            "llm_calls_count": None,
            "is_simulation": False,
            "loop_detected": False,
        },
        # Run 3: missing evidence file -> not hashed, not backfilled
        {
            "task_id": "HYD-MISSING",
            "arm": "baseline",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "timestamp": "2026-12-01T00:00:04+00:00",
            "input_tokens": 100,
            "output_tokens": 50,
            "total_tokens": 150,
            "num_turns": 1,
            "duration_seconds": 1.0,
            "source_kind": "live",
            "evidence_status": "verified",
            "evidence_ref": "does_not_exist.ndjson",
            "tool_calls_count": 0,
            "llm_calls_count": None,
            "is_simulation": False,
            "loop_detected": False,
        },
    ]

    # Add 20 more runs with distinct files to exercise parallel ThreadPoolExecutor chunking
    for i in range(20):
        fname = f"run_{i:02d}.ndjson"
        content = ndjson_with_diag if i % 2 == 0 else ndjson_no_diag
        (ev_dir / fname).write_text(content, encoding="utf-8")
        runs.append(
            {
                "task_id": f"HYD-{i:03d}",
                "arm": "icm",
                "model": "gpt-6.2-sol",
                "run_index": 1,
                "timestamp": f"2026-12-01T00:01:{i:02d}+00:00",
                "input_tokens": 1000 + i,
                "output_tokens": 100,
                "total_tokens": 1100 + i,
                "num_turns": 1,
                "duration_seconds": 2.0,
                "source_kind": "live",
                "evidence_status": "verified",
                "evidence_ref": fname,
                "tool_calls_count": 2,
                "llm_calls_count": None,
                "is_simulation": False,
                "loop_detected": False,
            }
        )

    snapshot_path = tmp_path / "snapshot.json"
    snapshot_path.write_text(json.dumps({"runs": runs}), encoding="utf-8")
    db_path = tmp_path / "hydrated.db"

    read_counts: dict[str, int] = {}
    read_lock = threading.Lock()
    orig_open = Path.open

    def counted_open(self: Path, mode="r", *args, **kwargs):
        resolved = str(self.resolve())
        if mode == "rb" and self.parent == ev_dir:
            with read_lock:
                read_counts[resolved] = read_counts.get(resolved, 0) + 1
        return orig_open(self, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", counted_open)

    summary = hydrate_db.hydrate_db_from_snapshot(
        snapshot_path=snapshot_path,
        db_path=db_path,
        workspace_root=ws_root,
        pricing_path=WORKSPACE_ROOT / "config" / "PRICING.json",
        overwrite=True,
    )

    # 22 unique existing files (shared_diag + malformed + 20 run_XX), each read strictly once
    assert len(read_counts) == 22
    assert all(count == 1 for count in read_counts.values()), (
        f"Expected single read per file, got: {read_counts}"
    )

    # 23 runs had existing files (2 shared + 1 malformed + 20 run_XX); 11 runs backfilled (1 shared + 10 even run_XX)
    assert summary["inserted"] == 24
    assert summary["total"] == 24
    assert summary["hashed_evidence"] == 23
    assert summary["backfilled_cache_diag"] == 11

    conn = ledger.get_connection(db_path)
    try:
        rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM runs ORDER BY id ASC").fetchall()
        ]
    finally:
        conn.close()

    # Deterministic order preserved
    assert [r["task_id"] for r in rows] == [r["task_id"] for r in runs]
    assert [r["id"] for r in rows] == list(range(1, len(runs) + 1))

    # Exact hash and backfill parity
    expected_shared_hash = hashlib.sha256(shared_file.read_bytes()).hexdigest()
    assert rows[0]["evidence_hash"] == expected_shared_hash
    assert rows[0]["llm_calls_count"] == 2
    assert rows[0]["peak_context_tokens"] == 1300
    assert rows[0]["avg_fresh_input_per_call"] == 500.0
    assert rows[0]["cache_bust_count"] == 0
    assert rows[0]["tools_per_llm_call"] == 2.0

    # Pre-populated llm_calls_count preserved
    assert rows[1]["evidence_hash"] == expected_shared_hash
    assert rows[1]["llm_calls_count"] == 99

    # Malformed file hashed cleanly without backfill
    assert (
        rows[2]["evidence_hash"]
        == hashlib.sha256(malformed_file.read_bytes()).hexdigest()
    )
    assert rows[2]["llm_calls_count"] is None

    # Missing file not hashed
    assert rows[3]["evidence_hash"] is None
    assert rows[3]["llm_calls_count"] is None
