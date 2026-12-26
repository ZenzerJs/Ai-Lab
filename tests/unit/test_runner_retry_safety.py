"""No-provider regression tests for retry provenance and shared elapsed time."""
import hashlib
import errno
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import ledger, runner

ZERO = dict(input_tokens=0, output_tokens=0, thinking_tokens=0, cache_read_tokens=0, total_tokens=0)


def result(usage, status="ERROR"):
    return {"event": "result", "result": {"status": status, "usage": usage, "num_turns": 0}}


def body(events):
    return ("\n".join(json.dumps(x) for x in events) + "\n").encode()


def invoke(tmp_path, cmd, **kwargs):
    return runner._invoke_cli_phase_with_infra_retry(
        cmd_bin=str(cmd), prompt="offline", model="offline", workspace_path=tmp_path,
        evidence_file=tmp_path / "attempt.ndjson", max_infra_retries=1, **kwargs,
    )


@pytest.mark.parametrize("events,unknown", [
    ([], True), ([result({})], True), ([result({"input_tokens": 0, "output_tokens": 0})], True),
    ([result({**ZERO, "thinking_tokens": 1, "total_tokens": 1})], False),
    ([result({**ZERO, "total_tokens": 1})], False),
    ([{"event": "tool_use", "name": "read"}, result(ZERO)], True),
    ([result(ZERO), result(ZERO)], True),
])
def test_ambiguous_or_billable_errors_never_retry(tmp_path, monkeypatch, events, unknown):
    raw = body(events)
    calls = Mock(return_value=subprocess.CompletedProcess([], 1, stdout=raw, stderr=b"rate limit"))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    answer = invoke(tmp_path, "fake-agy", timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1
    assert answer["infra_retry_attempts"] == [] and not answer["zero_usage_confirmed"]
    assert answer["evidence_hash"] == hashlib.sha256(raw).hexdigest()
    if unknown:
        assert answer["cost_status"] == "incomplete" and "partial_telemetry" in answer["exclusion_reasons"]


def test_malformed_stream_plus_zero_is_not_known_free(tmp_path, monkeypatch):
    raw = b"not a json record\n" + body([result(ZERO)])
    calls = Mock(return_value=subprocess.CompletedProcess([], 1, stdout=raw, stderr=b"rate limit"))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    answer = invoke(tmp_path, "fake-agy", timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1 and answer["cost_status"] == "incomplete"
    assert answer["zero_usage_confirmed"] is False


@pytest.mark.skipif(os.name == "nt", reason="POSIX shebang fixture; platform-neutral cases run on Windows")
def test_real_missing_cli_then_local_install_preserves_raw_receipts(tmp_path):
    fake = tmp_path / "fake-agy"
    def install():  # real ENOENT first, an explicit test-only CLI on retry
        fake.write_text(
            f"#!{sys.executable}\nfrom pathlib import Path\nimport sys\n"
            "counter = Path('calls')\ncounter.write_text(counter.read_text() + '1' if counter.exists() else '1')\n"
            f"sys.stdout.buffer.write({body([result(ZERO, 'SUCCESS')])!r})\n"
        )
        fake.chmod(0o700)
    answer = invoke(tmp_path, fake, timeout_seconds=10, infra_retry_backoff_seconds=0,
                    workspace=SimpleNamespace(rollback_to_backup=install))
    assert (tmp_path / "calls").read_text() == "1" and answer["execution_status"] == "completed"
    retry, = answer["infra_retry_attempts"]
    assert retry["retry_basis"] == "local_exec_failure"
    assert json.loads(Path(retry["evidence_ref"]).read_bytes())["provider_dispatched"] is False
    for receipt in (retry, answer):
        assert hashlib.sha256(Path(receipt["evidence_ref"]).read_bytes()).hexdigest() == receipt["evidence_hash"]
    assert retry["evidence_ref"] != answer["evidence_ref"]


def test_gemini_native_zero_never_inferred_from_partial_or_conflicting_fields():
    stats = dict(input_tokens=0, output_tokens=0, cached=0, total_tokens=0, duration_ms=20)
    def eligible(counters):
        return runner._explicit_zero_attempt([{"type": "result", "stats": counters}])
    assert eligible(stats)
    for key in ("total_tokens", "cached", "output_tokens", "input_tokens"):
        assert not eligible({k: v for k, v in stats.items() if k != key})
    for extra in ({"tool_calls": 1}, {"other_tokens": 1}, {"models": {"m": {}}}, {"input": False}):
        assert not eligible({**stats, **extra})


class Clock:
    def __init__(self):
        self.t = 100.0

    def monotonic(self):
        return self.t

    def sleep(self, sec):
        self.t += sec


def test_retry_and_both_stages_use_one_deadline(tmp_path, monkeypatch):
    clock = Clock()
    observed = []
    def fake_run(cmd, **kwargs):
        observed.append(kwargs["timeout"])
        clock.sleep(2)
        failed = len(observed) == 1
        if failed:
            raise FileNotFoundError(errno.ENOENT, "CLI missing", cmd[0])
        return subprocess.CompletedProcess(cmd, 0, stdout=body([result(ZERO, "SUCCESS")]), stderr=b"")
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **k: ("plan", None))
    monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **k: "execute")
    ws = SimpleNamespace(path=tmp_path, snapshot_tree_hash=lambda: "base", rollback_to_backup=lambda: clock.sleep(1))
    answer = runner._run_staged_two_phase(
        task_id="fake", arm="icm_staged", run_index=0, model="m", cmd_bin="fake-agy",
        timeout_seconds=12, workspace=ws, snapshot_dir=tmp_path, pre_hash="base",
        instructions_text="offline", evidence_dir=tmp_path, safe_model="m", start_epoch=1,
        max_infra_retries=1, infra_retry_backoff_seconds=2,
    )
    assert observed == [12, 7, 5]
    assert answer["execution_status"] == "completed" and len(answer["infra_retry_attempts"]) == 1


def test_no_process_started_after_budget_elapses_during_rollback(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(runner, "time", clock)
    calls = Mock(side_effect=FileNotFoundError(errno.ENOENT, "CLI missing", "fake-agy"))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    answer = invoke(tmp_path, "fake-agy", timeout_seconds=4, infra_retry_backoff_seconds=1,
                    workspace=SimpleNamespace(rollback_to_backup=lambda: clock.sleep(4)))
    assert calls.call_count == 1 and answer["execution_status"] == "failed"
    assert answer["infra_retry_attempts"] == []


@pytest.mark.parametrize("stats,partial", [
    ({"input": 11, "output_tokens": 3}, True),
    ({"input_tokens": 11, "output_tokens": 3, "total_tokens": 14}, True),
    ({"input_tokens": 11, "cached": 5, "output_tokens": 3, "total_tokens": 10}, True),
    ({"input_tokens": 11, "cached": 5, "input": 9, "output_tokens": 3, "total_tokens": 14}, True),
    ({"input_tokens": 11, "cached": 5, "output_tokens": 3, "total_tokens": 14}, False),
    ({"input_tokens": 11, "cached": 5, "output_tokens": 3, "total_tokens": 17}, False),
])
def test_success_does_not_substitute_for_complete_gemini_cost_evidence(tmp_path, monkeypatch, stats, partial):
    raw = body([{"type": "result", "status": "success", "stats": stats}])
    calls = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=raw, stderr=b""))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    answer = invoke(tmp_path, "gemini", timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1 and answer["execution_status"] == "completed"
    assert ("partial_telemetry" in answer["exclusion_reasons"]) is partial
    assert (answer["cost_status"] == "incomplete") is partial
    if "total_tokens" not in stats:
        assert answer["usage"]["total_tokens"] is None


@pytest.mark.parametrize("via_import", [True, False])
def test_partial_native_total_persists_as_null_in_ledger(tmp_path, via_import):
    conn = ledger.get_connection(tmp_path / "offline.db")
    try:
        ledger.init_db(conn)
        ledger.seed_pricing(Path(__file__).resolve().parents[2] / "config/PRICING.json", conn=conn)
        values = dict(task_id="demo", arm="baseline", model="gemini-4-neon", run_index=1,
                      timestamp="2026-12-26T00:00:00Z", input_tokens=11, output_tokens=3,
                      exclusion_reasons=["partial_telemetry"])
        run_id = ledger.import_run(conn, values) if via_import else ledger.record_run(conn=conn, **values)
        row = conn.execute("SELECT total_tokens,cost_status FROM runs WHERE id=?", (run_id,)).fetchone()
        assert tuple(row) == (None, "incomplete")
    finally:
        conn.close()


def _staged_native_gemini(tmp_path, monkeypatch, *, second_model="gemini-4-neon"):
    def native_result(model, total):
        return body([
            {"type": "init", "model": model},
            {"type": "result", "status": "success", "stats": {
                "input_tokens": 100, "input": 70, "cached": 30,
                "output_tokens": 10, "total_tokens": total,
            }},
        ])
    responses = [
        subprocess.CompletedProcess([], 0, stdout=native_result("gemini-4-neon", 110), stderr=b""),
        subprocess.CompletedProcess([], 0, stdout=native_result(second_model, 125), stderr=b""),
    ]
    monkeypatch.setattr(runner.subprocess, "run", Mock(side_effect=responses))
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **k: ("plan", None))
    monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **k: "execute")
    ws = SimpleNamespace(path=tmp_path, snapshot_tree_hash=lambda: "base")
    return runner._run_staged_two_phase(
        task_id="fake", arm="icm_staged", run_index=0, model="gemini-4-neon", cmd_bin="gemini",
        timeout_seconds=30, workspace=ws, snapshot_dir=tmp_path, pre_hash="base",
        instructions_text="offline", evidence_dir=tmp_path, safe_model="gemini-4-neon", start_epoch=1,
    )


def test_staged_gemini_known_zero_thinking_does_not_erase_positive_count(tmp_path, monkeypatch):
    answer = _staged_native_gemini(tmp_path, monkeypatch)
    assert answer["usage"] == {
        "input_tokens": 140, "cache_read_tokens": 60, "output_tokens": 20,
        "thinking_tokens": 15, "total_tokens": 235,
    }
    assert answer["cost_status"] is None
    conn = ledger.get_connection(tmp_path / "offline.db")
    try:
        ledger.init_db(conn)
        ledger.seed_pricing(Path(__file__).resolve().parents[2] / "config/PRICING.json", conn=conn)
        run_id = ledger.record_run(
            conn=conn, task_id="fake", arm="icm_staged", model="gemini-4-neon", run_index=1,
            timestamp="2026-12-26T00:00:00Z", cost_status=answer["cost_status"], **answer["usage"],
        )
        row = conn.execute("SELECT thinking_tokens,cost_status,cost_usd FROM runs WHERE id=?", (run_id,)).fetchone()
        assert tuple(row) == (15, "usage_estimate", 0.000954)
    finally:
        conn.close()


def test_staged_gemini_different_resolved_models_are_not_comparable(tmp_path, monkeypatch):
    answer = _staged_native_gemini(tmp_path, monkeypatch, second_model="gemini-4-argon")
    assert answer["usage"]["thinking_tokens"] == 15  # known actual usage still useful
    assert "mixed_resolved_models" in answer["exclusion_reasons"]
    assert answer["resolved_model"] is None and answer["cost_status"] == "incomplete"


def test_native_gemini_multiple_result_models_are_not_comparable(tmp_path, monkeypatch):
    stats = {"input_tokens": 100, "input": 70, "cached": 30, "output_tokens": 10, "total_tokens": 110,
             "models": {"gemini-4-neon": {}, "gemini-4-argon": {}}}
    raw = body([{"type": "result", "status": "success", "stats": stats}])
    monkeypatch.setattr(runner.subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0, stdout=raw, stderr=b"")))
    answer = invoke(tmp_path, "gemini", timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert answer["usage"]["thinking_tokens"] == 0
    assert "mixed_resolved_models" in answer["exclusion_reasons"]
    assert answer["resolved_model"] is None and answer["cost_status"] == "incomplete"


@pytest.mark.parametrize("actual,expected_mismatch", [("gemini-4-neon", False), ("gemini-4-argon", True)])
def test_native_gemini_requested_vs_resolved_identity_controls_cost(tmp_path, monkeypatch, actual, expected_mismatch):
    raw = body([
        {"type": "init", "model": actual},
        {"type": "result", "status": "success", "stats": {
            "input_tokens": 100, "input": 70, "cached": 30, "output_tokens": 10, "total_tokens": 110,
        }},
    ])
    monkeypatch.setattr(runner.subprocess, "run", Mock(return_value=subprocess.CompletedProcess([], 0, stdout=raw, stderr=b"")))
    answer = runner._invoke_cli_phase_with_infra_retry(
        cmd_bin="gemini", prompt="offline", workspace_path=tmp_path,
        model="gemini-4-neon", timeout_seconds=10, evidence_file=tmp_path / "result.ndjson",
    )
    assert answer["resolved_model"] == actual
    assert ("resolved_model_mismatch" in answer["exclusion_reasons"]) is expected_mismatch
    conn = ledger.get_connection(tmp_path / "offline.db")
    try:
        ledger.init_db(conn)
        ledger.seed_pricing(Path(__file__).resolve().parents[2] / "config/PRICING.json", conn=conn)
        run_id = ledger.record_run(
            conn=conn, task_id="fake", arm="baseline", model="gemini-4-neon", run_index=1,
            timestamp="2026-12-26T00:00:00Z", cost_status=answer["cost_status"],
            exclusion_reasons=answer["exclusion_reasons"], **answer["usage"],
        )
        row = dict(conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone())
        assert row["cost_status"] == ("incomplete" if expected_mismatch else "usage_estimate")
        assert row["cost_usd"] == (None if expected_mismatch else 0.000365)
        if expected_mismatch:
            assert not ledger.evaluate_run_eligibility(row)["is_comparison_eligible"]
    finally:
        conn.close()


def test_import_model_mismatch_cannot_settle_at_requested_rate(tmp_path):
    conn = ledger.get_connection(tmp_path / "offline.db")
    try:
        ledger.init_db(conn)
        ledger.seed_pricing(Path(__file__).resolve().parents[2] / "config/PRICING.json", conn=conn)
        run_id = ledger.import_run(conn, {
            "task_id": "fake", "arm": "baseline", "model": "gemini-4-neon", "run_index": 1,
            "input_tokens": 70, "cache_read_tokens": 30, "output_tokens": 10,
            "exclusion_reasons": ["resolved_model_mismatch"], "cost_usd": 0.000365,
        })
        row = conn.execute("SELECT cost_usd,cost_status,total_tokens FROM runs WHERE id=?", (run_id,)).fetchone()
        assert tuple(row) == (None, "incomplete", None)
    finally:
        conn.close()
