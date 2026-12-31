#!/usr/bin/env python3
"""Regression tests for batch-loaded runs/pricing and per-export evidence hash caching."""

import copy
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = WORKSPACE_ROOT / "scripts"
DASHBOARD_DIR = WORKSPACE_ROOT / "dashboard"
for p in (str(SCRIPTS_DIR), str(DASHBOARD_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_data  # noqa: E402
import campaign  # noqa: E402
import ledger  # noqa: E402


def _write_evidence(path: Path, payload: str) -> str:
    path.write_text(payload, encoding="utf-8")
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _seed_sample_db(tmp_path: Path):
    """Create a temp SQLite DB with multiple tasks, live/fixture runs, effort-suffixed & unpriced models."""
    db_path = tmp_path / "usage.db"
    conn = ledger.get_connection(db_path)
    ledger.seed_pricing(conn=conn)

    ev_dir = tmp_path / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    unique_live_evidence = set()

    run_specs = [
        # Pair 1: exact priced model
        ("TASK-A", "baseline", 1, "gemini-2.5-pro", "live", 10000, 2000, 1500),
        ("TASK-A", "icm", 1, "gemini-2.5-pro", "live", 4000, 5000, 1200),
        ("TASK-A", "baseline", 2, "gemini-2.5-pro", "live", 11000, 1000, 1400),
        ("TASK-A", "icm", 2, "gemini-2.5-pro", "live", 4200, 4800, 1100),
        # Pair 2: effort-suffixed model resolving via base_model_id
        ("TASK-B", "baseline", 1, "claude-sonnet-5-5-low", "live", 12000, 3000, 2000),
        ("TASK-B", "icm", 1, "claude-sonnet-5-5-low", "live", 5000, 6000, 1500),
        # Pair 3: undeclared/unpriced model
        ("TASK-C", "baseline", 1, "swe-2-max-lightning", "live", 8000, 1000, 900),
        ("TASK-C", "icm", 1, "swe-2-max-lightning", "live", 3000, 2000, 700),
        # Fixture run (should not trigger disk evidence hashing)
        ("TASK-D", "baseline", 1, "gemini-2.5-pro", "fixture", 5000, 500, 500),
    ]

    for idx, (tid, arm, ridx, model, source_kind, inp, cache, out) in enumerate(
        run_specs, start=1
    ):
        ev_ref = None
        ev_hash = None
        ev_status = "unverified"
        if source_kind == "live":
            ev_file = ev_dir / f"run_{idx}_{tid}_{arm}.json"
            ev_hash = _write_evidence(
                ev_file, json.dumps({"run": idx, "task": tid, "arm": arm})
            )
            ev_ref = str(ev_file)
            ev_status = "verified"
            unique_live_evidence.add(ev_ref)

        ledger.record_run(
            task_id=tid,
            arm=arm,
            model=model,
            run_index=ridx,
            timestamp=f"2026-04-01T00:00:{idx:02d}Z",
            input_tokens=inp,
            cache_read_tokens=cache,
            output_tokens=out,
            num_turns=4,
            duration_seconds=12.5,
            source_kind=source_kind,
            evidence_status=ev_status,
            evidence_ref=ev_ref,
            evidence_hash=ev_hash,
            execution_status="completed",
            verification_status="passed",
            conn=conn,
        )

    conn.close()
    return db_path, unique_live_evidence


def test_build_data_payload_bounded_sql_and_single_pass_hashing(tmp_path):
    """build_data_payload must execute <10 SQL queries and hash each live evidence file at most once."""
    db_path, unique_live_evidence = _seed_sample_db(tmp_path)

    sql_queries = []
    orig_get_conn = ledger.get_connection

    def traced_get_conn(dp=None):
        c = orig_get_conn(dp)
        c.set_trace_callback(sql_queries.append)
        return c

    validate_calls = []
    orig_validate = ledger.validate_evidence_file

    def counted_validate(file_path, expected_hash=None, evidence_cache=None):
        validate_calls.append(str(file_path))
        return orig_validate(
            file_path, expected_hash=expected_hash, evidence_cache=evidence_cache
        )

    sha_calls = []
    orig_sha = hashlib.sha256

    def counted_sha(*args, **kwargs):
        sha_calls.append(1)
        return orig_sha(*args, **kwargs)

    with (
        patch.object(ledger, "get_connection", side_effect=traced_get_conn),
        patch.object(ledger, "validate_evidence_file", side_effect=counted_validate),
        patch.object(hashlib, "sha256", side_effect=counted_sha),
    ):
        payload = build_data.build_data_payload(db_path=db_path)

    assert len(sql_queries) < 10, (
        f"Expected <10 SQL queries, got {len(sql_queries)}: {sql_queries}"
    )
    assert len(validate_calls) == len(unique_live_evidence), (
        f"Expected {len(unique_live_evidence)} validate_evidence_file calls, got {len(validate_calls)}"
    )
    assert len(sha_calls) == len(unique_live_evidence), (
        f"Expected {len(unique_live_evidence)} sha256 calls, got {len(sha_calls)}"
    )

    assert payload["has_data"] is True
    assert payload["is_demo_report"] is False
    assert len(payload["runs"]) == 9
    assert len(payload["cascade"]) > 0
    assert all(item["is_simulation"] is True for item in payload["cascade"])
    assert payload["campaign"] is not None
    assert payload["campaign"]["has_measured_data"] is True


def test_cumulative_savings_does_not_mutate_preloaded_runs_across_simulator_passes(
    tmp_path,
):
    """Simulator overrides must never mutate preloaded_runs or leak across model passes."""
    db_path, _ = _seed_sample_db(tmp_path)
    conn = ledger.get_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM pricing")
        pricing_cache = {r["model"]: dict(r) for r in cur.fetchall()}
        cur.execute("SELECT * FROM runs ORDER BY id ASC")
        raw_runs = [dict(r) for r in cur.fetchall()]
        snapshot = copy.deepcopy(raw_runs)
        evidence_cache = {}

        actual = ledger.cumulative_savings(
            conn=conn,
            preloaded_runs=raw_runs,
            pricing_cache=pricing_cache,
            evidence_cache=evidence_cache,
        )
        sim_a = ledger.cumulative_savings(
            conn=conn,
            model_override="gemini-2.5-pro",
            preloaded_runs=raw_runs,
            pricing_cache=pricing_cache,
            evidence_cache=evidence_cache,
        )
        sim_b = ledger.cumulative_savings(
            conn=conn,
            model_override="claude-opus-5-5",
            preloaded_runs=raw_runs,
            pricing_cache=pricing_cache,
            evidence_cache=evidence_cache,
        )
        actual_again = ledger.cumulative_savings(
            conn=conn,
            preloaded_runs=raw_runs,
            pricing_cache=pricing_cache,
            evidence_cache=evidence_cache,
        )
    finally:
        conn.close()

    assert raw_runs == snapshot, (
        "preloaded_runs was mutated during cumulative_savings passes"
    )
    assert actual["is_simulation"] is False
    assert sim_a["is_simulation"] is True
    assert sim_b["is_simulation"] is True
    assert sim_a["total_baseline_cost_usd"] != sim_b["total_baseline_cost_usd"]
    assert actual == actual_again


def test_pricing_cache_exact_base_fallback_and_declared_autoseed(tmp_path):
    """get_pricing resolves exact & base_model_id from pricing_cache without SQL and only auto-seeds missing declared models."""
    db_path = tmp_path / "pricing_test.db"
    conn = ledger.get_connection(db_path)
    try:
        ledger.seed_pricing(conn=conn)
        cur = conn.cursor()
        cur.execute("SELECT * FROM pricing")
        pricing_cache = {r["model"]: dict(r) for r in cur.fetchall()}

        queries = []
        conn.set_trace_callback(queries.append)

        # Exact match -> 0 SQL
        exact = ledger.get_pricing(
            "gemini-2.5-pro", conn=conn, pricing_cache=pricing_cache
        )
        assert exact["model"] == "gemini-2.5-pro"

        # Effort-suffixed fallback -> 0 SQL
        fallback = ledger.get_pricing(
            "claude-sonnet-5-5-low", conn=conn, pricing_cache=pricing_cache
        )
        assert fallback["model"] == "claude-sonnet-5-5"

        # Undeclared unknown model -> ValueError with 0 SQL
        with pytest.raises(ValueError):
            ledger.get_pricing(
                "undeclared-nonexistent-model", conn=conn, pricing_cache=pricing_cache
            )

        assert queries == [], (
            f"Expected 0 SQL queries for cached/undeclared lookups, got {queries}"
        )

        # Missing declared model -> triggers auto-seed and populates cache
        removed = pricing_cache.pop("gemini-2.5-pro")
        seeded = ledger.get_pricing(
            "gemini-2.5-pro", conn=conn, pricing_cache=pricing_cache
        )
        assert seeded["model"] == removed["model"]
        assert "gemini-2.5-pro" in pricing_cache
    finally:
        conn.close()


def test_validate_evidence_file_and_eligibility_cache_hits(tmp_path):
    """evidence_cache skips disk reads on repeated validation and preserves approved vs permissive missing-file policy."""
    ev_file = tmp_path / "ev.json"
    ev_hash = _write_evidence(ev_file, '{"ok": true}')
    evidence_cache = {}

    sha_calls = 0
    orig_sha = hashlib.sha256

    def counted_sha(*args, **kwargs):
        nonlocal sha_calls
        sha_calls += 1
        return orig_sha(*args, **kwargs)

    run = {
        "source_kind": "live",
        "evidence_status": "verified",
        "evidence_ref": str(ev_file),
        "evidence_hash": ev_hash,
        "input_tokens": 100,
        "output_tokens": 50,
        "cost_usd": 0.01,
        "cost_status": "complete",
        "execution_status": "completed",
        "verification_status": "passed",
    }

    with patch.object(hashlib, "sha256", side_effect=counted_sha):
        r1 = ledger.validate_evidence_file(
            ev_file, ev_hash, evidence_cache=evidence_cache
        )
        r2 = ledger.validate_evidence_file(
            ev_file, ev_hash, evidence_cache=evidence_cache
        )
        e1 = ledger.evaluate_run_eligibility(
            run, capture_policy="approved", evidence_cache=evidence_cache
        )
        e2 = ledger.evaluate_run_eligibility(
            run, capture_policy="approved", evidence_cache=evidence_cache
        )

    assert sha_calls == 1
    assert r1 == r2
    assert r1["is_valid"] is True
    assert e1 == e2
    assert e1["provenance_valid"] is True

    # Missing file behavior differs between approved and permissive policies
    missing_run = dict(run, evidence_ref=str(tmp_path / "does_not_exist.json"))
    approved_missing = ledger.evaluate_run_eligibility(
        missing_run, capture_policy="approved", evidence_cache=evidence_cache
    )
    permissive_missing = ledger.evaluate_run_eligibility(
        missing_run, capture_policy="permissive", evidence_cache=evidence_cache
    )
    assert approved_missing["provenance_valid"] is False
    assert "evidence_file_missing" in approved_missing["exclusion_reasons"]
    assert permissive_missing["provenance_valid"] is True


def test_campaign_report_single_pass_empirical_check_and_reused_runs(tmp_path):
    """generate_campaign_report evaluates _is_slot_empirical_measured at most once per slot and avoids SQL when runs are preloaded."""
    db_path, _ = _seed_sample_db(tmp_path)
    conn = ledger.get_connection(db_path)
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM runs ORDER BY id ASC")
        raw_runs = [dict(r) for r in cur.fetchall()]

        queries = []
        conn.set_trace_callback(queries.append)

        emp_calls = 0
        orig_emp = campaign._is_slot_empirical_measured

        def counted_emp(*args, **kwargs):
            nonlocal emp_calls
            emp_calls += 1
            return orig_emp(*args, **kwargs)

        evidence_cache = {}
        with patch.object(
            campaign, "_is_slot_empirical_measured", side_effect=counted_emp
        ):
            rep = campaign.generate_campaign_report(
                runs=raw_runs,
                conn=conn,
                db_path=db_path,
                strict_manifest=False,
                evidence_cache=evidence_cache,
            )
    finally:
        conn.close()

    assert queries == [], (
        f"Expected 0 SQL queries when preloaded runs passed, got {queries}"
    )
    assert emp_calls <= len(raw_runs), (
        f"Expected at most {len(raw_runs)} _is_slot_empirical_measured calls, got {emp_calls}"
    )
    assert rep["has_measured_data"] is True
    assert rep["total_scheduled"] == len(raw_runs)


def test_normalize_task_run_refs_typed_equality_edge_cases_and_zero_json_dumps():
    """_normalize_task_run_refs distinguishes JSON types and avoids json.dumps for standard JSON payloads."""
    base_runs = [
        {
            "id": 1,
            "flag": True,
            "off": False,
            "count": 1,
            "zero": 0.0,
            "score": float("nan"),
            "meta": {"a": 1, "b": {"x": True, "y": None}},
            "tags": ["alpha", 1, {"k": "v"}],
            "note": None,
        },
        {
            "id": 2,
            "flag": False,
            "count": 2,
            "tags": [1, 2],
        },
    ]

    # Run 1 unchanged except dict key insertion order and distinct NaN instance -> collapses to bare id
    task_unchanged = {
        "task_id": "T-EQUAL",
        "arms": {
            "baseline": {
                "runs": [
                    {
                        "id": 1,
                        "flag": True,
                        "off": False,
                        "count": 1,
                        "zero": 0.0,
                        "score": float("nan"),
                        "meta": {"b": {"y": None, "x": True}, "a": 1},
                        "tags": ["alpha", 1, {"k": "v"}],
                        "note": None,
                    }
                ]
            }
        },
        "excluded_runs": [
            {
                "id": 2,
                "flag": False,
                "count": 2,
                "tags": [1, 2],
            }
        ],
    }

    # Run 1 with Python-equal but JSON-distinct scalar types & nested list diff -> emits delta
    task_diffs = {
        "task_id": "T-DIFF",
        "arms": {
            "baseline": {
                "runs": [
                    {
                        "id": 1,
                        "flag": 1,  # True vs 1
                        "off": 0,  # False vs 0
                        "count": 1.0,  # 1 vs 1.0
                        "zero": -0.0,  # 0.0 vs -0.0
                        "score": float("nan"),  # NaN == NaN -> unchanged
                        "meta": {
                            "a": 1,
                            "b": {"x": 1, "y": None},
                        },  # nested bool vs int
                        "tags": ["alpha", True, {"k": "v"}],  # nested list int vs bool
                        "note": None,
                    }
                ]
            }
        },
        "excluded_runs": [
            {
                "id": 2,
                "flag": 0,  # False vs 0
                "tags": [1, 3],  # nested list diff
                "extra": "excluded_reason",
                # "count" removed
            }
        ],
    }

    with patch.object(
        build_data.json,
        "dumps",
        side_effect=AssertionError("json.dumps must not be called"),
    ):
        normalized = build_data._normalize_task_run_refs(
            [task_unchanged, task_diffs], base_runs
        )

    # Identical payload (including reordered dict keys and NaN) collapses to bare run IDs
    assert normalized[0]["arms"]["baseline"]["runs"] == [1]
    assert normalized[0]["excluded_runs"] == [2]

    # JSON-distinct scalar types and nested diffs emit exact delta tuples
    diff_ref = normalized[1]["arms"]["baseline"]["runs"][0]
    assert isinstance(diff_ref, list)
    run_id, changed, removed = diff_ref
    assert run_id == 1
    assert removed == []
    assert set(changed.keys()) == {"flag", "off", "count", "zero", "meta", "tags"}
    assert changed["flag"] == 1 and type(changed["flag"]) is int
    assert changed["off"] == 0 and type(changed["off"]) is int
    assert changed["count"] == 1.0 and type(changed["count"]) is float
    assert changed["zero"] == 0.0 and str(changed["zero"]) == "-0.0"
    assert changed["meta"] == {"a": 1, "b": {"x": 1, "y": None}}
    assert changed["tags"] == ["alpha", True, {"k": "v"}]

    # Excluded runs also normalize into delta tuples
    excl_ref = normalized[1]["excluded_runs"][0]
    assert excl_ref == [
        2,
        {"flag": 0, "tags": [1, 3], "extra": "excluded_reason"},
        ["count"],
    ]


def test_normalize_task_run_refs_nonstandard_types_fallback():
    """Non-standard JSON containers (tuples, non-string dict keys) fall back to json.dumps semantics."""
    base_runs = [
        {
            "id": 10,
            "seq": [1, 2],
            "mapping": {"1": "a"},
        }
    ]
    tasks = [
        {
            "task_id": "T-FALLBACK",
            "arms": {
                "icm": {
                    "runs": [
                        {
                            "id": 10,
                            "seq": (
                                1,
                                2,
                            ),  # tuple serializes identically to list [1, 2]
                            "mapping": {
                                1: "a"
                            },  # int key serializes identically to "1"
                        }
                    ]
                }
            },
        }
    ]

    normalized = build_data._normalize_task_run_refs(tasks, base_runs)
    assert normalized[0]["arms"]["icm"]["runs"] == [10]
