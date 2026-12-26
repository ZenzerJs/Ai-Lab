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


def _make_manifest(num_tasks: int = 25, arms=("baseline", "icm_v3"), model: str = "gemini-4-neon"):
    tasks = [f"TASK-{i:03d}" for i in range(1, num_tasks + 1)]
    return campaign.plan_campaign(
        tasks=tasks,
        arms=list(arms),
        repetitions=1,
        random_seed=42,
        cache_conditions=["cold"],
        model=model,
    )


def test_50_slot_campaign_recovery_skips_completed_and_quarantines_ambiguous(tmp_path: Path):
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
        ok, _ = campaign.claim_campaign_slot(conn, manifest.campaign_id, s.slot_id, f"att-pre-{s.slot_id}")
        assert ok
        assert campaign.finalize_campaign_slot(
            conn, manifest.campaign_id, s.slot_id, f"att-pre-{s.slot_id}", "completed", cost_usd=0.10
        )

    crashed_slot = ordered[10]
    ok, _ = campaign.claim_campaign_slot(conn, manifest.campaign_id, crashed_slot.slot_id, "att-crashed")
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


def test_real_subprocess_kill_mid_slot_quarantines_ambiguous_and_resumes(tmp_path: Path):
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


def test_dual_coordinator_rejection_when_live_pid_holds_lock(tmp_path: Path, monkeypatch):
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
    ok, _ = campaign.claim_campaign_slot(conn, manifest.campaign_id, slot.slot_id, "att-new")
    assert ok

    # Stale worker with old attempt_id cannot overwrite
    assert campaign.finalize_campaign_slot(
        conn, manifest.campaign_id, slot.slot_id, "att-stale", "failed", error_message="stale"
    ) is False

    # Current attempt_id succeeds
    assert campaign.finalize_campaign_slot(
        conn, manifest.campaign_id, slot.slot_id, "att-new", "completed", run_id=7, cost_usd=0.12
    ) is True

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


def test_extract_resolved_model_and_retry_guard_blocks_billed_retry(monkeypatch, tmp_path: Path):
    # Prefers stats.models over init.model
    lines = [
        json.dumps({"type": "init", "model": "auto"}),
        json.dumps({"type": "result", "stats": {"models": {"gemini-4-neon": {"total_tokens": 100}}}}),
    ]
    assert runner._extract_resolved_model(lines) == "gemini-4-neon"
    assert runner._extract_resolved_model([json.dumps({"type": "init", "model": "gemini-4-helium"})]) == "gemini-4-helium"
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
            "usage": {"input_tokens": 100, "output_tokens": 10, "thinking_tokens": None, "cache_read_tokens": 0, "total_tokens": 110},
            "tool_metrics": {"tool_calls_count": 0, "tool_errors_count": 0, "max_consecutive_tool_streak": 0, "loop_detected": False, "events": []},
            "cache_diagnostics": {"llm_calls_count": 1, "peak_context_tokens": 100, "avg_fresh_input_per_call": None, "cache_bust_count": None, "tools_per_llm_call": 0.0},
            "initial_context_tokens": 100,
            "turn2_fresh_inputs": [],
            "duration_seconds": duration,
            "num_turns": 1,
            "acus_consumed": None,
            "resolved_model": "gemini-4-neon",
        }

    # Case A: Phase 1 uses 120s of a 300s total budget -> Phase 2 gets <= 180s
    p2_timeouts = []
    monkeypatch.setattr(runner, "_invoke_cli_phase_with_infra_retry", lambda **kw: _make_phase(120.0))

    def _fake_p2(**kw):
        p2_timeouts.append(kw["timeout_seconds"])
        return _make_phase(50.0)

    monkeypatch.setattr(runner, "_invoke_cli_phase", _fake_p2)
    res_a = runner._run_staged_two_phase(
        task_id="BENCH-T", arm="icm_staged", run_index=1, model="gemini-4-neon",
        cmd_bin="gemini", timeout_seconds=300, workspace=_FakeWS(),
        snapshot_dir=ws_dir, pre_hash="same", instructions_text="do work",
        evidence_dir=ev_dir, safe_model="gemini-4-neon", start_epoch=1000.0,
    )
    assert len(p2_timeouts) == 1
    assert 175 <= p2_timeouts[0] <= 180
    assert res_a["execution_status"] == "completed"

    # Case B: Phase 1 exhausts total timeout -> Phase 2 must NOT run
    p2_timeouts.clear()
    monkeypatch.setattr(runner, "_invoke_cli_phase_with_infra_retry", lambda **kw: _make_phase(300.0))
    res_b = runner._run_staged_two_phase(
        task_id="BENCH-T", arm="icm_staged", run_index=2, model="gemini-4-neon",
        cmd_bin="gemini", timeout_seconds=300, workspace=_FakeWS(),
        snapshot_dir=ws_dir, pre_hash="same", instructions_text="do work",
        evidence_dir=ev_dir, safe_model="gemini-4-neon", start_epoch=2000.0,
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


@pytest.mark.parametrize("status", ["failed", "timed_out", "interrupted", "ambiguous", "completed"])
def test_unknown_terminal_spend_retains_reservation_across_resume(tmp_path: Path, status: str):
    db_file = tmp_path / "unknown.db"
    manifest = _make_manifest(num_tasks=4, arms=("baseline",))
    calls = []

    def fake_runner(**kwargs):
        calls.append(kwargs["slot_id"])
        return {"execution_status": status, "cost_status": "unavailable", "cost_usd": None}

    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, budget_usd=2, slot_cap_usd=1,
    )
    assert res["halted_reason"] == "budget_ceiling_reached"
    assert len(calls) == 2
    assert all(not outcome["cost_complete"] for outcome in res["results"])

    # Lowering the new-slot cap cannot retrospectively erase old reservations.
    resumed = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, budget_usd=2, slot_cap_usd=0.1,
    )
    assert resumed["halted_reason"] == "budget_ceiling_reached"
    assert resumed["executed_count"] == 0
    assert len(calls) == 2

    conn = ledger.get_connection(db_file)
    rows = conn.execute(
        "SELECT estimated_cost_usd, cost_complete, reserved_cost_usd FROM campaign_slots "
        "WHERE status <> 'pending'"
    ).fetchall()
    conn.close()
    assert [tuple(row) for row in rows] == [(None, 0, 1.0), (None, 0, 1.0)]


@pytest.mark.parametrize(
    "result",
    [
        {"execution_status": "timed_out", "cost_usd": None, "cost_status": "unavailable"},
        {"execution_status": "failed", "cost_usd": None, "cost_status": None},
        {"execution_status": "interrupted", "cost_usd": 0.01, "cost_status": "incomplete"},
        {"execution_status": "completed", "cost_usd": 0.02, "cost_status": "unknown"},
        {"execution_status": "completed", "cost_usd": 0.03, "cost_status": None},
        {
            "execution_status": "completed", "cost_usd": 0.05, "cost_status": "usage_estimate",
            "exclusion_reasons": ["partial_telemetry"],
        },
        {
            "execution_status": "failed", "cost_usd": 0.06, "cost_status": "usage_estimate",
            "usage": {"input_tokens": None, "output_tokens": 0},
        },
        {"execution_status": "pending", "cost_usd": 0.0, "cost_status": "usage_estimate"},
        {"execution_status": "completed", "cost_usd": -1.0, "cost_status": "usage_estimate"},
        {"execution_status": "completed", "cost_usd": float("nan"), "cost_status": "usage_estimate"},
        {"execution_status": "completed", "cost_usd": float("inf"), "cost_status": "usage_estimate"},
    ],
)
def test_suspend_stops_on_any_unknown_spend_and_stays_stopped_on_resume(tmp_path: Path, result):
    db_file = tmp_path / "suspend.db"
    manifest = _make_manifest(num_tasks=3, arms=("baseline",))
    calls = []

    def fake_runner(**kwargs):
        calls.append(kwargs["slot_id"])
        return result

    first = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, suspend_on_missing_telemetry=True,
    )
    assert first["halted_reason"] == "missing_telemetry"
    assert len(calls) == 1
    resumed = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, suspend_on_missing_telemetry=True,
    )
    assert resumed["halted_reason"] == "missing_telemetry"
    assert resumed["executed_count"] == 0
    assert len(calls) == 1


@pytest.mark.parametrize("exc", [RuntimeError("transport failed"), subprocess.TimeoutExpired("fake", 1)])
def test_exceptions_also_suspend_and_reserve(tmp_path: Path, exc: Exception):
    db_file = tmp_path / "exception.db"
    manifest = _make_manifest(num_tasks=3, arms=("baseline",))
    calls = []

    def fake_runner(**kwargs):
        calls.append(kwargs["slot_id"])
        raise exc

    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, suspend_on_missing_telemetry=True,
    )
    assert res["halted_reason"] == "missing_telemetry"
    assert len(calls) == 1
    assert not res["results"][0]["cost_complete"]
    resumed = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, budget_usd=0.5, slot_cap_usd=0.5,
    )
    assert resumed["executed_count"] == 0
    assert resumed["halted_reason"] == "budget_ceiling_reached"


@pytest.mark.parametrize("partial_cost", [0.1, 1.5])
def test_partial_positive_spend_is_lower_bound_not_released_reservation(tmp_path: Path, partial_cost: float):
    db_file = tmp_path / "partial.db"
    manifest = _make_manifest(num_tasks=3, arms=("baseline",))

    def fake_runner(**kwargs):
        return {"execution_status": "timed_out", "cost_usd": partial_cost, "cost_status": "incomplete"}

    # The next claim would cost 1.0 plus max(partial observation, cap).
    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner,
        budget_usd=max(partial_cost, 1) + 0.9, slot_cap_usd=1,
    )
    assert res["executed_count"] == 1
    assert res["halted_reason"] == "budget_ceiling_reached"
    conn = ledger.get_connection(db_file)
    row = conn.execute(
        "SELECT estimated_cost_usd, cost_complete, reserved_cost_usd FROM campaign_slots "
        "WHERE status = 'timed_out'"
    ).fetchone()
    conn.close()
    assert tuple(row) == (partial_cost, 0, 1.0)


def test_known_estimates_release_reservations_in_parallel(tmp_path: Path):
    db_file = tmp_path / "parallel_known.db"
    manifest = _make_manifest(num_tasks=6, arms=("baseline",))

    def fake_runner(**kwargs):
        return {"execution_status": "completed", "cost_usd": 0.1, "cost_status": "usage_estimate"}

    # A four-worker pool can reserve at most two simultaneous one-dollar slots.
    # The next claims wait until those slots release their unused reservations.
    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, max_workers=4,
        budget_usd=2, slot_cap_usd=1, suspend_on_missing_telemetry=True,
    )
    assert res["executed_count"] == 6
    assert res["halted_reason"] is None
    assert all(o["cost_complete"] for o in res["results"])


def test_parallel_unknown_spend_drains_in_flight_without_new_claims(tmp_path: Path):
    db_file = tmp_path / "parallel_unknown.db"
    manifest = _make_manifest(num_tasks=6, arms=("baseline",))

    def fake_runner(**kwargs):
        return {"execution_status": "timed_out", "cost_usd": None, "cost_status": "unavailable"}

    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, max_workers=2,
        budget_usd=6, slot_cap_usd=1, suspend_on_missing_telemetry=True,
    )
    assert res["executed_count"] == 2
    assert res["halted_reason"] == "missing_telemetry"
    conn = ledger.get_connection(db_file)
    rows = conn.execute("SELECT status, COUNT(*) FROM campaign_slots GROUP BY status").fetchall()
    conn.close()
    assert {row[0]: row[1] for row in rows} == {"pending": 4, "timed_out": 2}


def test_crash_quarantine_suspends_resume_and_fences_old_attempt(tmp_path: Path):
    db_file = tmp_path / "crash_suspend.db"
    manifest = _make_manifest(num_tasks=3, arms=("baseline",))
    first_slot = sorted(manifest.slots, key=lambda slot: slot.planned_order)[0]
    conn = ledger.get_connection(db_file)
    campaign.sync_campaign_slots(conn, manifest)
    claimed, _ = campaign.claim_campaign_slot(
        conn, manifest.campaign_id, first_slot.slot_id, "old-attempt", slot_cap_usd=0.9,
    )
    assert claimed
    conn.close()

    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=lambda **kwargs: pytest.fail("unexpected provider call"),
        suspend_on_missing_telemetry=True, slot_cap_usd=0.1,
    )
    assert res["executed_count"] == 0
    assert res["halted_reason"] == "missing_telemetry"
    conn = ledger.get_connection(db_file)
    assert campaign.finalize_campaign_slot(
        conn, manifest.campaign_id, first_slot.slot_id, "old-attempt", "completed",
        cost_usd=0, cost_complete=True,
    ) is False
    row = conn.execute(
        "SELECT status, estimated_cost_usd, cost_complete, reserved_cost_usd FROM campaign_slots WHERE slot_id = ?",
        (first_slot.slot_id,),
    ).fetchone()
    conn.close()
    assert tuple(row) == ("ambiguous", None, 0, 0.9)


def test_same_process_cannot_acquire_duplicate_coordinator_lock(tmp_path: Path):
    manifest = _make_manifest(num_tasks=1, arms=("baseline",))
    conn = ledger.get_connection(tmp_path / "same_pid.db")
    campaign.acquire_campaign_lock(conn, manifest.campaign_id)
    with pytest.raises(campaign.CampaignLockError):
        campaign.acquire_campaign_lock(conn, manifest.campaign_id)
    campaign.release_campaign_lock(conn, manifest.campaign_id)
    conn.close()


def test_old_slots_schema_migrates_and_does_not_assume_old_spend_complete(tmp_path: Path):
    db_file = tmp_path / "legacy.db"
    manifest = _make_manifest(num_tasks=4, arms=("baseline",))
    slots = sorted(manifest.slots, key=lambda slot: slot.planned_order)
    conn = ledger.get_connection(db_file)
    campaign.sync_campaign_slots(conn, manifest)
    # Recreate the pre-fix table schema, where only an estimate was recorded.
    with conn:
        conn.execute("ALTER TABLE campaign_slots DROP COLUMN cost_complete")
        conn.execute("ALTER TABLE campaign_slots DROP COLUMN reserved_cost_usd")
        for slot, cost_status, cost in [
            (slots[0], "usage_estimate", 0.1),
            (slots[1], "incomplete", 0.3),
        ]:
            run_id = ledger.record_run(
                task_id=slot.task_id, arm=slot.arm, model=slot.model, run_index=slot.repetition_index,
                timestamp="2026-12-25T00:00:00Z", input_tokens=50, output_tokens=10,
                thinking_tokens=0, cache_read_tokens=0, num_turns=1, duration_seconds=1.0, source_kind="live", evidence_status="verified",
                cost_status=cost_status, cost_usd=cost, manifest_id=manifest.campaign_id, conn=conn,
            )
            conn.execute(
                "UPDATE campaign_slots SET status = 'completed', run_id = ?, estimated_cost_usd = ? "
                "WHERE slot_id = ?",
                (run_id, cost, slot.slot_id),
            )
        conn.execute(
            "UPDATE campaign_slots SET status = 'failed', estimated_cost_usd = 0.01 WHERE slot_id = ?",
            (slots[2].slot_id,),
        )
    conn.close()

    # Opening/upgrading preserves raw cost fields. Unknown legacy reservations
    # use the current cap and persist for future lower-cap resumes.
    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=lambda **kwargs: pytest.fail("unexpected provider call"),
        suspend_on_missing_telemetry=True, slot_cap_usd=0.7,
    )
    assert res["halted_reason"] == "missing_telemetry"
    conn = ledger.get_connection(db_file)
    rows = conn.execute(
        "SELECT estimated_cost_usd, cost_complete, reserved_cost_usd FROM campaign_slots ORDER BY planned_order"
    ).fetchall()
    conn.close()
    assert [tuple(row) for row in rows] == [(0.1, 1, 0.7), (0.3, 0, 0.7), (0.01, 0, 0.7), (None, None, None)]
    resumed = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=lambda **kwargs: pytest.fail("unexpected provider call"),
        budget_usd=1.5, slot_cap_usd=0.1,
    )
    assert resumed["halted_reason"] == "budget_ceiling_reached"
    assert resumed["executed_count"] == 0


@pytest.mark.parametrize(
    ("budget", "cap"),
    [(float("nan"), 1), (float("inf"), 1), (-1, 1), (1, float("nan")), (1, float("inf")), (1, 0), (1, -1)],
)
def test_spend_limits_reject_invalid_numbers_before_calls(tmp_path: Path, budget, cap):
    manifest = _make_manifest(num_tasks=1, arms=("baseline",))
    with pytest.raises(ValueError, match="must be finite"):
        campaign.execute_campaign_batch(
            manifest, db_path=tmp_path / "invalid.db",
            run_callable=lambda **kwargs: pytest.fail("unexpected provider call"),
            budget_usd=budget, slot_cap_usd=cap,
        )


def test_spend_guard_requires_persistent_db_for_injected_runner():
    manifest = _make_manifest(num_tasks=1, arms=("baseline",))
    with pytest.raises(ValueError, match="persistent campaign database"):
        campaign.execute_campaign_batch(
            manifest, run_callable=lambda **kwargs: pytest.fail("unexpected provider call"), budget_usd=1,
        )


def test_resume_restores_live_metadata_even_after_budget_halt(tmp_path: Path):
    db_file = tmp_path / "resume_metadata.db"
    manifest = _make_manifest(num_tasks=3, arms=("baseline",))
    ordered = sorted(manifest.slots, key=lambda slot: slot.planned_order)
    source = tmp_path / "event.ndjson"
    source.write_text('{"type":"run_complete"}\n', encoding="utf-8")
    import hashlib
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    conn = ledger.get_connection(db_file)
    campaign.sync_campaign_slots(conn, manifest)
    # The later completed slot must still be restored even if the earlier
    # pending slot is blocked at budget zero.
    slot = ordered[2]
    assert campaign.claim_campaign_slot(conn, manifest.campaign_id, slot.slot_id, "att-prior")[0]
    notes = json.dumps({
        "slot_id": slot.slot_id, "attempt_id": "att-prior", "campaign_id": manifest.campaign_id,
        "planned_order": slot.planned_order, "observed_cache_condition": "warm",
        "quality_scores": {"structure": 3},
    })
    run_id = ledger.record_run(
        task_id=slot.task_id, arm=slot.arm, model=slot.model, run_index=slot.repetition_index,
        timestamp="2026-12-25T00:00:00Z", input_tokens=12, output_tokens=3,
        cache_read_tokens=4, thinking_tokens=2, total_tokens=21, duration_seconds=9.5,
        num_turns=3, source_kind="live", evidence_status="verified", verification_status="passed",
        cost_status="usage_estimate", cost_usd=0.2, evidence_ref=str(source), evidence_hash=digest,
        manifest_id=manifest.campaign_id, notes=notes, exclusion_reasons=["prior_note"], conn=conn,
    )
    assert campaign.finalize_campaign_slot(
        conn, manifest.campaign_id, slot.slot_id, "att-prior", "completed",
        run_id=run_id, cost_usd=0.2, cost_complete=True,
    )
    conn.close()
    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=lambda **kwargs: pytest.fail("unexpected call"),
        budget_usd=0,
    )
    assert res["halted_reason"] == "budget_ceiling_reached"
    assert res["executed_count"] == 0
    restored = next(item for item in res["manifest"].slots if item.slot_id == slot.slot_id)
    assert res["manifest"].verify_integrity()
    assert restored.status == "completed"
    assert restored.verification_status == "passed"
    assert restored.run_id == run_id
    assert restored.source_kind == "live"
    assert restored.evidence_status == "verified"
    assert restored.evidence_ref == str(source)
    assert restored.evidence_hash == digest
    assert restored.notes == notes
    assert restored.quality_scores == {"structure": 3}
    assert restored.observed_cache_condition == "warm"
    assert restored.cost_usd == 0.2
    assert restored.cost_status == "usage_estimate"
    assert restored.exclusion_reasons == ["prior_note"]
    assert (restored.input_tokens, restored.output_tokens, restored.cache_read_tokens, restored.thinking_tokens,
            restored.total_tokens, restored.duration_seconds, restored.num_turns) == (12, 3, 4, 2, 21, 9.5, 3)


def test_link_cannot_reattribute_run_from_different_attempt(tmp_path: Path):
    db_file = tmp_path / "wrong_link.db"
    manifest = _make_manifest(num_tasks=2, arms=("baseline",))
    slot = sorted(manifest.slots, key=lambda s: s.planned_order)[0]
    original_notes = json.dumps({"slot_id": "different-slot", "attempt_id": "different-attempt"})
    conn = ledger.get_connection(db_file)
    foreign_id = ledger.record_run(
        task_id=slot.task_id, arm=slot.arm, model=slot.model, run_index=slot.repetition_index,
        timestamp="2026-12-25T00:00:00Z", input_tokens=10, output_tokens=1,
        cache_read_tokens=0, thinking_tokens=0, cost_usd=0.01, cost_status="usage_estimate",
        source_kind="live", evidence_status="verified", verification_status="passed",
        notes=original_notes, conn=conn,
    )
    conn.close()

    def fake_runner(**kwargs):
        return {"execution_status": "completed", "verification_status": "passed",
                "cost_status": "usage_estimate", "cost_usd": 0.01, "run_id": foreign_id}

    res = campaign.execute_campaign_batch(
        manifest, db_path=db_file, run_callable=fake_runner, suspend_on_missing_telemetry=True,
    )
    assert res["halted_reason"] == "missing_telemetry"
    assert res["results"][0]["run_id"] is None
    assert not res["results"][0]["cost_complete"]
    observed = next(item for item in res["manifest"].slots if item.slot_id == slot.slot_id)
    assert observed.source_kind == "unknown"
    assert observed.verification_status is None
    conn = ledger.get_connection(db_file)
    row = conn.execute("SELECT notes, manifest_id FROM runs WHERE id = ?", (foreign_id,)).fetchone()
    conn.close()
    assert tuple(row) == (original_notes, None)


@pytest.mark.parametrize(
    ("retry_meta", "should_stop"),
    [
        ([{"attempt": 1, "stderr_excerpt": "network"}], True),
        ([{"attempt": 1, "retry_basis": "local_exec_failure"}], False),
        ([{"attempt": 1, "retry_basis": "zero_usage"}], True),
    ],
)
def test_previous_retry_needs_positive_local_failure_marker(tmp_path: Path, retry_meta, should_stop):
    manifest = _make_manifest(num_tasks=2, arms=("baseline",))

    def fake_runner(**kwargs):
        return {"execution_status": "completed", "cost_usd": 0.1, "cost_status": "usage_estimate",
                "infra_retry_attempts": retry_meta}

    res = campaign.execute_campaign_batch(
        manifest, db_path=tmp_path / "retry.db", run_callable=fake_runner, suspend_on_missing_telemetry=True,
    )
    if should_stop:
        assert res["halted_reason"] == "missing_telemetry"
        assert res["executed_count"] == 1
    else:
        assert res["halted_reason"] is None
        assert res["executed_count"] == 2


@pytest.mark.parametrize(
    ("missing", "should_stop"),
    [("cache_read_tokens", True), ("thinking_tokens", True), (None, False)],
)
def test_gemini_explicit_priced_counters_required_for_spend_complete(tmp_path: Path, missing, should_stop):
    manifest = _make_manifest(num_tasks=2, arms=("baseline",))
    usage = {"input_tokens": 12, "output_tokens": 3, "cache_read_tokens": 0, "thinking_tokens": 0}
    if missing is not None:
        usage[missing] = None

    res = campaign.execute_campaign_batch(
        manifest, db_path=tmp_path / "gemini_partial.db", cli_cmd="gemini",
        run_callable=lambda **kwargs: {
            "execution_status": "completed", "cost_usd": 0.1, "cost_status": "usage_estimate", "usage": usage,
        },
        suspend_on_missing_telemetry=True,
    )
    assert res["executed_count"] == (1 if should_stop else 2)
    assert res["halted_reason"] == ("missing_telemetry" if should_stop else None)


def test_real_runner_db_open_failure_does_not_dispatch(tmp_path: Path, monkeypatch):
    import sqlite3
    manifest = _make_manifest(num_tasks=1, arms=("baseline",))

    def fail_open(*args, **kwargs):
        raise sqlite3.OperationalError("database unavailable")

    monkeypatch.setattr(campaign.ledger, "get_connection", fail_open)
    monkeypatch.setattr(campaign.runner, "run_benchmark_live", lambda **kwargs: pytest.fail("untracked call"))
    with pytest.raises(sqlite3.OperationalError, match="database unavailable"):
        campaign.execute_campaign_batch(manifest, db_path=tmp_path / "unavailable.db")
