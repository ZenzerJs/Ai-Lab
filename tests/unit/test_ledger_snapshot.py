"""Unit tests for the immutable in-memory LedgerSnapshot read model."""

import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = ROOT / "scripts"
DASHBOARD_DIR = ROOT / "dashboard"
for p in (str(SCRIPTS_DIR), str(DASHBOARD_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_data  # noqa: E402
import campaign  # noqa: E402
import ledger  # noqa: E402


def _write_evidence(tmp_path: Path, name: str, content: str) -> tuple[str, str]:
    ev_file = tmp_path / name
    ev_file.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(ev_file.read_bytes()).hexdigest()
    return str(ev_file), digest


def _seed_sample_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "snapshot_test.db"
    conn = ledger.get_connection(db_path)
    try:
        ledger.seed_pricing(conn=conn)

        ev1_path, ev1_hash = _write_evidence(
            tmp_path, "live_t1_base.ndjson", '{"event":"done","arm":"baseline"}\n'
        )
        ev2_path, ev2_hash = _write_evidence(
            tmp_path, "live_t1_icm.ndjson", '{"event":"done","arm":"icm"}\n'
        )
        ev3_path, ev3_hash = _write_evidence(
            tmp_path, "live_t2_shared.ndjson", '{"event":"done","shared":true}\n'
        )
        ev_bad_path, _ = _write_evidence(
            tmp_path, "live_t3_bad.ndjson", '{"event":"tampered"}\n'
        )

        rows = [
            # Live verified pair with effort-suffixed model (fallback to base_model_id)
            dict(
                task_id="SNAP-001",
                arm="baseline",
                model="claude-sonnet-5-5-high",
                run_index=1,
                input_tokens=10000,
                cache_read_tokens=2000,
                output_tokens=1500,
                thinking_tokens=0,
                total_tokens=13500,
                num_turns=3,
                duration_seconds=12.0,
                source_kind="live",
                evidence_status="verified",
                evidence_ref=ev1_path,
                evidence_hash=ev1_hash,
                execution_status="completed",
                verification_status="passed",
                cost_status="usage_estimate",
                cost_usd=None,
                is_simulation=0,
            ),
            dict(
                task_id="SNAP-001",
                arm="icm",
                model="claude-sonnet-5-5-high",
                run_index=1,
                input_tokens=5000,
                cache_read_tokens=4000,
                output_tokens=1000,
                thinking_tokens=0,
                total_tokens=10000,
                num_turns=2,
                duration_seconds=8.0,
                source_kind="live",
                evidence_status="verified",
                evidence_ref=ev2_path,
                evidence_hash=ev2_hash,
                execution_status="completed",
                verification_status="passed",
                cost_status="usage_estimate",
                cost_usd=None,
                is_simulation=0,
            ),
            # Shared evidence file across two runs (should only hash once)
            dict(
                task_id="SNAP-002",
                arm="baseline",
                model="gpt-6.2-sol",
                run_index=1,
                input_tokens=8000,
                cache_read_tokens=1000,
                output_tokens=1200,
                thinking_tokens=0,
                total_tokens=10200,
                num_turns=2,
                duration_seconds=9.5,
                source_kind="live",
                evidence_status="verified",
                evidence_ref=ev3_path,
                evidence_hash=ev3_hash,
                execution_status="completed",
                verification_status="passed",
                cost_status="usage_estimate",
                cost_usd=None,
                is_simulation=0,
            ),
            dict(
                task_id="SNAP-002",
                arm="icm",
                model="gpt-6.2-sol",
                run_index=1,
                input_tokens=4000,
                cache_read_tokens=2000,
                output_tokens=800,
                thinking_tokens=0,
                total_tokens=6800,
                num_turns=2,
                duration_seconds=6.5,
                source_kind="live",
                evidence_status="verified",
                evidence_ref=ev3_path,
                evidence_hash=ev3_hash,
                execution_status="completed",
                verification_status="passed",
                cost_status="usage_estimate",
                cost_usd=None,
                is_simulation=0,
            ),
            # Partial / incomplete cost run + mismatched evidence hash run
            dict(
                task_id="SNAP-003",
                arm="baseline",
                model="gpt-6.2-sol",
                run_index=1,
                input_tokens=6000,
                cache_read_tokens=0,
                output_tokens=500,
                thinking_tokens=0,
                total_tokens=6500,
                num_turns=1,
                duration_seconds=5.0,
                source_kind="live",
                evidence_status="verified",
                evidence_ref=ev1_path,
                evidence_hash=ev1_hash,
                execution_status="completed",
                verification_status="passed",
                cost_status="incomplete",
                cost_usd=None,
                is_simulation=0,
                exclusion_reasons=json.dumps(["partial_telemetry"]),
            ),
            dict(
                task_id="SNAP-003",
                arm="icm",
                model="gpt-6.2-sol",
                run_index=1,
                input_tokens=3000,
                cache_read_tokens=0,
                output_tokens=400,
                thinking_tokens=0,
                total_tokens=3400,
                num_turns=1,
                duration_seconds=4.0,
                source_kind="live",
                evidence_status="verified",
                evidence_ref=ev_bad_path,
                evidence_hash="0" * 64,
                execution_status="completed",
                verification_status="passed",
                cost_status="usage_estimate",
                cost_usd=None,
                is_simulation=0,
            ),
            # Fixture run (non-live)
            dict(
                task_id="SNAP-004",
                arm="baseline",
                model="gpt-6.2-sol",
                run_index=1,
                input_tokens=1000,
                cache_read_tokens=0,
                output_tokens=200,
                thinking_tokens=0,
                total_tokens=1200,
                num_turns=1,
                duration_seconds=1.0,
                source_kind="fixture",
                evidence_status="unverified",
                evidence_ref=None,
                evidence_hash=None,
                execution_status="completed",
                verification_status="passed",
                cost_status="usage_estimate",
                cost_usd=0.01,
                is_simulation=0,
            ),
        ]

        cols = [
            "task_id",
            "arm",
            "model",
            "run_index",
            "timestamp",
            "input_tokens",
            "cache_read_tokens",
            "output_tokens",
            "thinking_tokens",
            "total_tokens",
            "num_turns",
            "duration_seconds",
            "source_kind",
            "evidence_status",
            "evidence_ref",
            "evidence_hash",
            "execution_status",
            "verification_status",
            "cost_status",
            "cost_usd",
            "is_simulation",
            "exclusion_reasons",
        ]
        placeholders = ",".join("?" for _ in cols)
        for idx, r in enumerate(rows, start=1):
            r.setdefault("timestamp", f"2026-12-01T00:0{idx}:00+00:00")
            r.setdefault("exclusion_reasons", None)
            conn.execute(
                f"INSERT INTO runs ({','.join(cols)}) VALUES ({placeholders})",
                [r[c] for c in cols],
            )
        conn.commit()
    finally:
        conn.close()
    return db_path


def test_ledger_snapshot_immutability(tmp_path: Path):
    """LedgerSnapshot and all nested collections/mappings must be strictly immutable."""
    db_path = _seed_sample_db(tmp_path)
    snap = ledger.LedgerSnapshot.from_db(db_path=db_path)

    with pytest.raises(AttributeError):
        snap.runs = ()  # type: ignore[misc]
    with pytest.raises(AttributeError):
        del snap._runs  # type: ignore[misc]

    assert isinstance(snap.runs, tuple)
    assert isinstance(snap.pricing_rows, tuple)
    assert isinstance(snap.task_model_keys, tuple)

    with pytest.raises(TypeError):
        snap.runs[0]["cost_usd"] = 999.0  # type: ignore[index]
    with pytest.raises(TypeError):
        snap.pricing_rows[0]["input_usd_per_mtok"] = 0.0  # type: ignore[index]
    with pytest.raises(TypeError):
        snap.pricing_by_model["injected"] = {}  # type: ignore[index]
    with pytest.raises(TypeError):
        snap.runs_by_task_model[("SNAP-001", "gpt-5.4")] = ()  # type: ignore[index]
    with pytest.raises(TypeError):
        snap.source_kind_counts["live"] = 0  # type: ignore[index]

    prov = snap.get_provenance(snap.runs[0])
    assert prov is not None
    with pytest.raises(TypeError):
        prov["provenance_valid"] = False  # type: ignore[index]

    # Running multiple simulator passes must not mutate snapshot contents
    before_costs = [r.get("cost_usd") for r in snap.runs]
    before_statuses = [r.get("cost_status") for r in snap.runs]
    before_sims = [r.get("is_simulation") for r in snap.runs]

    for p in snap.pricing_rows[:5]:
        ledger.cumulative_savings(snapshot=snap, model_override=p["model"])

    assert [r.get("cost_usd") for r in snap.runs] == before_costs
    assert [r.get("cost_status") for r in snap.runs] == before_statuses
    assert [r.get("is_simulation") for r in snap.runs] == before_sims


def test_build_data_payload_sql_query_limit_and_evidence_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """build_data_payload must execute only 2 SELECT queries and hash each live evidence file at most once."""
    db_path = _seed_sample_db(tmp_path)

    sql_statements: List[str] = []
    orig_get_conn = ledger.get_connection

    def traced_get_connection(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        conn = orig_get_conn(*args, **kwargs)
        conn.set_trace_callback(lambda stmt: sql_statements.append(stmt))
        return conn

    val_calls: List[str] = []
    orig_validate = ledger.validate_evidence_file

    def counted_validate(file_path: Any, expected_hash: Any = None) -> Dict[str, Any]:
        val_calls.append(str(Path(file_path).resolve()))
        return orig_validate(file_path, expected_hash)

    monkeypatch.setattr(ledger, "get_connection", traced_get_connection)
    monkeypatch.setattr(ledger, "validate_evidence_file", counted_validate)

    payload = build_data.build_data_payload(db_path=db_path)

    selects = [
        s.strip() for s in sql_statements if s.strip().upper().startswith("SELECT")
    ]
    assert len(selects) == 2, (
        f"Expected strictly 2 SELECT queries, got {len(selects)}: {selects}"
    )
    assert any("FROM pricing" in s for s in selects)
    assert any("FROM runs" in s for s in selects)

    # 4 unique live evidence files exist across 6 live runs (ev1 shared by 2 runs, ev3 shared by 2 runs)
    assert len(val_calls) == 4
    assert len(set(val_calls)) == 4
    assert payload["has_data"] is True
    assert len(payload["cascade"]) >= 17


def test_snapshot_cascade_parity_all_simulator_models(tmp_path: Path):
    """Every simulator model override must match between snapshot, standalone, and fast aggregate paths."""
    db_path = _seed_sample_db(tmp_path)
    conn = ledger.get_connection(db_path)
    try:
        snap = ledger.LedgerSnapshot.from_connection(conn)
        ordered_models, hidden_models, show_if_recorded = (
            build_data._load_pricing_display_config()
        )
        recorded_models = {r["model"] for r in snap.runs if r.get("model")}
        sim_models = [
            p["model"]
            for p in snap.pricing_rows
            if p["model"] not in hidden_models
            or (p["model"] in show_if_recorded and p["model"] in recorded_models)
        ]
        assert len(sim_models) >= 17

        # Actuals parity
        standalone_actual = ledger.cumulative_savings(conn=conn)
        snapshot_actual = ledger.cumulative_savings(snapshot=snap)
        assert snapshot_actual == standalone_actual

        # Cascade parity across every simulator model
        cascade_keys = (
            "has_measured_data",
            "is_simulation",
            "counter_semantics_qualification",
            "total_runs",
            "total_baseline_cost_usd",
            "total_icm_cost_usd",
            "total_baseline_tokens",
            "total_icm_tokens",
            "cumulative_savings_usd",
            "cumulative_savings_percent",
            "cost_per_mtok_baseline",
            "cost_per_mtok_icm",
            "savings_usd_per_mtok",
            "projected_savings_10m",
            "projected_savings_100m",
        )
        for model_id in sim_models:
            standalone_sim = ledger.cumulative_savings(
                conn=conn, model_override=model_id
            )
            snapshot_sim_full = ledger.cumulative_savings(
                snapshot=snap, model_override=model_id
            )
            snapshot_sim_lite = ledger.cumulative_savings(
                snapshot=snap,
                model_override=model_id,
                include_task_details=False,
            )
            assert snapshot_sim_full == standalone_sim
            for key in cascade_keys:
                assert snapshot_sim_lite[key] == standalone_sim[key], (
                    f"Mismatch on {model_id}.{key}"
                )
    finally:
        conn.close()


def test_campaign_report_snapshot_parity_and_zero_rehash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """generate_campaign_report with snapshot must match conn-backed report with 0 SQL and 0 disk hashes."""
    db_path = _seed_sample_db(tmp_path)
    conn = ledger.get_connection(db_path)
    try:
        snap = ledger.LedgerSnapshot.from_connection(conn)
        baseline_report = campaign.generate_campaign_report(
            conn=conn, strict_manifest=False
        )

        val_calls = 0
        orig_validate = ledger.validate_evidence_file

        def counted_validate(*args: Any, **kwargs: Any) -> Dict[str, Any]:
            nonlocal val_calls
            val_calls += 1
            return orig_validate(*args, **kwargs)

        monkeypatch.setattr(ledger, "validate_evidence_file", counted_validate)

        snap_report = campaign.generate_campaign_report(
            snapshot=snap, strict_manifest=False
        )
        assert val_calls == 0
        assert snap_report == baseline_report
    finally:
        conn.close()


def test_snapshot_reuse_zero_sql_queries(tmp_path: Path):
    """Passing a LedgerSnapshot to task_summary, cumulative_savings, and campaign report executes 0 SQL queries."""
    db_path = _seed_sample_db(tmp_path)
    conn = ledger.get_connection(db_path)
    try:
        snap = ledger.LedgerSnapshot.from_connection(conn)
        traced: List[str] = []
        conn.set_trace_callback(lambda stmt: traced.append(stmt))

        ts = ledger.task_summary("SNAP-001", snapshot=snap)
        cum = ledger.cumulative_savings(snapshot=snap)
        camp = campaign.generate_campaign_report(snapshot=snap, strict_manifest=False)

        assert traced == []
        assert ts["has_measured_data"] is True
        assert cum["has_measured_data"] is True
        assert camp["has_measured_data"] is True
    finally:
        conn.close()


def test_ledger_snapshot_parallel_validation_parity_and_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """Parallel LedgerSnapshot construction must match sequential evaluate_run_provenance and deduplicate by (path, hash)."""
    import threading

    runs: List[Dict[str, Any]] = []
    # Create 20 unique valid live evidence files to exercise the parallel ThreadPoolExecutor path
    for i in range(20):
        ev_path, ev_hash = _write_evidence(
            tmp_path, f"par_{i:02d}.ndjson", f'{{"event":"done","i":{i}}}\n'
        )
        runs.append(
            {
                "id": i + 1,
                "task_id": f"PAR-{i:03d}",
                "arm": "baseline" if i % 2 == 0 else "icm",
                "model": "gpt-6.2-sol",
                "run_index": 1,
                "source_kind": "live",
                "evidence_status": "verified",
                "evidence_ref": ev_path,
                "evidence_hash": ev_hash,
                "is_simulation": 0,
            }
        )

    # Add duplicate (same path, same hash) -> must NOT trigger an extra validate_evidence_file call
    runs.append({**runs[0], "id": 21, "task_id": "PAR-DUP-SAME-HASH"})

    # Add same path with DIFFERENT (tampered) hash -> must validate separately and flag mismatch
    runs.append(
        {
            **runs[0],
            "id": 22,
            "task_id": "PAR-SAME-PATH-BAD-HASH",
            "evidence_hash": "0" * 64,
        }
    )

    # Add missing file, missing hash, and fixture runs
    runs.append(
        {
            "id": 23,
            "task_id": "PAR-MISSING-FILE",
            "arm": "baseline",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "source_kind": "live",
            "evidence_status": "verified",
            "evidence_ref": str(tmp_path / "missing.ndjson"),
            "evidence_hash": "a" * 64,
            "is_simulation": 0,
        }
    )
    runs.append(
        {
            "id": 24,
            "task_id": "PAR-MISSING-HASH",
            "arm": "baseline",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "source_kind": "live",
            "evidence_status": "verified",
            "evidence_ref": runs[0]["evidence_ref"],
            "evidence_hash": None,
            "is_simulation": 0,
        }
    )
    runs.append(
        {
            "id": 25,
            "task_id": "PAR-FIXTURE",
            "arm": "baseline",
            "model": "gpt-6.2-sol",
            "run_index": 1,
            "source_kind": "fixture",
            "evidence_status": "unverified",
            "evidence_ref": None,
            "evidence_hash": None,
            "is_simulation": 0,
        }
    )

    # Compute sequential reference provenance before monkeypatching
    expected_approved = [
        ledger.evaluate_run_provenance(r, capture_policy="approved") for r in runs
    ]
    expected_permissive = [
        ledger.evaluate_run_provenance(r, capture_policy="permissive") for r in runs
    ]

    call_lock = threading.Lock()
    val_calls: List[tuple[str, Any]] = []
    orig_validate = ledger.validate_evidence_file

    def counted_validate(file_path: Any, expected_hash: Any = None) -> Dict[str, Any]:
        with call_lock:
            val_calls.append((str(Path(file_path).resolve()), expected_hash))
        return orig_validate(file_path, expected_hash)

    monkeypatch.setattr(ledger, "validate_evidence_file", counted_validate)

    snap = ledger.LedgerSnapshot(runs=runs, pricing_rows=(), capture_policy="approved")

    # 20 unique valid files + 1 tampered hash on runs[0]'s path = 21 unique (resolved_path, expected_hash) calls
    assert len(val_calls) == 21
    assert len(set(val_calls)) == 21

    # Exact provenance parity for every run
    for run_proxy, expected in zip(snap.runs, expected_approved):
        prov = snap.get_provenance(run_proxy)
        assert prov is not None
        assert dict(prov) == expected
        with pytest.raises(TypeError):
            prov["provenance_valid"] = False  # type: ignore[index]

    # Permissive capture_policy parity
    snap_perm = ledger.LedgerSnapshot(
        runs=runs, pricing_rows=(), capture_policy="permissive"
    )
    for run_proxy, expected in zip(snap_perm.runs, expected_permissive):
        prov = snap_perm.get_provenance(run_proxy)
        assert prov is not None
        assert dict(prov) == expected


def test_validate_evidence_reads_only_bounded_chunks(tmp_path, monkeypatch):
    payload = b"evidence" * 20_000
    path = tmp_path / "trace.ndjson"
    path.write_bytes(payload)
    expected_hash = ledger.hashlib.sha256(payload).hexdigest()
    original_open = Path.open
    read_sizes = []

    class CheckedStream:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            self.stream.__enter__()
            return self

        def __exit__(self, *args):
            return self.stream.__exit__(*args)

        def read(self, size=-1):
            assert 0 < size <= 64 * 1024
            read_sizes.append(size)
            return self.stream.read(size)

    def checked_open(self, mode="r", *args, **kwargs):
        stream = original_open(self, mode, *args, **kwargs)
        return CheckedStream(stream) if self == path and mode == "rb" else stream

    monkeypatch.setattr(Path, "open", checked_open)
    result = ledger.validate_evidence_file(path, expected_hash)
    assert result["status"] == "verified"
    assert result["actual_hash"] == expected_hash
    assert len(read_sizes) >= 4
