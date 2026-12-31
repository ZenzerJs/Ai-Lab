import hashlib
from pathlib import Path
import pytest

import ledger


def test_acc_01_hand_calculated_rate_fixture(tmp_path: Path):
    """
    ACC-01: Use a tiny hand-calculated rate-card fixture.
    Expected: Result agrees with documented decimal/rounding rules.
    """
    db_file = tmp_path / "acc01.db"
    conn = ledger.get_connection(db_file)

    # Insert deterministic test rates
    with conn:
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-calc-model",
                2.0,
                0.5,
                10.0,
                "https://example.com/rates",
                "2026-10-02T00:00:00Z",
                "separate",
            ),
        )

    # Calculation:
    # 500,000 input tokens * $2.00 / 1M = $1.000000
    # 200,000 cache read tokens * $0.50 / 1M = $0.100000
    # 50,000 output tokens * $10.00 / 1M = $0.500000
    # Expected total = $1.600000
    res = ledger.calculate_cost_detailed(
        input_tokens=500_000,
        cache_read_tokens=200_000,
        output_tokens=50_000,
        model="test-calc-model",
        conn=conn,
    )

    assert res["cost_status"] == "usage_estimate"
    assert res["cost_usd"] == 1.600000
    assert len(res["reasons"]) == 0

    conn.close()


def test_acc_02_subset_cache_accounting(tmp_path: Path):
    """
    ACC-02: Cache counters are a subset of provider input tokens.
    Expected: Cached and uncached input charged once under that adapter's rules.
    """
    db_file = tmp_path / "acc02.db"
    conn = ledger.get_connection(db_file)

    with conn:
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-subset-model",
                3.0,
                0.75,
                12.0,
                "https://example.com/rates",
                "2026-10-02T00:00:00Z",
                "subset",
            ),
        )

    # In subset accounting:
    # Total input reported by provider = 1,000,000 (which contains 400,000 cache reads)
    # Uncached input = 1,000,000 - 400,000 = 600,000
    # Uncached input cost: 600,000 * $3.00 / 1M = $1.800000
    # Cache read cost:     400,000 * $0.75 / 1M = $0.300000
    # Output cost:         100,000 * $12.00 / 1M = $1.200000
    # Expected total = 1.80 + 0.30 + 1.20 = $3.300000
    res = ledger.calculate_cost_detailed(
        input_tokens=1_000_000,
        cache_read_tokens=400_000,
        output_tokens=100_000,
        model="test-subset-model",
        conn=conn,
    )

    assert res["cost_status"] == "usage_estimate"
    assert res["cost_usd"] == 3.300000

    conn.close()


def test_acc_03_separate_cache_accounting(tmp_path: Path):
    """
    ACC-03: Cache counters are separate under another adapter.
    Expected: Correct total without imposing the previous provider's semantics.
    """
    db_file = tmp_path / "acc03.db"
    conn = ledger.get_connection(db_file)

    with conn:
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-separate-model",
                3.0,
                0.75,
                12.0,
                "https://example.com/rates",
                "2026-10-02T00:00:00Z",
                "separate",
            ),
        )

    # In separate accounting:
    # input_tokens = 600,000 (uncached only)
    # cache_read_tokens = 400,000
    # output_tokens = 100,000
    # Expected total = 600,000 * 3.0/1M + 400,000 * 0.75/1M + 100,000 * 12.0/1M = 1.80 + 0.30 + 1.20 = $3.300000
    res = ledger.calculate_cost_detailed(
        input_tokens=600_000,
        cache_read_tokens=400_000,
        output_tokens=100_000,
        model="test-separate-model",
        conn=conn,
    )

    assert res["cost_status"] == "usage_estimate"
    assert res["cost_usd"] == 3.300000

    conn.close()


def test_acc_04_thinking_tokens_undocumented_billing_unavailable(tmp_path: Path):
    """
    ACC-04: Thinking tokens lack documented billing semantics.
    Expected: No guessed bill; unavailable or qualified cost status.
    """
    db_file = tmp_path / "acc04.db"
    conn = ledger.get_connection(db_file)

    with conn:
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting, thinking_billed_as, thinking_usd_per_mtok
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-thinking-undoc",
                1.0,
                0.25,
                4.0,
                "https://example.com/rates",
                "2026-10-02T00:00:00Z",
                "separate",
                None,
                None,
            ),
        )
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting, thinking_billed_as, thinking_usd_per_mtok
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-thinking-doc",
                1.0,
                0.25,
                4.0,
                "https://example.com/rates",
                "2026-10-02T00:00:00Z",
                "separate",
                "output",
                None,
            ),
        )

    # 1. Undocumented thinking token semantics: must NOT guess or silently omit!
    res_undoc = ledger.calculate_cost_detailed(
        input_tokens=100_000,
        cache_read_tokens=0,
        output_tokens=20_000,
        thinking_tokens=50_000,  # Has thinking tokens, but billing semantics unknown
        model="test-thinking-undoc",
        conn=conn,
    )
    assert res_undoc["cost_usd"] is None
    assert res_undoc["cost_status"] == "unavailable"
    assert "thinking_token_pricing_unspecified" in res_undoc["reasons"]

    # 2. Documented thinking tokens billed as output:
    # 100k input * 1.0/1M = 0.10
    # 20k output * 4.0/1M = 0.08
    # 50k thinking * 4.0/1M = 0.20
    # Total = 0.10 + 0.08 + 0.20 = $0.380000
    res_doc = ledger.calculate_cost_detailed(
        input_tokens=100_000,
        cache_read_tokens=0,
        output_tokens=20_000,
        thinking_tokens=50_000,
        model="test-thinking-doc",
        conn=conn,
    )
    assert res_doc["cost_status"] == "usage_estimate"
    assert res_doc["cost_usd"] == 0.380000

    conn.close()


@pytest.mark.parametrize(
    ("model", "expected_cost"),
    [
        ("gpt-6.2-sol", 0.702),
        ("gpt-6-luna", 0.0352),
    ],
)
def test_codex_reasoning_is_included_in_output_cost(
    tmp_path: Path, model, expected_cost
):
    with ledger.get_connection(tmp_path / "codex_pricing.db") as conn:
        ledger.seed_pricing(conn=conn)
        result = ledger.calculate_cost_detailed(
            input_tokens=120_000,
            cache_read_tokens=20_000,
            output_tokens=50_000,
            thinking_tokens=10_000,
            model=model,
            conn=conn,
        )
    assert result["cost_status"] == "usage_estimate"
    assert result["cost_usd"] == pytest.approx(expected_cost)


def test_acc_05_missing_model_rate_unavailable(tmp_path: Path):
    """
    ACC-05: Model rate is absent.
    Expected: Cost unavailable rather than zero or borrowed from another model.
    """
    db_file = tmp_path / "acc05.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    res = ledger.calculate_cost_detailed(
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        model="completely-unregistered-model-2029",
        conn=conn,
    )

    assert res["cost_usd"] is None
    assert res["cost_status"] == "unavailable"
    assert "model_rate_absent" in res["reasons"]

    conn.close()


def test_acc_06_simulation_tagged_separately_empirical_unchanged(tmp_path: Path):
    """
    ACC-06: Apply a different model rate to a recorded run.
    Expected: Simulation labelled separately; empirical totals unchanged.
    """
    db_file = tmp_path / "acc06.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    # Record an empirical run with gemini-2.5-pro for baseline and icm
    evidence_file = tmp_path / "sim_ev.ndjson"
    evidence_file.write_text(
        '{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8"
    )
    ev_hash = hashlib.sha256(evidence_file.read_bytes()).hexdigest()

    run_id = ledger.record_run(
        task_id="EXP-SIM",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=200_000,
        num_turns=3,
        duration_seconds=15.0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(evidence_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="EXP-SIM",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:01:00Z",
        input_tokens=500_000,
        output_tokens=80_000,
        cache_read_tokens=400_000,
        num_turns=2,
        duration_seconds=10.0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(evidence_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )

    # 1. Standard empirical summary
    s_empirical = ledger.task_summary("EXP-SIM", conn=conn)
    assert s_empirical["has_measured_data"] is True
    assert s_empirical["is_simulation"] is False
    assert s_empirical["measured_runs_count"] == 2
    assert s_empirical["arms"]["baseline"]["model"] == "gemini-2.5-pro"
    pro_cost = s_empirical["arms"]["baseline"]["mean_cost_usd"]
    assert pro_cost is not None and pro_cost > 0

    # 2. Simulated summary under gemini-3.8-flash
    s_sim = ledger.task_summary("EXP-SIM", model_override="gemini-3.8-flash", conn=conn)
    assert s_sim["is_simulation"] is True
    assert s_sim["arms"]["baseline"]["model"] == "gemini-3.8-flash"
    flash_cost = s_sim["arms"]["baseline"]["mean_cost_usd"]
    assert flash_cost is not None and flash_cost > 0
    # Flash rate is significantly cheaper than Pro
    assert flash_cost < pro_cost

    # 3. Assert database row and cumulative empirical totals remain uncorrupted
    cursor = conn.cursor()
    cursor.execute(
        "SELECT model, is_simulation, cost_usd FROM runs WHERE id = ?", (run_id,)
    )
    row = dict(cursor.fetchone())
    assert row["model"] == "gemini-2.5-pro"
    assert row["is_simulation"] == 0
    assert row["cost_usd"] == pro_cost

    cum = ledger.cumulative_savings(conn=conn)
    assert cum["has_measured_data"] is True
    assert cum["total_runs"] == 2
    assert cum["total_baseline_cost_usd"] == pro_cost

    conn.close()


def test_acc_07_incomplete_telemetry_partial_cost_marked_incomplete(tmp_path: Path):
    """
    ACC-07: Incomplete telemetry has partial usage.
    Expected: Partial cost labelled incomplete; not a complete-run bill; excluded from measured totals.
    """
    db_file = tmp_path / "acc07.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    # Detailed cost calculation directly
    cost_info = ledger.calculate_cost_detailed(
        input_tokens=20_000,
        cache_read_tokens=5_000,
        output_tokens=1_000,
        model="gemini-2.5-pro",
        conn=conn,
        is_partial=True,
    )
    assert cost_info["cost_status"] == "incomplete"
    assert "partial_telemetry" in cost_info["reasons"]
    assert cost_info["cost_usd"] is not None

    # Record incomplete run in DB (with live provenance, but cost_status incomplete)
    ledger.record_run(
        task_id="EXP-PARTIAL",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=20_000,
        output_tokens=1_000,
        cache_read_tokens=5_000,
        cost_status="incomplete",
        source_kind="live",
        evidence_status="verified",
        exclusion_reasons=["partial_telemetry"],
        conn=conn,
    )

    summary = ledger.task_summary("EXP-PARTIAL", conn=conn)
    # Must be excluded from measured totals because cost is incomplete
    assert summary["measured_runs_count"] == 0
    assert summary["has_measured_data"] is False
    assert len(summary["excluded_runs"]) == 1
    assert "cost_incomplete" in summary["excluded_runs"][0]["exclusion_reasons"]

    conn.close()


def test_acc_unknown_cache_accounting_mode(tmp_path: Path):
    """
    ACC-02/03: Pricing table specifies an unsupported or unknown cache_accounting mode.
    Expected: Cost calculation returns unavailable rather than guessing or defaulting to separate.
    """
    db_file = tmp_path / "acc_unknown_cache.db"
    conn = ledger.get_connection(db_file)
    with conn:
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "test-unknown-cache",
                3.0,
                0.75,
                12.0,
                "https://example.com/rates",
                "2026-10-02T00:00:00Z",
                "unsupported_future_mode",
            ),
        )
    res = ledger.calculate_cost_detailed(
        input_tokens=1000,
        cache_read_tokens=200,
        output_tokens=100,
        model="test-unknown-cache",
        conn=conn,
    )
    assert res["cost_status"] == "unavailable"
    assert res["cost_usd"] is None
    assert any("unknown_cache_accounting" in r for r in res["reasons"])
    conn.close()


def test_acc_06_simulation_on_pure_fixture_task_not_measured(tmp_path: Path):
    """
    ACC-06 Edge Case: Running a pricing simulation on a task with only fixture runs.
    Expected: has_measured_data remains False; fixtures cannot be promoted to measured empirical claims.
    """
    db_file = tmp_path / "acc06_fix.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)
    ledger.record_run(
        task_id="EXP-FIX-TASK",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=10000,
        output_tokens=500,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )
    ledger.record_run(
        task_id="EXP-FIX-TASK",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:01:00Z",
        input_tokens=5000,
        output_tokens=300,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )
    sim_summary = ledger.task_summary(
        "EXP-FIX-TASK", model_override="gemini-3.8-flash", conn=conn
    )
    assert sim_summary["has_measured_data"] is False
    assert sim_summary["measured_runs_count"] == 0
    assert sim_summary["is_simulation"] is True
    conn.close()


def test_pricing_exact_match_precedes_effort_fallback(tmp_path: Path):
    """
    Exact-match precedence: 'gemini-3.8-flash-low' has an explicit PRICING.json
    entry, so it must resolve to that row rather than the 'gemini-3.8-flash' base.
    """
    db_file = tmp_path / "exact_precedence.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    rates = ledger.get_pricing("gemini-3.8-flash-low", conn=conn)
    assert rates["model"] == "gemini-3.8-flash-low"

    conn.close()


@pytest.mark.parametrize("suffix", ["low", "medium", "high", "xhigh"])
def test_pricing_effort_suffix_fallback(tmp_path: Path, suffix: str):
    """
    Effort-suffixed ids resolve to the base model's rate card when no exact key
    exists, e.g. gemini-4-argon-low -> gemini-4-argon, computing usage_estimate.
    """
    db_file = tmp_path / f"suffix_{suffix}.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)
    base = "gemini-4-argon"

    rates = ledger.get_pricing(f"{base}-{suffix}", conn=conn)
    assert rates["model"] == base

    # argon (Dec 1, 2026 standard rate): 500k in * 4.00 + 100k cache * 0.20 + 10k out * 20.00 = $2.220000
    res = ledger.calculate_cost_detailed(
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        model=f"{base}-{suffix}",
        conn=conn,
    )
    assert res["cost_status"] == "usage_estimate"
    assert res["cost_usd"] == 2.220000

    conn.close()


@pytest.mark.parametrize(
    "model,expected_base",
    [
        ("gemini-4-hydrogen-low", "gemini-4-hydrogen"),
        ("claude-sonnet-5-5-low", "claude-sonnet-5-5"),
    ],
)
def test_pricing_real_telemetry_suffix_models(
    tmp_path: Path, model: str, expected_base: str
):
    """
    Real-telemetry model ids recorded with effort suffixes resolve to their
    base rate cards.
    """
    db_file = tmp_path / f"telemetry_{expected_base}.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    rates = ledger.get_pricing(model, conn=conn)
    assert rates["model"] == expected_base

    conn.close()


def test_pricing_unknown_model_never_invents_rates(tmp_path: Path):
    """
    Unknown-model fallback: no base entry means unavailable, never borrowed rates.
    Covers a non-suffixed unknown id and an effort-suffixed id with unknown base.
    """
    db_file = tmp_path / "unknown_model.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    for model in ("swe-2-max-lightning", "nonexistent-model-low"):
        res = ledger.calculate_cost_detailed(
            input_tokens=500_000,
            cache_read_tokens=100_000,
            output_tokens=10_000,
            model=model,
            conn=conn,
        )
        assert res["cost_usd"] is None
        assert res["cost_status"] == "unavailable"
        assert "model_rate_absent" in res["reasons"]

    conn.close()


def test_pricing_suffix_hit_does_not_reseed(tmp_path: Path, monkeypatch):
    """
    Suffixed lookup resolves against the already-seeded table without running
    seed_pricing again — no 19-row write transaction per read.
    """
    db_file = tmp_path / "no_reseed.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    calls = []
    monkeypatch.setattr(ledger, "seed_pricing", lambda *a, **kw: calls.append(1))

    rates = ledger.get_pricing("gemini-4-argon-low", conn=conn)
    assert rates["model"] == "gemini-4-argon"
    assert calls == []

    conn.close()


def test_pricing_exact_match_on_stale_db(tmp_path: Path):
    """
    Stale table: 'gemini-3.8-flash-low' declared in config but its row was
    deleted. Exact-match precedence must trigger a re-seed so the suffixed
    id resolves to its own entry, not the base model's.
    """
    db_file = tmp_path / "stale.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)
    with conn:
        conn.execute("DELETE FROM pricing WHERE model = ?", ("gemini-3.8-flash-low",))

    rates = ledger.get_pricing("gemini-3.8-flash-low", conn=conn)
    assert rates["model"] == "gemini-3.8-flash-low"

    conn.close()


def test_pricing_suffix_fallback_preserves_custom_rates(tmp_path: Path, monkeypatch):
    """
    Custom rate card: table holds 'custom-model' with custom rates and lacks
    the bundled models. A suffixed lookup must resolve to the custom base row
    without re-seeding from the bundled card or overwriting custom rates.
    """
    db_file = tmp_path / "custom_rates.db"
    conn = ledger.get_connection(db_file)
    with conn:
        conn.execute(
            """
            INSERT INTO pricing (
                model, input_usd_per_mtok, cache_read_usd_per_mtok, output_usd_per_mtok,
                source_url, fetched_at, cache_accounting
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "custom-model",
                9.0,
                9.0,
                9.0,
                "https://example.com/custom",
                "2026-01-01T00:00:00Z",
                "separate",
            ),
        )

    calls = []
    monkeypatch.setattr(ledger, "seed_pricing", lambda *a, **kw: calls.append(1))

    rates = ledger.get_pricing("custom-model-low", conn=conn)
    assert rates["model"] == "custom-model"
    assert rates["input_usd_per_mtok"] == 9.0
    assert calls == []

    conn.close()


@pytest.mark.parametrize("bad_model", [None, 123])
def test_pricing_invalid_model_raises_value_error(tmp_path: Path, bad_model):
    """get_pricing(None)/non-string raises ValueError cleanly, not AttributeError."""
    db_file = tmp_path / "bad_model.db"
    conn = ledger.get_connection(db_file)

    with pytest.raises(ValueError):
        ledger.get_pricing(bad_model, conn=conn)

    conn.close()


@pytest.mark.parametrize(
    "model,expected",
    [
        (None, None),
        (123, 123),
        ("-low", "-low"),
        ("gemini-4-argon-low", "gemini-4-argon"),
        ("claude-sonnet-5-5", "claude-sonnet-5-5"),
    ],
)
def test_base_model_id_edge_cases(model, expected):
    assert ledger.base_model_id(model) == expected


def test_cli_diagnose_per_arm_metrics_and_zero_pass_rep06(tmp_path: Path):
    """
    Verify `ledger.py diagnose` CLI reports per-arm mean LLM calls, mean tools_per_llm_call,
    cache hit ratio, total cache_bust_count, mean avg_fresh_input_per_call, peak context,
    pass rate, and prints N/A (never $0.00) when verified passes == 0 (REP-06).
    """
    import subprocess
    import sys

    db_file = tmp_path / "diagnose.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    # Baseline: 1 run, passed, 4 LLM calls, 1 cache bust, 2.0 tools/call
    ledger.record_run(
        task_id="DIAG-01",
        arm="baseline",
        model="gemini-4-argon-low",
        run_index=1,
        timestamp="2026-11-22T00:00:00Z",
        input_tokens=200_000,
        cache_read_tokens=800_000,
        output_tokens=10_000,
        source_kind="live",
        evidence_status="verified",
        verification_status="passed",
        llm_calls_count=4,
        peak_context_tokens=50_000,
        avg_fresh_input_per_call=3000.0,
        cache_bust_count=1,
        tools_per_llm_call=2.0,
        conn=conn,
    )
    # ICM on DIAG-01: 1 run, failed (0 passes -> REP-06 N/A for cost/verified pass)
    ledger.record_run(
        task_id="DIAG-01",
        arm="icm",
        model="gemini-4-argon-low",
        run_index=1,
        timestamp="2026-11-22T00:01:00Z",
        input_tokens=100_000,
        cache_read_tokens=400_000,
        output_tokens=5_000,
        source_kind="live",
        evidence_status="verified",
        verification_status="failed",
        llm_calls_count=2,
        peak_context_tokens=30_000,
        avg_fresh_input_per_call=1000.0,
        cache_bust_count=0,
        tools_per_llm_call=1.5,
        conn=conn,
    )
    # Fixture run on another task must be ignored by --task DIAG-01 (and overall)
    ledger.record_run(
        task_id="DIAG-01",
        arm="baseline",
        model="gemini-4-argon-low",
        run_index=2,
        timestamp="2026-11-22T00:02:00Z",
        input_tokens=999_999,
        cache_read_tokens=0,
        output_tokens=99_999,
        source_kind="fixture",
        evidence_status="unverified",
        verification_status="passed",
        llm_calls_count=99,
        cache_bust_count=99,
        conn=conn,
    )
    conn.close()

    ledger_script = Path(__file__).resolve().parents[2] / "scripts" / "ledger.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(ledger_script),
            "diagnose",
            "--db",
            str(db_file),
            "--task",
            "DIAG-01",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    out = proc.stdout
    assert "[BASELINE ARM] (n=1)" in out
    assert "Mean LLM Calls:          4.00" in out
    assert "Mean Tools / LLM Call:   2.00" in out
    assert "Cache Hit Ratio:         80.00%" in out
    assert "Total Cache Busts:       1" in out
    assert "Mean Fresh Input / Call: 3,000" in out
    assert "Peak Context Tokens:     50,000" in out
    assert "Pass Rate:               100.0% (1/1)" in out
    assert "Cost / Verified Pass:    $1.16000" in out

    assert "[ICM ARM] (n=1)" in out
    assert "Pass Rate:               0.0% (0/1)" in out
    assert "Cost / Verified Pass:    N/A" in out
    assert "$0.00" not in out


def test_cli_reprice_dry_run_vs_apply_and_skip_guards(tmp_path: Path):
    """
    Verify `ledger.py reprice` defaults to --dry-run (no DB mutation), resolves
    effort-suffixed models via base_model_id() on --apply, and NEVER mutates
    fixture, simulated, incomplete, or unpriced rows.
    """
    import subprocess
    import sys

    db_file = tmp_path / "reprice.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    # 1. Live complete run with effort-suffixed model missing cost (simulated legacy unpriced state)
    rid_eligible = ledger.record_run(
        task_id="REP-TASK",
        arm="baseline",
        model="gemini-4-argon-low",
        run_index=1,
        timestamp="2026-11-22T00:00:00Z",
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        source_kind="live",
        evidence_status="verified",
        cost_status="unavailable",
        cost_usd=None,
        exclusion_reasons=["model_rate_absent"],
        conn=conn,
    )
    with conn:
        conn.execute(
            "UPDATE runs SET cost_usd = NULL, cost_status = 'unavailable' WHERE id = ?",
            (rid_eligible,),
        )

    # 2. Live complete run with genuinely unknown model (must remain unavailable)
    rid_unknown = ledger.record_run(
        task_id="REP-TASK",
        arm="icm",
        model="totally-unknown-model-low",
        run_index=1,
        timestamp="2026-11-22T00:01:00Z",
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        source_kind="live",
        evidence_status="verified",
        conn=conn,
    )

    # 3. Fixture run missing cost (must NEVER be mutated)
    rid_fixture = ledger.record_run(
        task_id="REP-TASK",
        arm="baseline",
        model="gemini-4-argon-low",
        run_index=2,
        timestamp="2026-11-22T00:02:00Z",
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        source_kind="fixture",
        evidence_status="unverified",
        conn=conn,
    )
    with conn:
        conn.execute(
            "UPDATE runs SET cost_usd = NULL, cost_status = 'unavailable' WHERE id = ?",
            (rid_fixture,),
        )

    # 4. Simulated run missing cost (must NEVER be mutated)
    rid_sim = ledger.record_run(
        task_id="REP-TASK",
        arm="baseline",
        model="gemini-4-argon-low",
        run_index=3,
        timestamp="2026-11-22T00:03:00Z",
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        source_kind="live",
        evidence_status="verified",
        is_simulation=True,
        conn=conn,
    )
    with conn:
        conn.execute(
            "UPDATE runs SET cost_usd = NULL, cost_status = 'simulation' WHERE id = ?",
            (rid_sim,),
        )

    # 5. Incomplete live run (cost_status='incomplete' and partial_telemetry) (must NEVER be mutated)
    rid_incomplete = ledger.record_run(
        task_id="REP-TASK",
        arm="icm",
        model="gemini-4-argon-low",
        run_index=2,
        timestamp="2026-11-22T00:04:00Z",
        input_tokens=500_000,
        cache_read_tokens=100_000,
        output_tokens=10_000,
        source_kind="live",
        evidence_status="verified",
        cost_status="incomplete",
        exclusion_reasons=["partial_telemetry"],
        conn=conn,
    )
    with conn:
        conn.execute(
            "UPDATE runs SET cost_usd = NULL, cost_status = 'incomplete' WHERE id = ?",
            (rid_incomplete,),
        )

    conn.close()

    ledger_script = Path(__file__).resolve().parents[2] / "scripts" / "ledger.py"

    # Default is --dry-run
    dry_proc = subprocess.run(
        [sys.executable, str(ledger_script), "reprice", "--db", str(db_file)],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[DRY-RUN]" in dry_proc.stdout
    assert "Eligible live complete runs to reprice: 1" in dry_proc.stdout

    conn = ledger.get_connection(db_file)
    r1_before = dict(
        conn.execute(
            "SELECT cost_status, cost_usd FROM runs WHERE id = ?", (rid_eligible,)
        ).fetchone()
    )
    assert r1_before["cost_status"] == "unavailable"
    assert r1_before["cost_usd"] is None
    conn.close()

    # Now --apply
    apply_proc = subprocess.run(
        [
            sys.executable,
            str(ledger_script),
            "reprice",
            "--db",
            str(db_file),
            "--apply",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "[APPLY]" in apply_proc.stdout
    assert "Updated 1 run(s)." in apply_proc.stdout

    conn = ledger.get_connection(db_file)
    r1_after = dict(
        conn.execute(
            "SELECT cost_status, cost_usd, exclusion_reasons FROM runs WHERE id = ?",
            (rid_eligible,),
        ).fetchone()
    )
    assert r1_after["cost_status"] == "usage_estimate"
    assert r1_after["cost_usd"] == pytest.approx(2.220000)
    assert r1_after["exclusion_reasons"] is None

    # All non-eligible rows remain untouched
    for rid, expected_status in (
        (rid_unknown, "unavailable"),
        (rid_fixture, "unavailable"),
        (rid_sim, "simulation"),
        (rid_incomplete, "incomplete"),
    ):
        r_other = dict(
            conn.execute(
                "SELECT cost_status, cost_usd FROM runs WHERE id = ?", (rid,)
            ).fetchone()
        )
        assert r_other["cost_status"] == expected_status
        assert r_other["cost_usd"] is None
    conn.close()

    # Idempotent re-run
    reapply_proc = subprocess.run(
        [
            sys.executable,
            str(ledger_script),
            "reprice",
            "--db",
            str(db_file),
            "--apply",
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Eligible live complete runs to reprice: 0" in reapply_proc.stdout
