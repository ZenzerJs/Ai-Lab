"""Offline fault injection for durable campaign spend reservations."""

import subprocess

import pytest

from scripts import campaign, ledger


def manifest(n=4):
    return campaign.plan_campaign(
        tasks=[f"TASK-{i:03d}" for i in range(n)],
        arms=["baseline"],
        repetitions=1,
        random_seed=1,
        cache_conditions=["cold"],
    )


@pytest.mark.parametrize(
    "outcome",
    ["timeout", "exception", "failed", "partial", "complete_missing", "unknown_status"],
)
def test_unpriced_terminal_retains_budget_reservation(tmp_path, outcome):
    plan = manifest()
    db = tmp_path / "test.db"
    calls = []

    def runner(**kwargs):
        calls.append(kwargs)
        if outcome == "timeout":
            raise subprocess.TimeoutExpired("offline", 1)
        if outcome == "exception":
            raise RuntimeError("offline")
        if outcome == "failed":
            return {"execution_status": "failed", "cost_usd": None}
        if outcome == "partial":
            return {
                "execution_status": "failed",
                "cost_status": "incomplete",
                "cost_usd": 0.1,
            }
        if outcome == "unknown_status":
            return {
                "execution_status": "completed",
                "cost_status": None,
                "cost_usd": 0.1,
            }
        return {"execution_status": "completed", "cost_usd": None}

    result = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=runner,
        budget_usd=1,
        slot_cap_usd=1,
    )
    assert result["halted_reason"] == "budget_ceiling_reached"
    assert len(calls) == result["executed_count"] == 1
    # Lowering a reservation after a restart cannot free already-risked spend.
    resumed = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=runner,
        budget_usd=1,
        slot_cap_usd=0.1,
    )
    assert resumed["halted_reason"] == "budget_ceiling_reached"
    assert len(calls) == 1 and resumed["executed_count"] == 0


@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("kind", ["timeout", "exception", "partial"])
def test_missing_telemetry_suspends_all_outcomes_and_resumes(tmp_path, workers, kind):
    plan = manifest()
    calls = []
    db = tmp_path / "test.db"

    def runner(**kwargs):
        calls.append(kwargs)
        if kind == "timeout":
            raise subprocess.TimeoutExpired("offline", 1)
        if kind == "exception":
            raise RuntimeError("offline")
        return {
            "execution_status": "failed",
            "cost_status": "incomplete",
            "cost_usd": 0.1,
        }

    result = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=runner,
        max_workers=workers,
        suspend_on_missing_telemetry=True,
    )
    assert result["halted_reason"] == "missing_telemetry"
    assert len(calls) == workers
    resumed = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=runner,
        max_workers=workers,
        suspend_on_missing_telemetry=True,
    )
    assert resumed["halted_reason"] == "missing_telemetry"
    assert resumed["executed_count"] == 0 and len(calls) == workers


def test_complete_failed_attempt_settles_at_known_estimate(tmp_path):
    plan = manifest(2)
    result = campaign.execute_campaign_batch(
        plan,
        db_path=tmp_path / "test.db",
        run_callable=lambda **kw: {
            "execution_status": "failed",
            "cost_status": "usage_estimate",
            "cost_usd": 0.1,
        },
        budget_usd=1.1,
        slot_cap_usd=1,
        suspend_on_missing_telemetry=True,
    )
    assert result["executed_count"] == 2 and result["halted_reason"] is None


@pytest.mark.parametrize(
    "budget,cap",
    [(float("nan"), 1), (float("inf"), 1), (-1, 1), (1, 0), (1, float("inf"))],
)
def test_invalid_spend_limits_fail_before_dispatch(tmp_path, budget, cap):
    def runner(**kwargs):
        pytest.fail("invalid limit dispatched")

    with pytest.raises(ValueError, match="budget_usd|slot_cap_usd"):
        campaign.execute_campaign_batch(
            manifest(),
            db_path=tmp_path / "test.db",
            run_callable=runner,
            budget_usd=budget,
            slot_cap_usd=cap,
        )


def test_budget_requires_bookkeeping_even_with_injected_runner():
    def runner(**kwargs):
        pytest.fail("dispatched without bookkeeping")

    with pytest.raises(ValueError, match="db_path"):
        campaign.execute_campaign_batch(manifest(), run_callable=runner, budget_usd=1)


def test_same_pid_second_coordinator_is_rejected(tmp_path):
    plan = manifest(1)
    conn = ledger.get_connection(tmp_path / "test.db")
    try:
        campaign.acquire_campaign_lock(conn, plan.campaign_id)
        with pytest.raises(campaign.CampaignLockError):
            campaign.acquire_campaign_lock(conn, plan.campaign_id)
    finally:
        conn.close()


def test_duplicate_finalize_cannot_overwrite_terminal_spend(tmp_path):
    plan = manifest(1)
    conn = ledger.get_connection(tmp_path / "test.db")
    try:
        campaign.sync_campaign_slots(conn, plan)
        slot = plan.slots[0]
        assert campaign.claim_campaign_slot(conn, plan.campaign_id, slot.slot_id, "a")[
            0
        ]
        assert campaign.finalize_campaign_slot(
            conn, plan.campaign_id, slot.slot_id, "a", "timed_out"
        )
        assert not campaign.finalize_campaign_slot(
            conn, plan.campaign_id, slot.slot_id, "a", "completed", cost_usd=0
        )
    finally:
        conn.close()


def test_crashed_claim_retains_original_reservation(tmp_path):
    plan = manifest(2)
    db = tmp_path / "test.db"
    conn = ledger.get_connection(db)
    try:
        campaign.sync_campaign_slots(conn, plan)
        slot = sorted(plan.slots, key=lambda slot: slot.planned_order)[0]
        assert campaign.claim_campaign_slot(
            conn, plan.campaign_id, slot.slot_id, "old", slot_cap_usd=1
        )[0]
    finally:
        conn.close()
    result = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=lambda **kw: pytest.fail("reservation was freed"),
        budget_usd=1,
        slot_cap_usd=0.1,
    )
    assert result["halted_reason"] == "budget_ceiling_reached"
    conn = ledger.get_connection(db)
    try:
        row = conn.execute(
            "SELECT status, reserved_cost_usd, cost_complete FROM campaign_slots WHERE slot_id=?",
            (slot.slot_id,),
        ).fetchone()
        assert tuple(row) == ("ambiguous", 1, 0)
    finally:
        conn.close()


def test_additive_legacy_schema_upgrade_preserves_rows_without_inventing_cost(tmp_path):
    plan = manifest(2)
    db = tmp_path / "legacy.db"
    conn = ledger.get_connection(db)
    try:
        campaign.sync_campaign_slots(conn, plan)
        slot = sorted(plan.slots, key=lambda slot: slot.planned_order)[0]
        assert campaign.claim_campaign_slot(
            conn, plan.campaign_id, slot.slot_id, "legacy"
        )[0]
        assert campaign.finalize_campaign_slot(
            conn, plan.campaign_id, slot.slot_id, "legacy", "completed", cost_usd=0.1
        )
        with conn:
            conn.execute("ALTER TABLE campaign_slots DROP COLUMN cost_complete")
            conn.execute("ALTER TABLE campaign_slots DROP COLUMN reserved_cost_usd")
    finally:
        conn.close()
    conn = ledger.get_connection(db)
    try:
        row = conn.execute(
            "SELECT estimated_cost_usd, reserved_cost_usd, cost_complete FROM campaign_slots WHERE slot_id=?",
            (slot.slot_id,),
        ).fetchone()
        assert tuple(row) == (0.1, None, None)
    finally:
        conn.close()
    result = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=lambda **kw: pytest.fail("legacy completeness inferred"),
        suspend_on_missing_telemetry=True,
    )
    assert result["halted_reason"] == "missing_telemetry"


@pytest.mark.parametrize(
    "extra",
    [
        {"infra_retry_attempts": [{"attempt": 1}]},
        {"exclusion_reasons": ["partial_telemetry"]},
        {"requested_model": "m1", "resolved_model": "m2"},
        {"usage": {"input_tokens": 10, "output_tokens": None}},
    ],
)
def test_numeric_price_with_incomplete_evidence_does_not_settle(tmp_path, extra):
    result = campaign.execute_campaign_batch(
        manifest(2),
        db_path=tmp_path / "test.db",
        run_callable=lambda **kw: {
            "execution_status": "completed",
            "cost_status": "usage_estimate",
            "cost_usd": 0.1,
            **extra,
        },
        suspend_on_missing_telemetry=True,
    )
    assert (
        result["executed_count"] == 1 and result["halted_reason"] == "missing_telemetry"
    )


def test_gemini_cost_requires_explicit_priced_counters(tmp_path):
    result = campaign.execute_campaign_batch(
        manifest(2),
        db_path=tmp_path / "test.db",
        cli_cmd="gemini",
        run_callable=lambda **kw: {
            "execution_status": "completed",
            "cost_status": "usage_estimate",
            "cost_usd": 0.1,
            "usage": {"input_tokens": 10, "output_tokens": 5},
        },
        suspend_on_missing_telemetry=True,
    )
    assert (
        result["executed_count"] == 1 and result["halted_reason"] == "missing_telemetry"
    )


def test_malformed_nonterminal_outcome_cannot_requeue_slot(tmp_path):
    result = campaign.execute_campaign_batch(
        manifest(2),
        db_path=tmp_path / "test.db",
        run_callable=lambda **kw: {
            "execution_status": "pending",
            "cost_usd": 0,
            "cost_status": "usage_estimate",
        },
        suspend_on_missing_telemetry=True,
    )
    assert (
        result["executed_count"] == 1 and result["halted_reason"] == "missing_telemetry"
    )
    assert result["results"][0]["execution_status"] == "ambiguous"


def test_zero_budget_does_not_allow_sub_nanodollar_reservation(tmp_path):
    answer = campaign.execute_campaign_batch(
        manifest(1),
        db_path=tmp_path / "test.db",
        run_callable=lambda **kw: pytest.fail("zero budget dispatched"),
        budget_usd=0,
        slot_cap_usd=1e-10,
    )
    assert (
        answer["halted_reason"] == "budget_ceiling_reached"
        and answer["executed_count"] == 0
    )


def test_decimal_boundary_has_no_epsilon_or_binary_float_false_stop(tmp_path):
    answer = campaign.execute_campaign_batch(
        manifest(4),
        db_path=tmp_path / "test.db",
        run_callable=lambda **kw: {
            "execution_status": "completed",
            "cost_usd": 0.1,
            "cost_status": "usage_estimate",
        },
        budget_usd=0.3,
        slot_cap_usd=0.1,
    )
    assert (
        answer["halted_reason"] == "budget_ceiling_reached"
        and answer["executed_count"] == 3
    )


def _owned_result(conn, kwargs, *, foreign=False):
    import json

    run_id = ledger.record_run(
        task_id=kwargs["task_id"],
        arm=kwargs["arm"],
        model=kwargs["model"],
        run_index=kwargs["run_index"],
        timestamp="2026-01-01T00:00:00Z",
        input_tokens=10,
        output_tokens=5,
        total_tokens=15,
        source_kind="live",
        cost_usd=0.01,
        cost_status="usage_estimate",
        evidence_status="verified",
        verification_status="passed",
        manifest_id="different-plan" if foreign else kwargs["manifest_id"],
        notes=json.dumps(
            {"slot_id": kwargs["slot_id"], "attempt_id": kwargs["attempt_id"]}
        ),
        conn=conn,
    )
    return {
        "run_id": run_id,
        "execution_status": "completed",
        "verification_status": "passed",
        "cost_usd": 0.01,
        "cost_status": "usage_estimate",
    }


@pytest.mark.parametrize("duplicate", [False, True])
def test_foreign_run_and_duplicate_terminal_result_cannot_relink(tmp_path, duplicate):
    plan = manifest(2)
    db = tmp_path / "test.db"
    calls = []

    def fake_runner(**kwargs):
        conn = ledger.get_connection(db)
        try:
            result = _owned_result(conn, kwargs, foreign=True)
            calls.append(result["run_id"])
            if duplicate:
                assert campaign.finalize_campaign_slot(
                    conn,
                    kwargs["manifest_id"],
                    kwargs["slot_id"],
                    kwargs["attempt_id"],
                    "timed_out",
                )
            return result
        finally:
            conn.close()

    answer = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=fake_runner,
        suspend_on_missing_telemetry=True,
    )
    assert (
        answer["halted_reason"] == "bookkeeping_conflict"
        and answer["executed_count"] == 1
    )
    assert answer["results"][0]["execution_status"] == "ambiguous"
    conn = ledger.get_connection(db)
    try:
        run = conn.execute(
            "SELECT manifest_id FROM runs WHERE id=?", (calls[0],)
        ).fetchone()
        assert run["manifest_id"] == "different-plan"
        slot = conn.execute(
            "SELECT status,run_id,cost_complete FROM campaign_slots WHERE attempt_id IS NOT NULL"
        ).fetchone()
        assert tuple(slot) == ("timed_out" if duplicate else "ambiguous", None, 0)
    finally:
        conn.close()


def test_exact_owned_run_links_atomically(tmp_path):
    import json

    plan = manifest(2)
    db = tmp_path / "test.db"

    def fake_runner(**kwargs):
        conn = ledger.get_connection(db)
        try:
            return _owned_result(conn, kwargs)
        finally:
            conn.close()

    answer = campaign.execute_campaign_batch(
        plan, db_path=db, run_callable=fake_runner, suspend_on_missing_telemetry=True
    )
    assert answer["executed_count"] == 2 and answer["halted_reason"] is None
    conn = ledger.get_connection(db)
    try:
        for row in conn.execute("SELECT manifest_id,notes FROM runs"):
            notes = json.loads(row["notes"])
            assert row["manifest_id"] == plan.campaign_id
            assert (
                notes["planned_order"] in (1, 2)
                and notes["observed_cache_condition"] == "unknown"
            )
    finally:
        conn.close()


def test_plan_hash_conflict_does_not_quarantine_old_attempt(tmp_path):
    plan = manifest(2)
    db = tmp_path / "test.db"
    conn = ledger.get_connection(db)
    try:
        campaign.sync_campaign_slots(conn, plan)
        slot = plan.slots[0]
        assert campaign.claim_campaign_slot(
            conn, plan.campaign_id, slot.slot_id, "old"
        )[0]
        with conn:
            conn.execute(
                "UPDATE campaign_slots SET plan_hash='different' WHERE campaign_id=?",
                (plan.campaign_id,),
            )
    finally:
        conn.close()
    with pytest.raises(ValueError, match="Plan hash mismatch"):
        campaign.execute_campaign_batch(
            plan, db_path=db, run_callable=lambda **kw: pytest.fail("dispatch")
        )
    conn = ledger.get_connection(db)
    try:
        state = conn.execute(
            "SELECT status,attempt_id FROM campaign_slots WHERE slot_id=?",
            (slot.slot_id,),
        ).fetchone()
        assert tuple(state) == ("claimed", "old")
    finally:
        conn.close()


@pytest.mark.parametrize("persisted,returned", [(2.0, 0.1), (0.1, 2.0)])
def test_owned_result_cost_conflict_retains_highest_estimate_and_halts(
    tmp_path, persisted, returned
):
    plan = manifest(2)
    db = tmp_path / "test.db"

    def fake_runner(**kwargs):
        conn = ledger.get_connection(db)
        try:
            result = _owned_result(conn, kwargs)
            with conn:
                conn.execute(
                    "UPDATE runs SET cost_usd=? WHERE id=?",
                    (persisted, result["run_id"]),
                )
            return {**result, "cost_usd": returned}
        finally:
            conn.close()

    answer = campaign.execute_campaign_batch(
        plan,
        db_path=db,
        run_callable=fake_runner,
        budget_usd=2,
        slot_cap_usd=1,
        suspend_on_missing_telemetry=False,
    )
    assert (
        answer["executed_count"] == 1
        and answer["halted_reason"] == "bookkeeping_conflict"
    )
    conn = ledger.get_connection(db)
    try:
        row = conn.execute(
            "SELECT status,estimated_cost_usd,reserved_cost_usd,cost_complete FROM campaign_slots "
            "WHERE attempt_id IS NOT NULL"
        ).fetchone()
        assert tuple(row) == ("ambiguous", 2.0, 1.0, 0)
    finally:
        conn.close()
    for budget in (2, 3, None):
        resumed = campaign.execute_campaign_batch(
            plan,
            db_path=db,
            run_callable=lambda **kw: pytest.fail("known conflict was bypassed"),
            budget_usd=budget,
            slot_cap_usd=1,
            suspend_on_missing_telemetry=False,
        )
        assert (
            resumed["halted_reason"] == "bookkeeping_conflict"
            and resumed["executed_count"] == 0
        )


@pytest.mark.parametrize(
    "marker",
    ["result_cost_conflict", "result_link_conflict", "duplicate_finalization_conflict"],
)
def test_durable_bookkeeping_conflict_blocks_direct_claim_without_budget(
    tmp_path, marker
):
    plan = manifest(2)
    conn = ledger.get_connection(tmp_path / "offline.db")
    try:
        campaign.sync_campaign_slots(conn, plan)
        with conn:
            conn.execute(
                "UPDATE campaign_slots SET status='ambiguous',error_message=? WHERE slot_id=?",
                (marker, plan.slots[0].slot_id),
            )
        assert campaign.claim_campaign_slot(
            conn, plan.campaign_id, plan.slots[1].slot_id, "next"
        ) == (
            False,
            "bookkeeping_conflict",
        )
        row = conn.execute(
            "SELECT status,attempt_id FROM campaign_slots WHERE slot_id=?",
            (plan.slots[1].slot_id,),
        ).fetchone()
        assert tuple(row) == ("pending", None)
    finally:
        conn.close()
