"""Offline tests for positive pre-dispatch evidence and a shared monotonic deadline."""

import errno
import hashlib
import json
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import runner

ZERO = dict(
    input_tokens=0,
    output_tokens=0,
    cache_read_tokens=0,
    thinking_tokens=0,
    total_tokens=0,
)


def result(usage=ZERO, status="ERROR"):
    return (
        json.dumps({"event": "result", "result": {"status": status, "usage": usage}})
        + "\n"
    ).encode()


def invoke(tmp_path, *, cmd_bin="fake-agy", prompt="offline", **kwargs):
    return runner._invoke_cli_phase_with_infra_retry(
        cmd_bin=cmd_bin,
        prompt=prompt,
        model="offline",
        workspace_path=tmp_path,
        evidence_file=tmp_path / "result.ndjson",
        **kwargs,
    )


@pytest.mark.parametrize(
    "raw", [b"", result(), result({"input_tokens": 0, "output_tokens": 0})]
)
def test_provider_failure_without_positive_no_dispatch_evidence_never_retries(
    tmp_path, monkeypatch, raw
):
    calls = Mock(
        return_value=subprocess.CompletedProcess(
            [], 1, stdout=raw, stderr=b"rate limit"
        )
    )
    monkeypatch.setattr(runner, "_run_cli_process", calls)
    bundle = invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1 and bundle["infra_retry_attempts"] == []
    assert bundle["cost_status"] == "incomplete"
    assert bundle["evidence_hash"] == hashlib.sha256(raw).hexdigest()


def test_local_exec_error_can_retry_once_with_explicit_receipt(tmp_path, monkeypatch):
    calls = Mock(
        side_effect=[
            runner._LocalCliLaunchFailure(errno.ENOENT, "missing executable"),
            subprocess.CompletedProcess(
                [], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""
            ),
        ]
    )
    monkeypatch.setattr(runner, "_run_cli_process", calls)
    bundle = invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 2 and bundle["execution_status"] == "completed"
    (receipt,) = bundle["infra_retry_attempts"]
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
        available.append(kwargs["deadline"] - clock.monotonic())
        clock.sleep(2)
        if len(available) == 1:
            raise runner._LocalCliLaunchFailure(errno.ENOENT, "missing")
        return subprocess.CompletedProcess(
            [], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""
        )

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "_run_cli_process", fake_run)
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **kw: ("plan", None))
    monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **kw: "execute")
    ws = SimpleNamespace(
        path=tmp_path,
        snapshot_tree_hash=lambda: "base",
        rollback_to_backup=lambda: clock.sleep(1),
    )
    bundle = runner._run_staged_two_phase(
        task_id="fake",
        arm="icm_staged",
        run_index=0,
        model="offline",
        cmd_bin="fake-agy",
        timeout_seconds=12,
        workspace=ws,
        snapshot_dir=tmp_path,
        pre_hash="base",
        instructions_text="offline",
        evidence_dir=tmp_path,
        safe_model="m",
        start_epoch=1,
        max_infra_retries=1,
        infra_retry_backoff_seconds=2,
    )
    assert available == [12, 7, 5] and bundle["execution_status"] == "completed"


def test_rollback_consumes_retry_budget_no_second_dispatch(tmp_path, monkeypatch):
    clock = Clock()
    calls = Mock(side_effect=runner._LocalCliLaunchFailure(errno.ENOENT, "missing"))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "_run_cli_process", calls)
    bundle = invoke(
        tmp_path,
        timeout_seconds=4,
        infra_retry_backoff_seconds=1,
        workspace=SimpleNamespace(rollback_to_backup=lambda: clock.sleep(4)),
    )
    assert calls.call_count == 1 and bundle["execution_status"] == "failed"
    assert bundle["infra_retry_attempts"] == []


def test_non_gemini_subprocess_has_no_extra_dispatch_grace(tmp_path, monkeypatch):
    calls = Mock(
        return_value=subprocess.CompletedProcess(
            [], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""
        )
    )
    monkeypatch.setattr(runner, "_run_cli_process", calls)
    invoke(tmp_path, timeout_seconds=7, max_infra_retries=0)
    assert 0 < calls.call_args.kwargs["deadline"] - runner.time.monotonic() <= 7


@pytest.fixture(autouse=True)
def prohibit_external_telemetry(monkeypatch):
    monkeypatch.setattr(
        runner,
        "fetch_devin_session_acus",
        lambda **kw: pytest.fail("external telemetry called"),
    )
    monkeypatch.setattr(
        runner.subprocess, "Popen", lambda *a, **kw: pytest.fail("unmocked launch")
    )


def test_unknown_os_error_is_not_a_safe_retry(tmp_path, monkeypatch):
    calls = Mock(side_effect=OSError(errno.EIO, "uncertain I/O error"))
    monkeypatch.setattr(runner, "_run_cli_process", calls)
    with pytest.raises(OSError):
        invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert calls.call_count == 1


def test_phase2_prompt_elapsed_time_cannot_launch_expired_call(tmp_path, monkeypatch):
    clock = Clock()
    calls = Mock(
        return_value=subprocess.CompletedProcess(
            [], 0, stdout=result(ZERO, "SUCCESS"), stderr=b""
        )
    )
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "_run_cli_process", calls)
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **kw: ("plan", None))

    def slow_prompt(**kw):
        clock.sleep(11)
        return "execute"

    monkeypatch.setattr(runner, "build_staged_exec_prompt", slow_prompt)
    ws = SimpleNamespace(
        path=tmp_path,
        snapshot_tree_hash=lambda: "base",
        rollback_to_backup=lambda: None,
    )
    bundle = runner._run_staged_two_phase(
        task_id="fake",
        arm="icm_staged",
        run_index=0,
        model="offline",
        cmd_bin="fake-agy",
        timeout_seconds=10,
        workspace=ws,
        snapshot_dir=tmp_path,
        pre_hash="base",
        instructions_text="offline",
        evidence_dir=tmp_path,
        safe_model="m",
        start_epoch=1,
    )
    assert calls.call_count == 1
    assert bundle["execution_status"] == "timed_out"
    assert "phase1_exhausted_total_timeout" in bundle["exclusion_reasons"]


def test_command_preparation_cannot_dispatch_after_deadline(tmp_path, monkeypatch):
    clock = Clock()
    calls = Mock(side_effect=AssertionError("expired dispatch"))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner, "_run_cli_process", calls)

    def slow_build(*args):
        clock.sleep(11)
        return ["offline"]

    monkeypatch.setattr(runner, "_build_cli_command", slow_build)
    bundle = invoke(tmp_path, timeout_seconds=10)
    assert calls.call_count == 0 and bundle["execution_status"] == "timed_out"


class FakeProcess:
    """Mock only the child boundary; run the production launch/communication code."""

    def __init__(self, *, raw=None, error=None, cleanup_error=None, returncode=0):
        self.raw = result(ZERO, "SUCCESS") if raw is None else raw
        self.error = error
        self.cleanup_error = cleanup_error
        self.returncode = returncode
        self.inputs = []
        self.killed = False
        self.waited = False
        self.exited = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.exited = True
        if self.cleanup_error:
            raise self.cleanup_error

    def communicate(self, input=None, timeout=None):
        self.inputs.append((input, timeout))
        if self.error is not None:
            error, self.error = self.error, None
            raise error
        return self.raw, b""

    def kill(self):
        self.killed = True

    def wait(self):
        self.waited = True
        return self.returncode

    def poll(self):
        return self.returncode


@pytest.mark.parametrize("cmd_bin", ["fake-agy", "codex", "gemini"])
@pytest.mark.parametrize(
    "err", [errno.ENOENT, errno.ENOTDIR, errno.EACCES, errno.ENOEXEC]
)
def test_constructor_whitelist_retries_real_helper_preserving_pipes(
    tmp_path, monkeypatch, cmd_bin, err
):
    process = FakeProcess()
    launch = Mock(side_effect=[OSError(err, "constructor failed"), process])
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    bundle = invoke(
        tmp_path, cmd_bin=cmd_bin, timeout_seconds=10, infra_retry_backoff_seconds=0
    )
    assert launch.call_count == 2
    assert (
        bundle["execution_status"] == "completed"
        and bundle["provider_dispatched"] is True
    )
    (receipt,) = bundle["infra_retry_attempts"]
    assert receipt["retry_basis"] == "local_exec_failure"
    raw = (tmp_path / "result.ndjson").read_bytes()
    assert json.loads(raw)["errno"] == err
    assert receipt["evidence_hash"] == hashlib.sha256(raw).hexdigest()
    argv = launch.call_args.args[0]
    assert launch.call_args.kwargs == {
        "cwd": str(tmp_path),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.PIPE if cmd_bin == "gemini" else subprocess.DEVNULL,
    }
    ((stdin_bytes, remaining),) = process.inputs
    assert stdin_bytes == (b"offline" if cmd_bin == "gemini" else None)
    assert 0 < remaining <= 10
    if cmd_bin == "gemini":
        assert argv[-2:] == ["-p", ""]
    else:
        assert "offline" in argv
    assert process.exited


@pytest.mark.parametrize(
    "error",
    [
        PermissionError(errno.EACCES, "read denied"),
        FileNotFoundError(errno.ENOENT, "pipe disappeared"),
        OSError(errno.ENOTDIR, "pipe path"),
        OSError(errno.ENOEXEC, "pipe format"),
        KeyboardInterrupt(),
        SystemExit(2),
    ],
)
def test_postlaunch_communication_error_cannot_retry(tmp_path, monkeypatch, error):
    process = FakeProcess(error=error)
    launch = Mock(return_value=process)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(type(error)):
        invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert launch.call_count == 1 and process.killed and process.exited
    assert not (tmp_path / "result.ndjson").exists()


def test_postlaunch_context_cleanup_error_cannot_retry(tmp_path, monkeypatch):
    process = FakeProcess(cleanup_error=PermissionError(errno.EACCES, "cleanup failed"))
    launch = Mock(return_value=process)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(PermissionError):
        invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert launch.call_count == 1 and process.exited
    assert not (tmp_path / "result.ndjson").exists()


def test_constructor_unknown_os_error_cannot_retry(tmp_path, monkeypatch):
    launch = Mock(side_effect=OSError(errno.EIO, "unknown launch error"))
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(OSError, match="unknown launch error"):
        invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=0)
    assert launch.call_count == 1


def test_gemini_prompt_encoding_is_inside_deadline(tmp_path, monkeypatch):
    clock = Clock()

    class SlowPrompt(str):
        def encode(self, *args, **kwargs):
            clock.sleep(11)
            return super().encode(*args, **kwargs)

    launch = Mock(side_effect=AssertionError("expired dispatch"))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    bundle = invoke(
        tmp_path, cmd_bin="gemini", prompt=SlowPrompt("offline"), timeout_seconds=10
    )
    assert launch.call_count == 0
    assert (
        bundle["execution_status"] == "timed_out"
        and bundle["provider_dispatched"] is False
    )
    assert bundle["infra_retry_attempts"] == []


@pytest.mark.parametrize("launch_delay", [6, 11])
def test_constructor_elapsed_time_reduces_communication_budget(
    tmp_path, monkeypatch, launch_delay
):
    clock = Clock()
    process = FakeProcess()

    def launch(*args, **kwargs):
        clock.sleep(launch_delay)
        return process

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    bundle = invoke(tmp_path, timeout_seconds=10)
    assert bundle["provider_dispatched"] is True
    if launch_delay < 10:
        assert process.inputs == [(None, 4)]
        assert bundle["execution_status"] == "completed"
    else:
        if runner.sys.platform != "win32":
            assert process.inputs == [] and process.waited
        assert process.killed and bundle["execution_status"] == "timed_out"
        assert bundle["infra_retry_attempts"] == []


def test_timeout_kills_waits_retains_partial_output_and_skips_metadata(
    tmp_path, monkeypatch
):
    error = subprocess.TimeoutExpired(
        ["offline"], 10, output=b"partial", stderr=b"stderr"
    )
    process = FakeProcess(error=error, raw=b"partial")
    launch = Mock(return_value=process)
    metadata = Mock(side_effect=AssertionError("post-timeout metadata lookup"))
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    monkeypatch.setattr(runner, "fetch_devin_session_acus", metadata)
    bundle = invoke(
        tmp_path,
        timeout_seconds=10,
        devin_session_id="synthetic-id",
        devin_org_id="synthetic-org",
        devin_api_key="synthetic-key",
    )
    assert launch.call_count == 1 and process.killed and process.exited
    if runner.sys.platform != "win32":
        assert process.waited
    assert (
        bundle["execution_status"] == "timed_out"
        and bundle["provider_dispatched"] is True
    )
    assert (tmp_path / "result.ndjson").read_bytes() == b"partial"
    assert bundle["infra_retry_attempts"] == []
    metadata.assert_not_called()


def test_metadata_socket_timeout_bounded_by_remaining_cli_time(tmp_path, monkeypatch):
    clock = Clock()
    process = FakeProcess()
    original = process.communicate

    def communicate(*args, **kwargs):
        clock.sleep(7)
        return original(*args, **kwargs)

    process.communicate = communicate
    metadata = Mock(return_value=None)
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "Popen", Mock(return_value=process))
    monkeypatch.setattr(runner, "fetch_devin_session_acus", metadata)
    invoke(
        tmp_path,
        timeout_seconds=10,
        devin_session_id="synthetic-id",
        devin_org_id="synthetic-org",
        devin_api_key="synthetic-key",
    )
    assert metadata.call_args.kwargs["timeout"] == 3


@pytest.mark.parametrize(
    "timeout", [0, -1, float("nan"), float("inf"), -float("inf"), True, None, "bogus"]
)
def test_bad_timeout_rejected_before_any_dispatch(tmp_path, monkeypatch, timeout):
    launch = Mock(side_effect=AssertionError("invalid timeout launched"))
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(ValueError, match="timeout_seconds"):
        invoke(tmp_path, timeout_seconds=timeout)
    with pytest.raises(ValueError, match="timeout_seconds"):
        runner.run_benchmark_live("BENCH-005", "baseline", 1, timeout_seconds=timeout)
    launch.assert_not_called()


@pytest.mark.parametrize(
    "retry", [-1, 1.1, float("nan"), float("inf"), True, None, "bogus"]
)
def test_bad_retry_count_rejected_before_any_dispatch(tmp_path, monkeypatch, retry):
    launch = Mock(side_effect=AssertionError("invalid retry count launched"))
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(ValueError, match="max_infra_retries"):
        invoke(tmp_path, timeout_seconds=10, max_infra_retries=retry)
    with pytest.raises(ValueError, match="max_infra_retries"):
        runner.run_benchmark_live("BENCH-005", "baseline", 1, max_infra_retries=retry)
    launch.assert_not_called()


@pytest.mark.parametrize(
    "backoff", [-1, float("nan"), float("inf"), True, None, "bogus"]
)
def test_bad_backoff_rejected_before_any_dispatch(tmp_path, monkeypatch, backoff):
    launch = Mock(side_effect=AssertionError("invalid backoff launched"))
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(ValueError, match="infra_retry_backoff_seconds"):
        invoke(tmp_path, timeout_seconds=10, infra_retry_backoff_seconds=backoff)
    with pytest.raises(ValueError, match="infra_retry_backoff_seconds"):
        runner.run_benchmark_live(
            "BENCH-005", "baseline", 1, infra_retry_backoff_seconds=backoff
        )
    launch.assert_not_called()


@pytest.mark.parametrize(
    "deadline", [float("nan"), float("inf"), -float("inf"), True, "bogus"]
)
def test_bad_deadline_rejected_before_any_dispatch(tmp_path, monkeypatch, deadline):
    launch = Mock(side_effect=AssertionError("invalid deadline launched"))
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(ValueError, match="deadline"):
        invoke(tmp_path, timeout_seconds=10, deadline=deadline)
    with pytest.raises(ValueError, match="deadline"):
        runner._run_cli_process(["offline"], cwd=str(tmp_path), deadline=deadline)
    launch.assert_not_called()


def test_final_prelaunch_check_rejects_expired_deadline(tmp_path, monkeypatch):
    clock = Clock()
    launch = Mock(side_effect=AssertionError("expired dispatch"))
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    with pytest.raises(runner._CliDeadlineBeforeLaunch):
        runner._run_cli_process(
            ["offline"], cwd=str(tmp_path), deadline=clock.monotonic()
        )
    launch.assert_not_called()


def test_nonstaged_public_prompt_build_counts_against_deadline(tmp_path, monkeypatch):
    clock = Clock()
    launch = Mock(side_effect=AssertionError("expired dispatch"))
    original = runner._invoke_cli_phase_with_infra_retry
    workspace = SimpleNamespace(
        path=tmp_path,
        capture_backup=lambda: None,
        snapshot_tree_hash=lambda: "base",
        cleanup=Mock(),
    )

    def slow_prompt(*args, **kwargs):
        clock.sleep(11)
        return "offline"

    class StopAfterDispatchBoundary(Exception):
        pass

    def inspect_bundle(**kwargs):
        assert kwargs["deadline"] == 110
        bundle = original(**kwargs)
        assert (
            bundle["execution_status"] == "timed_out"
            and bundle["provider_dispatched"] is False
        )
        raise StopAfterDispatchBoundary

    monkeypatch.setattr(runner.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    monkeypatch.setattr(runner, "DEFAULT_EVIDENCE_DIR", tmp_path)
    monkeypatch.setattr(runner, "_resolve_cli_binary", lambda cmd: "fake-agy")
    monkeypatch.setattr(runner, "ProtectedEvaluator", lambda evaluator: None)
    monkeypatch.setattr(
        runner.WorkspaceManager, "prepare_arm_workspace", lambda **kw: workspace
    )
    monkeypatch.setattr(runner, "_build_live_prompt", slow_prompt)
    monkeypatch.setattr(runner, "_invoke_cli_phase_with_infra_retry", inspect_bundle)
    with pytest.raises(StopAfterDispatchBoundary):
        runner.run_benchmark_live("BENCH-005", "baseline", 1, timeout_seconds=10)
    launch.assert_not_called()
    workspace.cleanup.assert_called_once()


def test_staged_phase2_command_expiry_does_not_claim_context_reset(
    tmp_path, monkeypatch
):
    clock = Clock()
    process = FakeProcess()
    launch = Mock(return_value=process)
    cmd_calls = []

    def maybe_slow_command(*args):
        cmd_calls.append(args)
        if len(cmd_calls) == 2:
            clock.sleep(11)
        return ["offline"]

    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(runner.subprocess, "Popen", launch)
    monkeypatch.setattr(runner, "_build_cli_command", maybe_slow_command)
    monkeypatch.setattr(runner, "build_staged_prompts", lambda *a, **kw: ("plan", None))
    monkeypatch.setattr(runner, "build_staged_exec_prompt", lambda **kw: "execute")
    ws = SimpleNamespace(
        path=tmp_path,
        snapshot_tree_hash=lambda: "base",
        rollback_to_backup=lambda: None,
    )
    bundle = runner._run_staged_two_phase(
        task_id="fake",
        arm="icm_staged",
        run_index=0,
        model="offline",
        cmd_bin="fake-agy",
        timeout_seconds=10,
        workspace=ws,
        snapshot_dir=tmp_path,
        pre_hash="base",
        instructions_text="offline",
        evidence_dir=tmp_path,
        safe_model="m",
        start_epoch=1,
    )
    assert launch.call_count == 1 and len(cmd_calls) == 2
    assert (
        bundle["execution_status"] == "timed_out"
        and bundle["context_reset_event"] is None
    )
    (manifest,) = [
        path for path in tmp_path.glob("*.ndjson") if "phase" not in path.name
    ]
    summary = json.loads(manifest.read_bytes())
    assert summary["phase1_provider_dispatched"] is True
    assert summary["phase2_provider_dispatched"] is False
