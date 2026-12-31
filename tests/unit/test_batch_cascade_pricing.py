"""Unit tests for batch cascade pricing over pre-aggregated token profiles."""

import hashlib
import sys
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = ROOT / "scripts"
DASHBOARD_DIR = ROOT / "dashboard"
for p in (str(SCRIPTS_DIR), str(DASHBOARD_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import build_data  # noqa: E402
import ledger  # noqa: E402


EXACT_CASCADE_KEYS = (
    "has_measured_data",
    "is_simulation",
    "counter_semantics_qualification",
    "total_runs",
    "total_baseline_tokens",
    "total_icm_tokens",
    "baseline_cache_hit_pct",
    "icm_cache_hit_pct",
)

COST_CASCADE_KEYS = (
    "total_baseline_cost_usd",
    "total_icm_cost_usd",
    "cumulative_savings_usd",
)


def _write_evidence(tmp_path: Path, name: str, content: str) -> tuple[str, str]:
    ev_file = tmp_path / name
    ev_file.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(ev_file.read_bytes()).hexdigest()
    return str(ev_file), digest


def _insert_runs(conn: Any, rows: List[Dict[str, Any]]) -> None:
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
        rec = dict(r)
        rec.setdefault("timestamp", f"2026-12-01T00:{idx:02d}:00+00:00")
        rec.setdefault("num_turns", 2)
        rec.setdefault("duration_seconds", 5.0)
        rec.setdefault("source_kind", "live")
        rec.setdefault("evidence_status", "verified")
        rec.setdefault("execution_status", "completed")
        rec.setdefault("verification_status", "passed")
        rec.setdefault("cost_status", "usage_estimate")
        rec.setdefault("cost_usd", None)
        rec.setdefault("is_simulation", 0)
        rec.setdefault("exclusion_reasons", None)
        conn.execute(
            f"INSERT INTO runs ({','.join(cols)}) VALUES ({placeholders})",
            [rec[c] for c in cols],
        )
    conn.commit()


def _seed_multi_mode_db(tmp_path: Path, *, include_thinking: bool = True) -> Path:
    db_path = tmp_path / "batch_cascade.db"
    conn = ledger.get_connection(db_path)
    try:
        ledger.seed_pricing(conn=conn)
        ev_path, ev_hash = _write_evidence(tmp_path, "ev.ndjson", '{"event":"done"}\n')

        t1_think_b = 750 if include_thinking else 0
        t1_think_g = 250 if include_thinking else 0

        rows = [
            # Pair 1: standard pair with optional thinking tokens
            dict(
                task_id="BC-001",
                arm="baseline",
                model="claude-sonnet-5-5",
                run_index=1,
                input_tokens=12345,
                cache_read_tokens=2345,
                output_tokens=1777,
                thinking_tokens=t1_think_b,
                total_tokens=14122 + t1_think_b,
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
            dict(
                task_id="BC-001",
                arm="icm",
                model="claude-sonnet-5-5",
                run_index=1,
                input_tokens=5432,
                cache_read_tokens=4321,
                output_tokens=999,
                thinking_tokens=t1_think_g,
                total_tokens=6431 + t1_think_g,
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
            # Pair 2: cache_read_tokens > input_tokens on governed arm to test per-run subset clamping
            dict(
                task_id="BC-002",
                arm="baseline",
                model="gemini-4-argon",
                run_index=1,
                input_tokens=9001,
                cache_read_tokens=1000,
                output_tokens=1333,
                thinking_tokens=0,
                total_tokens=11334,
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
            dict(
                task_id="BC-002",
                arm="icm-subagents",
                model="gemini-4-argon",
                run_index=1,
                input_tokens=1500,
                cache_read_tokens=4500,
                output_tokens=777,
                thinking_tokens=0,
                total_tokens=6777,
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
            # Pair 3: unpriced source model (cost_status="unavailable") that becomes valid under simulation
            dict(
                task_id="BC-003",
                arm="baseline",
                model="unpriced-source-model",
                run_index=1,
                input_tokens=7777,
                cache_read_tokens=1111,
                output_tokens=888,
                thinking_tokens=0,
                total_tokens=8665,
                cost_status="unavailable",
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
            dict(
                task_id="BC-003",
                arm="icm",
                model="unpriced-source-model",
                run_index=1,
                input_tokens=3333,
                cache_read_tokens=2222,
                output_tokens=444,
                thinking_tokens=0,
                total_tokens=3777,
                cost_status="unavailable",
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
            # Excluded fixture + failed verification runs (must be ignored)
            dict(
                task_id="BC-004",
                arm="baseline",
                model="claude-sonnet-5-5",
                run_index=1,
                input_tokens=5000,
                cache_read_tokens=0,
                output_tokens=500,
                thinking_tokens=0,
                total_tokens=5500,
                source_kind="fixture",
                evidence_status="unverified",
                evidence_ref=None,
                evidence_hash=None,
            ),
            dict(
                task_id="BC-001",
                arm="icm",
                model="claude-sonnet-5-5",
                run_index=2,
                input_tokens=4000,
                cache_read_tokens=0,
                output_tokens=400,
                thinking_tokens=0,
                total_tokens=4400,
                verification_status="failed",
                evidence_ref=ev_path,
                evidence_hash=ev_hash,
            ),
        ]
        _insert_runs(conn, rows)
    finally:
        conn.close()
    return db_path


def test_batch_cascade_parity_all_pricing_models_and_rounding_bound(tmp_path: Path):
    """batch_cascade_savings must match standalone cumulative_savings across all PRICING.json models."""
    db_path = _seed_multi_mode_db(tmp_path, include_thinking=True)
    conn = ledger.get_connection(db_path)
    try:
        snap = ledger.LedgerSnapshot.from_connection(conn)
        all_models = [p["model"] for p in snap.pricing_rows]
        assert len(all_models) >= 17

        batch = ledger.batch_cascade_savings(snapshot=snap, model_ids=all_models)
        assert list(batch.keys()) == all_models

        profile = ledger._aggregate_cascade_token_profile(snap)
        assert profile.pair_count == 3
        rounding_bound = 0.5e-6 * profile.pair_count

        for model_id in all_models:
            ref = ledger.cumulative_savings(
                snapshot=snap,
                model_override=model_id,
                include_task_details=False,
            )
            got = batch[model_id]
            for key in EXACT_CASCADE_KEYS:
                assert got[key] == ref[key], f"Exact mismatch on {model_id}.{key}"

            for cost_key in ("total_baseline_cost_usd", "total_icm_cost_usd"):
                assert abs(got[cost_key] - ref[cost_key]) <= rounding_bound + 1e-12, (
                    f"{model_id}.{cost_key} diff exceeded rounding bound {rounding_bound}"
                )
            assert (
                abs(got["cumulative_savings_usd"] - ref["cumulative_savings_usd"])
                <= 2 * rounding_bound + 1e-12
            )
            assert got["projected_savings_10m"] == pytest.approx(
                ref["projected_savings_10m"], abs=1e-2
            )
            assert got["projected_savings_100m"] == pytest.approx(
                ref["projected_savings_100m"], abs=1e-1
            )
    finally:
        conn.close()


def test_batch_cascade_thinking_modes_and_fallbacks(tmp_path: Path):
    """Verify explicit thinking rate, unspecified thinking fallback, missing rate card, and unknown cache mode."""
    db_path = _seed_multi_mode_db(tmp_path, include_thinking=True)
    conn = ledger.get_connection(db_path)
    try:
        base_snap = ledger.LedgerSnapshot.from_connection(conn)
    finally:
        conn.close()

    custom_pricing = list(base_snap.pricing_rows) + [
        {
            "model": "explicit-thinking-separate",
            "input_usd_per_mtok": 2.0,
            "cache_read_usd_per_mtok": 0.2,
            "output_usd_per_mtok": 8.0,
            "thinking_usd_per_mtok": 12.0,
            "cache_accounting": "separate",
            "thinking_billed_as": "thinking",
        },
        {
            "model": "explicit-thinking-subset",
            "input_usd_per_mtok": 2.0,
            "cache_read_usd_per_mtok": 0.2,
            "output_usd_per_mtok": 8.0,
            "thinking_usd_per_mtok": 12.0,
            "cache_accounting": "subset",
            "thinking_billed_as": None,
        },
        {
            "model": "unspecified-thinking-model",
            "input_usd_per_mtok": 3.0,
            "cache_read_usd_per_mtok": 0.3,
            "output_usd_per_mtok": 10.0,
            "thinking_usd_per_mtok": None,
            "cache_accounting": "separate",
            "thinking_billed_as": None,
        },
        {
            "model": "unknown-cache-mode-model",
            "input_usd_per_mtok": 2.0,
            "cache_read_usd_per_mtok": 0.2,
            "output_usd_per_mtok": 8.0,
            "cache_accounting": "tiered_weird",
            "thinking_billed_as": "output",
        },
    ]
    snap = ledger.LedgerSnapshot(runs=base_snap.runs, pricing_rows=custom_pricing)
    target_models = [
        "explicit-thinking-separate",
        "explicit-thinking-subset",
        "unspecified-thinking-model",
        "unknown-cache-mode-model",
        "totally-missing-rate-card",
    ]
    batch = ledger.batch_cascade_savings(snapshot=snap, model_ids=target_models)

    for model_id in target_models:
        ref = ledger.cumulative_savings(
            snapshot=snap,
            model_override=model_id,
            include_task_details=False,
        )
        got = batch[model_id]
        for key in EXACT_CASCADE_KEYS:
            assert got[key] == ref[key], f"Mismatch on {model_id}.{key}"
        if ref["has_measured_data"]:
            assert got["total_baseline_cost_usd"] == pytest.approx(
                ref["total_baseline_cost_usd"], abs=2e-6
            )
            assert got["total_icm_cost_usd"] == pytest.approx(
                ref["total_icm_cost_usd"], abs=2e-6
            )
        else:
            for key in COST_CASCADE_KEYS:
                assert got[key] is None

    # Unspecified thinking model must exclude the BC-001 pair (which had thinking_tokens > 0), leaving 4 runs (2 pairs)
    assert batch["unspecified-thinking-model"]["has_measured_data"] is True
    assert batch["unspecified-thinking-model"]["total_runs"] == 4
    # Missing rate card and unknown cache mode must yield unavailable results
    assert batch["unknown-cache-mode-model"]["has_measured_data"] is False
    assert batch["unknown-cache-mode-model"]["total_runs"] == 0
    assert batch["totally-missing-rate-card"]["has_measured_data"] is False
    assert batch["totally-missing-rate-card"]["total_runs"] == 0


def test_unspecified_thinking_uses_fast_path_when_zero_thinking_runs(tmp_path: Path):
    """When no eligible run has thinking_tokens > 0, unspecified thinking pricing stays on the O(1) fast path."""
    db_path = _seed_multi_mode_db(tmp_path, include_thinking=False)
    conn = ledger.get_connection(db_path)
    try:
        base_snap = ledger.LedgerSnapshot.from_connection(conn)
    finally:
        conn.close()

    custom_pricing = list(base_snap.pricing_rows) + [
        {
            "model": "unspecified-thinking-zero",
            "input_usd_per_mtok": 2.5,
            "cache_read_usd_per_mtok": 0.25,
            "output_usd_per_mtok": 9.0,
            "thinking_usd_per_mtok": None,
            "cache_accounting": "separate",
            "thinking_billed_as": None,
        },
    ]
    snap = ledger.LedgerSnapshot(runs=base_snap.runs, pricing_rows=custom_pricing)

    with patch.object(
        ledger, "cumulative_savings", wraps=ledger.cumulative_savings
    ) as spy_cum:
        batch = ledger.batch_cascade_savings(
            snapshot=snap, model_ids=["unspecified-thinking-zero"]
        )
        assert spy_cum.call_count == 0

    ref = ledger.cumulative_savings(
        snapshot=snap,
        model_override="unspecified-thinking-zero",
        include_task_details=False,
    )
    assert batch["unspecified-thinking-zero"]["total_runs"] == ref["total_runs"]
    assert batch["unspecified-thinking-zero"][
        "total_baseline_cost_usd"
    ] == pytest.approx(ref["total_baseline_cost_usd"], abs=2e-6)


def test_eligibility_runs_at_most_once_per_run_regardless_of_model_count(
    tmp_path: Path,
):
    """evaluate_run_eligibility must run at most len(snapshot.runs) times across 17 or 68 models."""
    db_path = _seed_multi_mode_db(tmp_path, include_thinking=True)
    conn = ledger.get_connection(db_path)
    try:
        base_snap = ledger.LedgerSnapshot.from_connection(conn)
    finally:
        conn.close()

    base_models = [p["model"] for p in base_snap.pricing_rows]
    extra_pricing = list(base_snap.pricing_rows)
    models_68 = list(base_models)
    for i in range(68 - len(base_models)):
        row = dict(base_snap.pricing_rows[i % len(base_models)])
        row["model"] = f"synth-tier-{i:02d}"
        extra_pricing.append(row)
        models_68.append(row["model"])
    snap_68 = ledger.LedgerSnapshot(runs=base_snap.runs, pricing_rows=extra_pricing)

    with patch.object(
        ledger, "evaluate_run_eligibility", wraps=ledger.evaluate_run_eligibility
    ) as spy_elig:
        res_empty = ledger.batch_cascade_savings(snapshot=snap_68, model_ids=[])
        assert res_empty == {}
        assert spy_elig.call_count == 0

        res_17 = ledger.batch_cascade_savings(snapshot=snap_68, model_ids=base_models)
        calls_17 = spy_elig.call_count
        assert calls_17 <= len(snap_68.runs)
        assert len(res_17) == len(base_models)

        spy_elig.reset_mock()
        res_68 = ledger.batch_cascade_savings(snapshot=snap_68, model_ids=models_68)
        calls_68 = spy_elig.call_count
        assert calls_68 == calls_17
        assert calls_68 <= len(snap_68.runs)
        assert len(res_68) == 68


def test_batch_cascade_immutability_and_build_data_single_batch_call(tmp_path: Path):
    """build_data_payload must call batch_cascade_savings once and keep snapshot immutable."""
    db_path = _seed_multi_mode_db(tmp_path, include_thinking=True)
    conn = ledger.get_connection(db_path)
    try:
        snap = ledger.LedgerSnapshot.from_connection(conn)
        before_costs = [r.get("cost_usd") for r in snap.runs]
        before_statuses = [r.get("cost_status") for r in snap.runs]

        traced: List[str] = []
        conn.set_trace_callback(traced.append)
        ledger.batch_cascade_savings(
            snapshot=snap, model_ids=[p["model"] for p in snap.pricing_rows]
        )
        assert traced == []
        assert [r.get("cost_usd") for r in snap.runs] == before_costs
        assert [r.get("cost_status") for r in snap.runs] == before_statuses
    finally:
        conn.close()

    with (
        patch.object(
            ledger, "batch_cascade_savings", wraps=ledger.batch_cascade_savings
        ) as spy_batch,
        patch.object(
            ledger, "cumulative_savings", wraps=ledger.cumulative_savings
        ) as spy_cum,
    ):
        payload = build_data.build_data_payload(db_path=db_path)

    assert spy_batch.call_count == 1
    # Only the single actuals call in build_data_payload should invoke cumulative_savings
    assert spy_cum.call_count == 1
    assert len(payload["cascade"]) >= 17


def test_print_cascade_uses_single_batch_call(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    """print_cascade must invoke batch_cascade_savings once and avoid per-model cumulative_savings loops."""
    db_path = _seed_multi_mode_db(tmp_path, include_thinking=True)
    conn = ledger.get_connection(db_path)
    try:
        with (
            patch.object(
                ledger, "batch_cascade_savings", wraps=ledger.batch_cascade_savings
            ) as spy_batch,
            patch.object(
                ledger, "cumulative_savings", wraps=ledger.cumulative_savings
            ) as spy_cum,
        ):
            ledger.print_cascade(conn=conn)
    finally:
        conn.close()

    out = capsys.readouterr().out
    assert "SPEND CASCADE ACROSS FOUNDATION MODELS" in out
    assert "[ENTERPRISE PROJECTIONS @ 1 BILLION TOKENS]" in out
    assert spy_batch.call_count == 1
    assert spy_cum.call_count == 0
