"""Offline unit tests for PR 2 SQLite campaign recovery, fencing, and spend circuit breaker."""

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from scripts import campaign, ledger, runner


def _make_manifest(
    num_tasks: int = 25, arms=("baseline", "icm_v3"), model: str = "gemini-4-neon"
):
    tasks = [f"TASK-{i:03d}" for i in range(1, num_tasks + 1)]
    return campaign.plan_campaign(
        tasks=tasks,
        arms=list(arms),
        repetitions=1,
        random_seed=42,
        cache_conditions=["cold"],
        model=model,
    )


def test_50_slot_campaign_recovery_skips_completed_and_quarantines_ambiguous(
    tmp_path: Path,
):
    db_file = tmp_path / "recovery.db"
    manifest = _make_manifest(num_tasks=25, arms=("baseline", "icm_v3"))
    assert len(manifest.slots) == 50

    ordered = sorted(manifest.slots, key=lambda s: s.planned_order)
    calls = []

    def fake_runner(**kwargs):
        calls.append((kwargs["task_id"], kwargs["arm"], kwargs["attempt_id"]))
        return {
            "execution_status": "completed",
            "verification_status": "passed",
            "cost_usd": 0.10,
            "cost_status": "usage_estimate",
        }

    # Interruption point 1: seed DB, simulate 10 completed + 1 crashed in-flight (claimed) slot
    conn = ledger.get_connection(db_file)
    slot_rows = campaign.sync_campaign_slots(conn, manifest)
    assert len(slot_rows) == 50
    for s in ordered[:10]:
        ok, _ = campaign.claim_campaign_slot(
            conn, manifest.campaign_id, s.slot_id, f"att-pre-{s.slot_id}"
        )
        assert ok
        assert campaign.finalize_campaign_slot(
            conn,
            manifest.campaign_id,
            s.slot_id,
            f"att-pre-{s.slot_id}",
            "completed",
            cost_usd=0.10,
        )

    crashed_slot = ordered[10]
    ok, _ = campaign.claim_campaign_slot(
        conn, manifest.campaign_id, crashed_slot.slot_id, "att-crashed"
    )
    assert ok
    # Simulate dead PID holding the lock when crash occurred
    with conn:
        conn.execute(
            "INSERT OR REPLACE INTO campaign_locks (campaign_id, pid, started_at) VALUES (?, ?, ?)",
            (manifest.campaign_id, 999999, "2026-12-23T00:00:00Z"),
        )
    conn.close()

    # Restart: must skip 10 completed, quarantine crashed slot as ambiguous, and run remaining 39
    res = campaign.execute_campaign_batch(
        manifest=manifest,
        db_path=db_file,
        run_callable=fake_runner,
    )
    assert res["skipped_count"] == 11
    assert res["executed_count"] == 39
    assert len(calls) == 39

    called_pairs = {(t, a) for t, a, _ in calls}
    for s in ordered[:11]:
        assert (s.task_id, s.arm) not in called_pairs

    # Verify crashed slot is quarantined as ambiguous in SQLite
    conn = ledger.get_connection(db_file)
    row = conn.execute(
        "SELECT status, error_message FROM campaign_slots WHERE campaign_id = ? AND slot_id = ?",
        (manifest.campaign_id, crashed_slot.slot_id),
    ).fetchone()
    conn.close()
    assert row["status"] == "ambiguous"
    assert row["error_message"] == "coordinator_crashed_in_flight"

    # Restart again: zero duplicate calls (all 50 slots terminal or ambiguous)
    res2 = campaign.execute_campaign_batch(
        manifest=manifest,
        db_path=db_file,
        run_callable=fake_runner,
    )
    assert res2["executed_count"] == 0
    assert res2["skipped_count"] == 50
    assert len(calls) == 39


def test_real_subprocess_kill_mid_slot_quarantines_ambiguous_and_resumes(
    tmp_path: Path,
):
    db_file = tmp_path / "subproc.db"
    manifest_file = tmp_path / "manifest.json"
    sentinel_file = tmp_path / "started_slot2.txt"
    log_file = tmp_path / "calls.log"

    manifest = _make_manifest(num_tasks=2, arms=("baseline", "icm_v3"))
    manifest.save(manifest_file)

    worker_script = textwrap.dedent(f"""
        import sys, time
        from pathlib import Path
        sys.path.insert(0, r"{Path(__file__).resolve().parents[2]}")
        from scripts import campaign

        m = campaign.CampaignManifest.load(Path(r"{manifest_file}"))
        log_p = Path(r"{log_file}")
        sentinel_p = Path(r"{sentinel_file}")

        def fake_runner(**kwargs):
            with log_p.open("a", encoding="utf-8") as f:
                f.write(kwargs["slot_id"] + "\\n")
            count = len(log_p.read_text(encoding="utf-8").splitlines())
            if count == 2:
                sentinel_p.write_text(kwargs["slot_id"], encoding="utf-8")
                time.sleep(30)
            return {{
                "execution_status": "completed",
                "verification_status": "passed",
                "cost_usd": 0.05,
                "cost_status": "usage_estimate",
            }}

        campaign.execute_campaign_batch(
            manifest=m,
            db_path=Path(r"{db_file}"),
            run_callable=fake_runner,
        )
    """)

    proc = subprocess.Popen([sys.executable, "-c", worker_script])
    deadline = time.time() + 15.0
    while not sentinel_file.exists() and time.time() < deadline:
        time.sleep(0.05)
    assert sentinel_file.exists(), "Child coordinator did not reach slot 2 in time"

    interrupted_slot_id = sentinel_file.read_text(encoding="utf-8").strip()
    proc.kill()
    proc.wait(timeout=10)

    # Resume in parent process: slot 1 skipped, slot 2 ambiguous, slots 3-4 executed
    resumed_calls = []

    def resume_runner(**kwargs):
        resumed_calls.append(kwargs["slot_id"])
        return {
            "execution_status": "completed",
            "verification_status": "passed",
            "cost_usd": 0.05,
            "cost_status": "usage_estimate",
        }

    res = campaign.execute_campaign_batch(
        manifest=manifest,
        db_path=db_file,
        run_callable=resume_runner,
    )
    assert res["skipped_count"] == 2
    assert res["executed_count"] == 2
    assert interrupted_slot_id not in resumed_calls

    conn = ledger.get_connection(db_file)
    status_row = conn.execute(
        "SELECT status FROM campaign_slots WHERE campaign_id = ? AND slot_id = ?",
        (manifest.campaign_id, interrupted_slot_id),
    ).fetchone()
    conn.close()
    assert status_row["status"] == "ambiguous"


def test_dual_coordinator_rejection_when_live_pid_holds_lock(
    tmp_path: Path, monkeypatch
):
    db_file = tmp_path / "lock.db"
    manifest = _make_manifest(num_tasks=1, arms=("baseline",))
    conn = ledger.get_connection(db_file)
    fake_live_pid = os.getpid() + 12345
    with conn:
        conn.execute(
            "INSERT INTO campaign_locks (campaign_id, pid, started_at) VALUES (?, ?, ?)",
            (manifest.campaign_id, fake_live_pid, "2026-12-23T00:00:00Z"),
        )
    conn.close()

    monkeypatch.setattr(campaign.runner, "_pid_alive", lambda pid: pid == fake_live_pid)
    called = []
    with pytest.raises(campaign.CampaignLockError):
        campaign.execute_campaign_batch(
            manifest=manifest,
            db_path=db_file,
            run_callable=lambda **kw: called.append(kw),
        )
    assert called == []


def test_plan_hash_mismatch_rejected_for_same_campaign_id(tmp_path: Path):
    db_file = tmp_path / "plan_mismatch.db"
    m1 = _make_manifest(num_tasks=2, arms=("baseline",))
    m2 = _make_manifest(num_tasks=2, arms=("icm_v3",))
    m2.campaign_id = m1.campaign_id
    m2.manifest_hash = m2.compute_manifest_hash()

    conn = ledger.get_connection(db_file)
    campaign.sync_campaign_slots(conn, m1)
    conn.close()

    with pytest.raises(ValueError, match="Plan hash mismatch"):
        campaign.execute_campaign_batch(
            manifest=m2,
            db_path=db_file,
            run_callable=lambda **kw: {"execution_status": "completed"},
        )


def test_fenced_attempt_id_prevents_stale_worker_overwrite(tmp_path: Path):
    db_file = tmp_path / "fence.db"
    manifest = _make_manifest(num_tasks=1, arms=("baseline",))
    slot = manifest.slots[0]

    conn = ledger.get_connection(db_file)
    campaign.sync_campaign_slots(conn, manifest)
    ok, _ = campaign.claim_campaign_slot(
        conn, manifest.campaign_id, slot.slot_id, "att-new"
    )
    assert ok

    # Stale worker with old attempt_id cannot overwrite
    assert (
        campaign.finalize_campaign_slot(
            conn,
            manifest.campaign_id,
            slot.slot_id,
            "att-stale",
            "failed",
            error_message="stale",
        )
        is False
    )

    # Current attempt_id succeeds
    assert (
        campaign.finalize_campaign_slot(
            conn,
            manifest.campaign_id,
            slot.slot_id,
            "att-new",
            "completed",
            run_id=7,
            cost_usd=0.12,
        )
        is True
    )

    row = conn.execute(
        "SELECT status, run_id, estimated_cost_usd FROM campaign_slots WHERE campaign_id = ? AND slot_id = ?",
        (manifest.campaign_id, slot.slot_id),
    ).fetchone()
    conn.close()
    assert row["status"] == "completed"
    assert row["run_id"] == 7
    assert row["estimated_cost_usd"] == 0.12


def test_spend_circuit_breaker_halts_at_budget_ceiling(tmp_path: Path):
    db_file = tmp_path / "budget.db"
    manifest = _make_manifest(num_tasks=10, arms=("baseline",))
    calls = []

    def fake_runner(**kwargs):
        calls.append(kwargs["slot_id"])
        return {
            "execution_status": "completed",
            "verification_status": "passed",
            "cost_usd": 1.00,
            "cost_status": "usage_estimate",
        }

    res = campaign.execute_campaign_batch(
        manifest=manifest,
        db_path=db_file,
        run_callable=fake_runner,
        budget_usd=3.00,
        slot_cap_usd=1.00,
    )
    assert len(calls) == 3
    assert res["executed_count"] == 3
    assert res["halted_reason"] == "budget_ceiling_reached"


def test_suspend_on_missing_telemetry_halts_campaign(tmp_path: Path):
    db_file = tmp_path / "missing_tel.db"
    manifest = _make_manifest(num_tasks=4, arms=("baseline",))
    calls = []

    def fake_runner(**kwargs):
        calls.append(kwargs["slot_id"])
        return {
            "execution_status": "completed",
            "verification_status": "passed",
            "cost_usd": None,
            "cost_status": "unavailable",
        }

    res = campaign.execute_campaign_batch(
        manifest=manifest,
        db_path=db_file,
        run_callable=fake_runner,
        suspend_on_missing_telemetry=True,
    )
    assert len(calls) == 1
    assert res["halted_reason"] == "missing_telemetry"


def test_extract_resolved_model_and_retry_guard_blocks_billed_retry(
    monkeypatch, tmp_path: Path
):
    # Prefers stats.models over init.model
    lines = [
        json.dumps({"type": "init", "model": "auto"}),
        json.dumps(
            {
                "type": "result",
                "stats": {"models": {"gemini-4-neon": {"total_tokens": 100}}},
            }
        ),
    ]
    assert runner._extract_resolved_model(lines) == "gemini-4-neon"
    assert (
        runner._extract_resolved_model(
            [json.dumps({"type": "init", "model": "gemini-4-helium"})]
        )
        == "gemini-4-helium"
    )
    assert runner._extract_resolved_model(["not json"]) is None

    # Retry guard must NOT retry when output_tokens or cache_read_tokens > 0 even if input_tokens == 0
    invocations = []

    def fake_invoke(**kwargs):
        invocations.append(kwargs["evidence_file"])
        return {
            "execution_status": "failed",
            "infra_error": True,
            "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 500},
            "evidence_ref": "x.ndjson",
            "evidence_hash": "abc",
            "stderr_text": "503 unavailable",
            "exclusion_reasons": ["infra_error"],
        }

    monkeypatch.setattr(runner, "_invoke_cli_phase", fake_invoke)
    runner._invoke_cli_phase_with_infra_retry(
        cmd_bin="gemini",
        prompt="hi",
        workspace_path=tmp_path,
        model="gemini-4-neon",
        timeout_seconds=30,
        evidence_file=tmp_path / "ev.ndjson",
        max_infra_retries=1,
        infra_retry_backoff_seconds=0.0,
    )
    assert len(invocations) == 1


def test_staged_two_phase_enforces_shared_total_timeout(tmp_path: Path, monkeypatch):
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    (ws_dir / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    ev_dir = tmp_path / "ev"
    ev_dir.mkdir()

    class _FakeWS:
        path = ws_dir

        def snapshot_tree_hash(self):
            return "same"

        def rollback_to_backup(self):
            return "same"

    def _make_phase(duration: float):
        return {
            "execution_status": "completed",
            "exclusion_reasons": [],
            "quota_exhausted": False,
            "infra_error": False,
            "stderr_text": "",
            "evidence_ref": "p.ndjson",
            "evidence_hash": "h",
            "stdout_lines": [],
            "cost_status": None,
            "usage": {
                "input_tokens": 100,
                "output_tokens": 10,
                "thinking_tokens": None,
                "cache_read_tokens": 0,
                "total_tokens": 110,
            },
            "tool_metrics": {
                "tool_calls_count": 0,
                "tool_errors_count": 0,
                "max_consecutive_tool_streak": 0,
                "loop_detected": False,
                "events": [],
            },
            "cache_diagnostics": {
                "llm_calls_count": 1,
                "peak_context_tokens": 100,
                "avg_fresh_input_per_call": None,
                "cache_bust_count": None,
                "tools_per_llm_call": 0.0,
            },
            "initial_context_tokens": 100,
            "turn2_fresh_inputs": [],
            "duration_seconds": duration,
            "num_turns": 1,
            "acus_consumed": None,
            "resolved_model": "gemini-4-neon",
        }

    # Case A: Phase 1 uses 120s of a 300s total budget -> Phase 2 gets <= 180s
    p2_timeouts = []
    monkeypatch.setattr(
        runner, "_invoke_cli_phase_with_infra_retry", lambda **kw: _make_phase(120.0)
    )

    def _fake_p2(**kw):
        p2_timeouts.append(kw["timeout_seconds"])
        return _make_phase(50.0)

    monkeypatch.setattr(runner, "_invoke_cli_phase", _fake_p2)
    res_a = runner._run_staged_two_phase(
        task_id="BENCH-T",
        arm="icm_staged",
        run_index=1,
        model="gemini-4-neon",
        cmd_bin="gemini",
        timeout_seconds=300,
        workspace=_FakeWS(),
        snapshot_dir=ws_dir,
        pre_hash="same",
        instructions_text="do work",
        evidence_dir=ev_dir,
        safe_model="gemini-4-neon",
        start_epoch=1000.0,
    )
    assert len(p2_timeouts) == 1
    assert 175 <= p2_timeouts[0] <= 180
    assert res_a["execution_status"] == "completed"

    # Case B: Phase 1 exhausts total timeout -> Phase 2 must NOT run
    p2_timeouts.clear()
    monkeypatch.setattr(
        runner, "_invoke_cli_phase_with_infra_retry", lambda **kw: _make_phase(300.0)
    )
    res_b = runner._run_staged_two_phase(
        task_id="BENCH-T",
        arm="icm_staged",
        run_index=2,
        model="gemini-4-neon",
        cmd_bin="gemini",
        timeout_seconds=300,
        workspace=_FakeWS(),
        snapshot_dir=ws_dir,
        pre_hash="same",
        instructions_text="do work",
        evidence_dir=ev_dir,
        safe_model="gemini-4-neon",
        start_epoch=2000.0,
    )
    assert p2_timeouts == []
    assert res_b["execution_status"] == "timed_out"
    assert "phase1_exhausted_total_timeout" in res_b["exclusion_reasons"]


def test_parallel_workers_preserve_within_task_order_and_budget_ceiling(tmp_path: Path):
    import threading

    db_file = tmp_path / "parallel.db"
    manifest = _make_manifest(num_tasks=4, arms=("baseline", "icm_v3", "icm_staged"))
    assert len(manifest.slots) == 12

    lock = threading.Lock()
    active_by_task = {}
    task_history = {}
    overlap_detected = False

    def fake_runner(**kwargs):
        nonlocal overlap_detected
        tid = kwargs["task_id"]
        arm = kwargs["arm"]
        with lock:
            if active_by_task.get(tid, 0) > 0:
                overlap_detected = True
            active_by_task[tid] = active_by_task.get(tid, 0) + 1
            task_history.setdefault(tid, []).append(arm)
        try:
            time.sleep(0.05)
            return {
                "execution_status": "completed",
                "verification_status": "passed",
                "cost_usd": 1.00,
                "cost_status": "usage_estimate",
            }
        finally:
            with lock:
                active_by_task[tid] -= 1

    res = campaign.execute_campaign_batch(
        manifest=manifest,
        db_path=db_file,
        run_callable=fake_runner,
        budget_usd=6.00,
        slot_cap_usd=1.00,
        workers=3,
    )
    assert overlap_detected is False
    assert res["executed_count"] <= 6
    assert res["halted_reason"] == "budget_ceiling_reached"

    # Verify strict ascending planned_order within each task_id
    for tid, observed_arms in task_history.items():
        expected = [
            s.arm
            for s in sorted(manifest.slots, key=lambda x: x.planned_order)
            if s.task_id == tid
        ][: len(observed_arms)]
        assert observed_arms == expected
    # Verify returned results are sorted by planned_order
    orders = [r["planned_order"] for r in res["results"]]
    assert orders == sorted(orders)
