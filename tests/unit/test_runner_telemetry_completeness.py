"""Provider-free raw transcript, pricing, and staged completeness regressions."""

import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import ledger, runner

MODEL = "offline-requested"
FALLBACK = "offline-fallback"
BASE_STATS = {
    "input": 100,
    "input_tokens": 100,
    "cached": 0,
    "output_tokens": 20,
    "total_tokens": 120,
    "models": {MODEL: {}},
}


def raw(events):
    return ("\n".join(json.dumps(e) for e in events) + "\n").encode()


def native(stats=None):
    return {
        "type": "result",
        "status": "success",
        "stats": BASE_STATS if stats is None else stats,
    }


@pytest.fixture(autouse=True)
def prohibit_external_telemetry(monkeypatch):
    monkeypatch.setattr(
        runner,
        "fetch_devin_session_acus",
        lambda **kw: pytest.fail("external telemetry called"),
    )


def invoke(tmp_path, monkeypatch, data, cli="gemini"):
    monkeypatch.setattr(
        runner,
        "_run_cli_process",
        Mock(return_value=subprocess.CompletedProcess([], 0, stdout=data, stderr=b"")),
    )
    return runner._invoke_cli_phase(
        cmd_bin=cli,
        prompt="offline",
        workspace_path=tmp_path,
        model=MODEL,
        timeout_seconds=10,
        evidence_file=tmp_path / "receipt.ndjson",
    )


def persist(conn, bundle, **extra):
    run_id = ledger.record_run(
        task_id="offline",
        arm="baseline",
        model=MODEL,
        run_index=1,
        timestamp="2026-01-01T00:00:00Z",
        cost_status=bundle["cost_status"],
        exclusion_reasons=bundle["exclusion_reasons"],
        **bundle["usage"],
        conn=conn,
        validate_live_total=True,
        phase_usages=bundle.get("phase_usages"),
        **extra,
    )
    return dict(conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())


@pytest.fixture()
def priced_ledger(tmp_path):
    conn = ledger.get_connection(tmp_path / "offline.db")
    with conn:
        conn.execute(
            "INSERT INTO pricing (model,input_usd_per_mtok,cache_read_usd_per_mtok,output_usd_per_mtok,"
            " source_url,fetched_at,cache_accounting,thinking_usd_per_mtok) VALUES (?,?,?,?,?,?,?,?)",
            (MODEL, 1, 1, 1, "offline-fixture", "2026-01-01", "separate", 1),
        )
    try:
        yield conn
    finally:
        conn.close()


@pytest.mark.parametrize("thinking", [0, 10])
def test_gemini_coherent_explicit_residual_is_priced(
    tmp_path, monkeypatch, priced_ledger, thinking
):
    bundle = invoke(
        tmp_path,
        monkeypatch,
        raw([native({**BASE_STATS, "total_tokens": 120 + thinking})]),
    )
    assert bundle["usage"]["thinking_tokens"] == thinking
    assert bundle["cost_status"] is None and bundle["resolved_model"] == MODEL
    row = persist(priced_ledger, bundle)
    assert (
        row["cost_status"] == "usage_estimate"
        and row["cost_usd"] == (120 + thinking) / 1_000_000
    )


@pytest.mark.parametrize(
    "stats",
    [
        {**BASE_STATS, "input": 1},
        {**BASE_STATS, "cached": 101},
        {**BASE_STATS, "total_tokens": 110},
        {**BASE_STATS, "input": True},
        {**BASE_STATS, "output_tokens": -1},
    ],
)
def test_gemini_contradictory_counters_cannot_be_priced(
    tmp_path, monkeypatch, priced_ledger, stats
):
    bundle = invoke(tmp_path, monkeypatch, raw([native(stats)]))
    assert (
        bundle["cost_status"] == "incomplete"
        and "telemetry_conflict" in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle)
    assert (
        row["cost_status"] == "incomplete"
        and row["cost_usd"] is None
        and row["total_tokens"] is None
    )


@pytest.mark.parametrize("missing", ["cached", "total_tokens", "input_tokens"])
def test_missing_gemini_priced_counter_stays_incomplete(
    tmp_path, monkeypatch, priced_ledger, missing
):
    bundle = invoke(
        tmp_path,
        monkeypatch,
        raw([native({k: v for k, v in BASE_STATS.items() if k != missing})]),
    )
    assert (
        bundle["cost_status"] == "incomplete"
        and "partial_telemetry" in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle)
    assert row["cost_status"] == "incomplete" and row["total_tokens"] is None


@pytest.mark.parametrize(
    "models,reason",
    [
        ({MODEL: {}, FALLBACK: {}}, "mixed_resolved_models"),
        ({FALLBACK: {}}, "resolved_model_mismatch"),
        ({}, "resolved_model_unverified"),
    ],
)
def test_gemini_wrong_or_unobserved_model_never_gets_requested_rate(
    tmp_path, monkeypatch, priced_ledger, models, reason
):
    bundle = invoke(
        tmp_path, monkeypatch, raw([native({**BASE_STATS, "models": models})])
    )
    assert (
        bundle["cost_status"] == "incomplete" and reason in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle)
    assert row["cost_status"] == "incomplete" and row["cost_usd"] is None


def test_conflicting_gemini_terminals_are_not_last_one_wins(
    tmp_path, monkeypatch, priced_ledger
):
    bundle = invoke(
        tmp_path,
        monkeypatch,
        raw([native(), native({**BASE_STATS, "total_tokens": 130})]),
    )
    assert (
        bundle["cost_status"] == "incomplete"
        and "partial_telemetry" in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle)
    assert row["cost_usd"] is None and row["total_tokens"] is None


def test_identical_gemini_terminal_duplicates_do_not_invalidate_valid_usage(
    tmp_path, monkeypatch
):
    bundle = invoke(tmp_path, monkeypatch, raw([native(), native()]))
    assert bundle["cost_status"] is None and bundle["usage"]["thinking_tokens"] == 0


def test_malformed_raw_adapter_line_invalidates_otherwise_valid_terminal(
    tmp_path, monkeypatch, priced_ledger
):
    bundle = invoke(tmp_path, monkeypatch, raw([native()]) + b"not JSON\n")
    assert "partial_telemetry" in bundle["exclusion_reasons"]
    assert persist(priced_ledger, bundle)["cost_status"] == "incomplete"


def test_generic_partial_turn_coverage_is_never_settled(
    tmp_path, monkeypatch, priced_ledger
):
    events = [
        {"type": "init", "model": MODEL},
        {
            "type": "turn",
            "turn": 1,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 20,
                "cache_read_tokens": 0,
                "thinking_tokens": 0,
            },
        },
        {"type": "turn", "turn": 2},
    ]
    bundle = invoke(tmp_path, monkeypatch, raw(events), cli="fake-agy")
    assert bundle["usage"]["input_tokens"] == 100
    assert (
        bundle["cost_status"] == "incomplete"
        and "partial_telemetry" in bundle["exclusion_reasons"]
    )
    assert persist(priced_ledger, bundle)["cost_status"] == "incomplete"


def codex_turn(inp=100, out=20, cache=0):
    return {
        "type": "turn.completed",
        "model": MODEL,
        "usage": {
            "input_tokens": inp,
            "output_tokens": out,
            "cached_input_tokens": cache,
        },
    }


def test_codex_incomplete_final_turn_cannot_settle_previous_cumulative_usage(
    tmp_path, monkeypatch, priced_ledger
):
    events = [{"type": "turn.started"}, codex_turn(), {"type": "turn.started"}]
    bundle = invoke(tmp_path, monkeypatch, raw(events), cli="codex")
    assert bundle["usage"]["input_tokens"] == 100
    assert bundle["cost_status"] == "incomplete"
    assert persist(priced_ledger, bundle)["cost_status"] == "incomplete"


def test_codex_documented_cumulative_terminal_updates_remain_valid(
    tmp_path, monkeypatch
):
    events = [
        {"type": "turn.started"},
        codex_turn(),
        {"type": "turn.started"},
        codex_turn(150, 30, 10),
    ]
    bundle = invoke(tmp_path, monkeypatch, raw(events), cli="codex")
    assert bundle["usage"]["input_tokens"] == 150 and bundle["cost_status"] is None


@pytest.mark.parametrize("phase2_model,mixed", [(MODEL, False), (FALLBACK, True)])
def test_staged_phase_identity_and_zero_plus_positive_reasoning(
    tmp_path, monkeypatch, priced_ledger, phase2_model, mixed
):
    responses = [
        subprocess.CompletedProcess([], 0, stdout=raw([native()]), stderr=b""),
        subprocess.CompletedProcess(
            [],
            0,
            stdout=raw(
                [
                    native(
                        {
                            **BASE_STATS,
                            "total_tokens": 130,
                            "models": {phase2_model: {}},
                        }
                    )
                ]
            ),
            stderr=b"",
        ),
    ]
    monkeypatch.setattr(runner, "_run_cli_process", Mock(side_effect=responses))
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **kw: ("plan", None))
    monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **kw: "execute")
    ws = SimpleNamespace(path=tmp_path, snapshot_tree_hash=lambda: "base")
    bundle = runner._run_staged_two_phase(
        task_id="offline",
        arm="icm_staged",
        run_index=1,
        model=MODEL,
        cmd_bin="gemini",
        timeout_seconds=10,
        workspace=ws,
        snapshot_dir=tmp_path,
        pre_hash="base",
        instructions_text="offline",
        evidence_dir=tmp_path,
        safe_model="m",
        start_epoch=1,
        rate_card=ledger.get_pricing(MODEL, conn=priced_ledger),
    )
    assert bundle["usage"]["thinking_tokens"] == 10
    row = persist(priced_ledger, bundle)
    if mixed:
        assert (
            "mixed_resolved_models" in bundle["exclusion_reasons"]
            and bundle["resolved_model"] is None
        )
        assert row["cost_status"] == "incomplete" and row["cost_usd"] is None
    else:
        assert (
            row["cost_status"] == "usage_estimate"
            and row["cost_usd"] == 250 / 1_000_000
        )


@pytest.mark.parametrize(
    "models", [None, {MODEL: {}, "unknown": {}}, {MODEL: {}, "auto": {}}]
)
def test_gemini_init_or_placeholder_cannot_establish_terminal_model(
    tmp_path, monkeypatch, priced_ledger, models
):
    stats = {key: value for key, value in BASE_STATS.items() if key != "models"}
    if models is not None:
        stats["models"] = models
    bundle = invoke(
        tmp_path, monkeypatch, raw([{"type": "init", "model": MODEL}, native(stats)])
    )
    assert (
        bundle["cost_status"] == "incomplete"
        and "resolved_model_unverified" in bundle["exclusion_reasons"]
    )
    assert persist(priced_ledger, bundle)["cost_usd"] is None


AGY_USAGE = {
    "input_tokens": 100,
    "output_tokens": 20,
    "cache_read_tokens": 0,
    "thinking_tokens": 0,
    "total_tokens": 120,
}


def agy_terminal(usage=AGY_USAGE):
    return {
        "event": "result",
        "result": {"status": "SUCCESS", "model": MODEL, "usage": usage},
    }


def agy_turn(model=MODEL, turn=1, usage=AGY_USAGE):
    return {"event": "turn", "turn": turn, "model": model, "usage": usage}


@pytest.mark.parametrize(
    "events,reason",
    [
        ([agy_turn(FALLBACK), agy_terminal()], "mixed_resolved_models"),
        ([agy_turn(), {"type": "run_complete", "model": MODEL}], "partial_telemetry"),
        ([agy_terminal({**AGY_USAGE, "total_tokens": 1})], "telemetry_conflict"),
        ([agy_terminal(), agy_turn(turn=2)], "telemetry_conflict"),
        (
            [
                agy_turn(usage={**AGY_USAGE, "input_tokens": 200, "total_tokens": 220}),
                agy_terminal(),
            ],
            "telemetry_conflict",
        ),
        (
            [
                {
                    "event": "step_update",
                    "step_update": {
                        "step_index": 1,
                        "step_type": "agent_response",
                        "model": FALLBACK,
                        "usage": AGY_USAGE,
                    },
                },
                agy_terminal(),
            ],
            "mixed_resolved_models",
        ),
    ],
)
def test_generic_invalid_terminal_or_usage_identity_never_settles(
    tmp_path, monkeypatch, priced_ledger, events, reason
):
    bundle = invoke(
        tmp_path,
        monkeypatch,
        raw([{"type": "init", "model": MODEL}, *events]),
        cli="fake-agy",
    )
    assert (
        bundle["cost_status"] == "incomplete" and reason in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle)
    assert row["cost_status"] == "incomplete"
    if reason != "partial_telemetry":
        assert row["cost_usd"] is None
    if reason == "telemetry_conflict":
        assert row["total_tokens"] is None


def test_generic_coherent_actual_terminal_and_prior_usage_settle(
    tmp_path, monkeypatch, priced_ledger
):
    bundle = invoke(
        tmp_path, monkeypatch, raw([agy_turn(), agy_terminal()]), cli="fake-agy"
    )
    assert (
        bundle["cost_status"] is None
        and persist(priced_ledger, bundle)["cost_status"] == "usage_estimate"
    )


def test_gemini_error_terminal_is_failed_but_complete_positive_cost_can_settle(
    tmp_path, monkeypatch, priced_ledger
):
    bundle = invoke(tmp_path, monkeypatch, raw([{**native(), "status": "error"}]))
    assert (
        bundle["execution_status"] == "failed"
        and "execution_failed" in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle, execution_status=bundle["execution_status"])
    assert row["cost_status"] == "usage_estimate" and row["cost_usd"] > 0


@pytest.mark.parametrize("total,expected_cost", [(120, None), (135, 135 / 1_000_000)])
def test_generic_total_must_match_actual_separate_rate_card(
    tmp_path, monkeypatch, priced_ledger, total, expected_cost
):
    # 120 could be valid for subset accounting, but not this rate card.
    usage = {
        **AGY_USAGE,
        "cache_read_tokens": 10,
        "thinking_tokens": 5,
        "total_tokens": total,
    }
    bundle = invoke(tmp_path, monkeypatch, raw([agy_terminal(usage)]), cli="fake-agy")
    assert bundle["cost_status"] is None
    row = persist(priced_ledger, bundle)
    assert row["cost_usd"] == expected_cost
    assert row["cost_status"] == (
        "incomplete" if expected_cost is None else "usage_estimate"
    )
    if expected_cost is None:
        assert row["total_tokens"] is None and "telemetry_conflict" in json.loads(
            row["exclusion_reasons"]
        )


@pytest.mark.parametrize(
    "cli,events",
    [
        ("gemini", [native(), {"type": "tool_use", "name": "later"}]),
        (
            "fake-agy",
            [agy_terminal(), {"type": "message", "role": "assistant", "text": "later"}],
        ),
        (
            "fake-agy",
            [
                {
                    "event": "step_update",
                    "step_update": {
                        "step_index": 1,
                        "step_type": "agent_response",
                        "usage": {"input_tokens": -1},
                    },
                },
                agy_terminal(),
            ],
        ),
    ],
)
def test_late_work_and_invalid_step_counter_cannot_settle(
    tmp_path, monkeypatch, priced_ledger, cli, events
):
    bundle = invoke(tmp_path, monkeypatch, raw(events), cli=cli)
    assert (
        bundle["cost_status"] == "incomplete"
        and "telemetry_conflict" in bundle["exclusion_reasons"]
    )
    row = persist(priced_ledger, bundle)
    assert row["cost_usd"] is None and row["total_tokens"] is None


@pytest.mark.parametrize(
    "scenario,complete",
    [("cancelled_totals", False), ("masked_cache", False), ("valid", True)],
)
def test_staged_checks_each_phase_not_only_aggregate(
    tmp_path, monkeypatch, scenario, complete
):
    model = "claude-fable-5-2"
    conn = ledger.get_connection(tmp_path / "phase-accounting.db")
    try:
        ledger.seed_pricing(conn=conn)
        base = {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_tokens": 10,
            "thinking_tokens": 10,
            "total_tokens": 130,
        }
        if scenario == "cancelled_totals":
            first, second = {**base, "total_tokens": 120}, {**base, "total_tokens": 140}
        elif scenario == "masked_cache":
            first = {**base, "input_tokens": 1, "total_tokens": 31}
            second = {
                **base,
                "input_tokens": 199,
                "cache_read_tokens": 0,
                "total_tokens": 229,
            }
        else:
            first = second = base
        responses = [
            subprocess.CompletedProcess(
                [],
                0,
                stdout=raw(
                    [
                        {
                            "event": "result",
                            "result": {
                                "status": "SUCCESS",
                                "model": model,
                                "usage": usage,
                            },
                        }
                    ]
                ),
                stderr=b"",
            )
            for usage in (first, second)
        ]
        monkeypatch.setattr(runner, "_run_cli_process", Mock(side_effect=responses))
        monkeypatch.setattr(
            runner, "build_staged_prompts", lambda *a, **kw: ("plan", None)
        )
        monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **kw: "execute")
        ws = SimpleNamespace(path=tmp_path, snapshot_tree_hash=lambda: "base")
        bundle = runner._run_staged_two_phase(
            task_id="offline",
            arm="icm_staged",
            run_index=1,
            model=model,
            cmd_bin="fake-agy",
            timeout_seconds=10,
            workspace=ws,
            snapshot_dir=tmp_path,
            pre_hash="base",
            instructions_text="offline",
            evidence_dir=tmp_path,
            safe_model="m",
            start_epoch=1,
            rate_card=ledger.get_pricing(model, conn=conn),
        )
        assert bundle["cost_status"] == (None if complete else "incomplete")
        assert bundle["usage"]["total_tokens"] == (260 if complete else None)
        run_id = ledger.record_run(
            task_id="offline",
            arm="icm_staged",
            model=model,
            run_index=1,
            timestamp="2026-01-01T00:00:00Z",
            cost_status=bundle["cost_status"],
            exclusion_reasons=bundle["exclusion_reasons"],
            validate_live_total=True,
            phase_usages=bundle["phase_usages"],
            conn=conn,
            **bundle["usage"],
        )
        row = dict(conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
        if complete:
            assert (
                row["cost_status"] == "usage_estimate"
                and row["total_tokens"] == 260
                and row["cost_usd"] > 0
            )
        else:
            assert (
                row["cost_status"] == "incomplete"
                and row["cost_usd"] is None
                and row["total_tokens"] is None
            )
    finally:
        conn.close()


@pytest.mark.parametrize("scenario", ["cancelled_totals", "masked_cache"])
def test_persistence_rechecks_staged_phases_under_current_rate_card(tmp_path, scenario):
    conn = ledger.get_connection(tmp_path / "persistence-accounting.db")
    try:
        ledger.seed_pricing(conn=conn)
        base = {
            "input_tokens": 100,
            "output_tokens": 20,
            "cache_read_tokens": 10,
            "thinking_tokens": 10,
            "total_tokens": 130,
        }
        if scenario == "cancelled_totals":
            phases = [{**base, "total_tokens": 120}, {**base, "total_tokens": 140}]
        else:
            phases = [
                {**base, "input_tokens": 1, "total_tokens": 31},
                {
                    **base,
                    "input_tokens": 199,
                    "cache_read_tokens": 0,
                    "total_tokens": 229,
                },
            ]
        aggregate = {key: sum(phase[key] for phase in phases) for key in base}
        rates = ledger.get_pricing("claude-fable-5-2", conn=conn)
        assert ledger.usage_accounting_state(aggregate, rates) == "complete"
        rid = ledger.record_run(
            task_id="offline",
            arm="icm_staged",
            model="claude-fable-5-2",
            run_index=1,
            timestamp="2026-01-01T00:00:00Z",
            validate_live_total=True,
            phase_usages=phases,
            conn=conn,
            **aggregate,
        )
        row = conn.execute(
            "SELECT cost_status,cost_usd,total_tokens,exclusion_reasons FROM runs WHERE id=?",
            (rid,),
        ).fetchone()
        assert tuple(row)[:3] == (
            "incomplete",
            None,
            None,
        ) and "telemetry_conflict" in json.loads(row[3])
    finally:
        conn.close()
