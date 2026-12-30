"""Offline tests for positive pre-dispatch evidence and a shared monotonic deadline."""
import errno
import hashlib
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import runner

ZERO = dict(input_tokens=0, output_tokens=0, cache_read_tokens=0, thinking_tokens=0, total_tokens=0)


def result(usage=ZERO, status="ERROR"):
    return (json.dumps({"event": "result", "result": {"status": status, "usage": usage}}) + "\n").encode()


def invoke(tmp_path, **kwargs):
    return runner._invoke_cli_phase_with_infra_retry(
        cmd_bin="fake-agy", prompt="offline", model="offline", workspace_path=tmp_path,
        evidence_file=tmp_path / "result.ndjson", **kwargs,
    )


@pytest.mark.parametrize("raw", [b"", result(), result({"input_tokens": 0, "output_tokens": 0})])
def test_provider_failure_without_positive_no_dispatch_evidence_never_retries(tmp_path, monkeypatch, raw):
    calls = Mock(return_value=subprocess.CompletedProcess([], 1, stdout=raw, stderr=b"rate limit"))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    bundle = invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1 and bundle["infra_retry_attempts"] == []
    assert bundle["cost_status"] == "incomplete"
    assert bundle["evidence_hash"] == hashlib.sha256(raw).hexdigest()


def test_local_exec_error_can_retry_once_with_explicit_receipt(tmp_path, monkeypatch):
    calls = Mock(side_effect=[
        FileNotFoundError(errno.ENOENT, "missing executable"),
        subprocess.CompletedProcess([], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""),
    ])
    monkeypatch.setattr(runner.subprocess, "run", calls)
    bundle = invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 2 and bundle["execution_status"] == "completed"
    receipt, = bundle["infra_retry_attempts"]
    assert receipt["retry_basis"] == "local_exec_failure"
    original = (tmp_path / "result.ndjson").read_bytes()
    assert json.loads(original)["provider_dispatched"] is False
    assert receipt["evidence_hash"] == hashlib.sha256(original).hexdigest()


class Clock:
    def __init__(self):
        self.t = 100.0
    def monotonic(self):
        return self.t
    def sleep(self, seconds):
        self.t += seconds


def test_retry_and_staged_calls_share_one_deadline(tmp_path, monkeypatch):
    clock = Clock()
    available = []
    def fake_run(*args, **kwargs):
        available.append(kwargs["timeout"])
        clock.sleep(2)
        if len(available) == 1:
            raise FileNotFoundError(errno.ENOENT, "missing")
        return subprocess.CompletedProcess([], 0, stdout=result(ZERO, "SUCCESS"), stderr=b"")

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "run", fake_run)
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **kw: ("plan", None))
    monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **kw: "execute")
    ws = SimpleNamespace(path=tmp_path, snapshot_tree_hash=lambda: "base", rollback_to_backup=lambda: clock.sleep(1))
    bundle = runner._run_staged_two_phase(
        task_id="fake", arm="icm_staged", run_index=0, model="offline", cmd_bin="fake-agy",
        timeout_seconds=12, workspace=ws, snapshot_dir=tmp_path, pre_hash="base",
        instructions_text="offline", evidence_dir=tmp_path, safe_model="m", start_epoch=1,
        max_infra_retries=1, infra_retry_backoff_seconds=2,
    )
    assert available == [12, 7, 5] and bundle["execution_status"] == "completed"


def test_rollback_consumes_retry_budget_no_second_dispatch(tmp_path, monkeypatch):
    clock = Clock()
    calls = Mock(side_effect=FileNotFoundError(errno.ENOENT, "missing"))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "run", calls)
    bundle = invoke(
        tmp_path, timeout_seconds=4, infra_retry_backoff_seconds=1,
        workspace=SimpleNamespace(rollback_to_backup=lambda: clock.sleep(4)),
    )
    assert calls.call_count == 1 and bundle["execution_status"] == "failed"
    assert bundle["infra_retry_attempts"] == []


def test_non_gemini_subprocess_has_no_extra_dispatch_grace(tmp_path, monkeypatch):
    calls = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    invoke(tmp_path, timeout_seconds=7, max_infra_retries=0)
    assert calls.call_args.kwargs["timeout"] <= 7


@pytest.fixture(autouse=True)
def prohibit_external_telemetry(monkeypatch):
    monkeypatch.setattr(runner, "fetch_devin_session_acus", lambda **kw: pytest.fail("external telemetry called"))


def test_unknown_os_error_is_not_a_safe_retry(tmp_path, monkeypatch):
    calls = Mock(side_effect=OSError(errno.EIO, "uncertain I/O error"))
    monkeypatch.setattr(runner.subprocess, "run", calls)
    with pytest.raises(OSError):
        invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1


def test_phase2_prompt_elapsed_time_cannot_launch_expired_call(tmp_path, monkeypatch):
    clock = Clock()
    calls = Mock(return_value=subprocess.CompletedProcess([], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "run", calls)
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **kw: ("plan", None))
    def slow_prompt(**kw):
        clock.sleep(11)
        return "execute"
    monkeypatch.setattr(runner, "build_staged_exec_prompt", slow_prompt)
    ws = SimpleNamespace(path=tmp_path, snapshot_tree_hash=lambda: "base", rollback_to_backup=lambda: None)
    bundle = runner._run_staged_two_phase(
        task_id="fake", arm="icm_staged", run_index=0, model="offline", cmd_bin="fake-agy",
        timeout_seconds=10, workspace=ws, snapshot_dir=tmp_path, pre_hash="base",
        instructions_text="offline", evidence_dir=tmp_path, safe_model="m", start_epoch=1,
    )
    assert calls.call_count == 1
    assert bundle["execution_status"] == "timed_out"
    assert "phase1_exhausted_total_timeout" in bundle["exclusion_reasons"]


def test_command_preparation_cannot_dispatch_after_deadline(tmp_path, monkeypatch):
    clock = Clock()
    calls = Mock(side_effect=AssertionError("expired dispatch"))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "run", calls)
    def slow_build(*args):
        clock.sleep(11)
        return ["offline"]
    monkeypatch.setattr(runner, "_build_cli_command", slow_build)
    bundle = invoke(tmp_path, timeout_seconds=10)
    assert calls.call_count == 0 and bundle["execution_status"] == "timed_out"
