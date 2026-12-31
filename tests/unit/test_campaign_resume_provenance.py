"""Resume provenance recovery on synthetic in-memory ledgers only."""

import json
import sqlite3
from pathlib import Path

import pytest

from scripts import campaign

ledger = campaign.ledger


class _RetainedConnection(sqlite3.Connection):
    # execute_campaign_batch owns a coordinator connection and closes it.
    # Retain this synthetic connection for before/after assertions.
    def close(self):
        pass


def _plan(n):
    slots = [
        campaign.CampaignSlot(
            slot_id=f"s{i}",
            campaign_id="synthetic",
            task_id=f"t{i}",
            task_version="1",
            repetition_index=1,
            arm="baseline",
            planned_order=i,
            model="offline-model",
        )
        for i in range(n)
    ]
    plan = campaign.CampaignManifest(
        campaign_id="synthetic",
        created_at="offline",
        tasks=[],
        arms=["baseline"],
        arm_configs={},
        repetitions=1,
        random_seed=0,
        cache_conditions=["cold"],
        slots=slots,
    )
    plan.manifest_hash = plan.compute_manifest_hash()
    return plan


def _db(monkeypatch, plan):
    conn = sqlite3.connect(":memory:", factory=_RetainedConnection)
    conn.row_factory = sqlite3.Row
    ledger.init_db(conn)
    monkeypatch.setattr(ledger, "get_connection", lambda path=None: conn)
    campaign.sync_campaign_slots(conn, plan, 1.0)
    return conn


def _insert_run(conn, slot, attempt, **overrides):
    fields = dict(
        task_id=slot.task_id,
        arm=slot.arm,
        model=slot.model,
        run_index=slot.repetition_index,
        timestamp="offline",
        num_turns=4,
        duration_seconds=1.25,
        manifest_id=slot.campaign_id,
        notes=json.dumps(
            {
                "slot_id": slot.slot_id,
                "attempt_id": attempt,
                "campaign_id": slot.campaign_id,
                "planned_order": slot.planned_order,
                "cache_condition": slot.cache_condition,
                "intended_cache_condition": slot.intended_cache_condition,
                "observed_cache_condition": "warm",
                "quality_scores": {"x": 1},
            }
        ),
        execution_status="completed",
        source_kind="live",
        is_simulation=0,
        cost_status="usage_estimate",
        cost_usd=0.1,
        verification_status="passed",
        evidence_status="verified",
        evidence_ref="synthetic://evidence",
        evidence_hash="a" * 64,
        input_tokens=100,
        output_tokens=20,
        thinking_tokens=4,
        cache_read_tokens=10,
        total_tokens=134,
        exclusion_reasons=json.dumps(["synthetic-note"]),
    )
    fields.update(overrides)
    with conn:
        return conn.execute(
            f"INSERT INTO runs({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
            list(fields.values()),
        ).lastrowid


def _seed(conn, slot, *, status="completed", complete=True, amount=0.1, **overrides):
    assert campaign.claim_campaign_slot(
        conn,
        slot.campaign_id,
        slot.slot_id,
        "attempt",
        slot_cap_usd=1.0,
    )[0]
    run_id = _insert_run(conn, slot, "attempt", **overrides)
    # Simulate durable pre-existing state (including corrupt/legacy links) without provider calls.
    assert campaign.finalize_campaign_slot(
        conn,
        slot.campaign_id,
        slot.slot_id,
        "attempt",
        status,
        run_id=run_id,
        cost_usd=amount,
        cost_complete=complete,
    )
    return run_id


def _snapshot(conn):
    return [
        [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]
        for table in ("runs", "campaign_slots")
    ]


def _resume(conn, plan, *, budget=None, suspend=False):
    rows_before = _snapshot(conn)
    manifest_before = plan.to_json()
    answer = campaign.execute_campaign_batch(
        plan,
        db_path=Path("synthetic-not-used"),
        run_callable=lambda **kw: pytest.fail("Unexpected provider dispatch"),
        budget_usd=budget,
        slot_cap_usd=1.0,
        suspend_on_missing_telemetry=suspend,
    )
    assert answer["executed_count"] == 0 and answer["results"] == []
    assert _snapshot(conn) == rows_before
    assert plan.to_json() == manifest_before and answer["manifest"].verify_integrity()
    return answer


@pytest.mark.parametrize(
    "budget,suspend,reason",
    [
        (0, False, "budget_ceiling_reached"),
        (None, True, "missing_telemetry"),
    ],
)
def test_hydrate_owned_terminal_slots_before_earlier_pending_slot_stops(
    monkeypatch, budget, suspend, reason
):
    plan = _plan(3)
    conn = _db(monkeypatch, plan)
    live_id = _seed(conn, plan.slots[1])
    failed_id = _seed(
        conn,
        plan.slots[2],
        status="timed_out",
        complete=False,
        amount=0.2,
        execution_status="timed_out",
        verification_status="not_run",
        cost_status="incomplete",
        cost_usd=0.2,
        thinking_tokens=None,
        total_tokens=None,
        exclusion_reasons=json.dumps(["partial_telemetry"]),
    )
    # The signed plan excludes mutable outcome fields; a pending slot must not
    # retain fabricated live/verified data if the scheduler stops before it.
    pending = plan.slots[0]
    pending.status = pending.execution_status = "completed"
    pending.source_kind = "live"
    pending.evidence_status = "verified"
    pending.run_id = 999
    pending.verification_status = "passed"
    pending.cost_usd = 123.0
    pending.cost_status = "usage_estimate"
    pending.input_tokens = 999
    pending.evidence_ref = pending.evidence_hash = pending.notes = "stale"
    pending.exclusion_reasons = ["stale"]
    assert plan.verify_integrity()
    answer = _resume(conn, plan, budget=budget, suspend=suspend)
    assert answer["halted_reason"] == reason
    scheduled = answer["manifest"].slots[0]
    assert (
        scheduled.status,
        scheduled.execution_status,
        scheduled.source_kind,
        scheduled.evidence_status,
    ) == (
        "scheduled",
        None,
        "fixture",
        "unverified",
    )
    assert all(
        getattr(scheduled, attr) is None
        for attr in (
            "run_id",
            "verification_status",
            "cost_usd",
            "cost_status",
            "input_tokens",
            "evidence_ref",
            "evidence_hash",
            "notes",
        )
    )
    assert scheduled.exclusion_reasons == []
    live, failed = answer["manifest"].slots[1:]
    assert (
        live.status,
        live.execution_status,
        live.source_kind,
        live.evidence_status,
    ) == (
        "completed",
        "completed",
        "live",
        "verified",
    )
    assert (live.run_id, live.verification_status, live.cost_usd, live.cost_status) == (
        live_id,
        "passed",
        0.1,
        "usage_estimate",
    )
    assert (
        live.input_tokens,
        live.output_tokens,
        live.thinking_tokens,
        live.cache_read_tokens,
        live.total_tokens,
        live.duration_seconds,
        live.num_turns,
    ) == (100, 20, 4, 10, 134, 1.25, 4)
    assert (live.evidence_ref, live.evidence_hash, live.observed_cache_condition) == (
        "synthetic://evidence",
        "a" * 64,
        "warm",
    )
    assert live.exclusion_reasons == ["synthetic-note"] and live.quality_scores == {
        "x": 1
    }
    assert json.loads(live.notes)["attempt_id"] == "attempt"
    assert (
        failed.status,
        failed.run_id,
        failed.source_kind,
        failed.verification_status,
    ) == (
        "timed_out",
        failed_id,
        "live",
        "not_run",
    )
    assert (
        failed.cost_usd,
        failed.cost_status,
        failed.thinking_tokens,
        failed.total_tokens,
    ) == (
        0.2,
        "incomplete",
        None,
        None,
    )
    assert failed.exclusion_reasons == ["partial_telemetry", "cost_incomplete"]


def test_normal_resume_skips_owned_terminal_slots_without_losing_provenance(
    monkeypatch,
):
    plan = _plan(2)
    conn = _db(monkeypatch, plan)
    for slot in plan.slots:
        _seed(conn, slot)
    answer = _resume(conn, plan)
    assert answer["skipped_count"] == 2 and answer["halted_reason"] is None
    assert all(
        s.source_kind == "live" and s.verification_status == "passed"
        for s in answer["manifest"].slots
    )


@pytest.mark.parametrize(
    "kind,fields",
    [
        ("foreign", {"manifest_id": "foreign"}),
        ("task", {"task_id": "foreign"}),
        ("arm", {"arm": "foreign"}),
        ("model", {"model": "foreign"}),
        ("index", {"run_index": 9}),
        ("status", {"execution_status": "failed"}),
        ("missing_notes", {"notes": None}),
        ("legacy", {"notes": "{}"}),
        (
            "wrong_attempt",
            {
                "notes": json.dumps(
                    {
                        "slot_id": "s0",
                        "attempt_id": "wrong",
                        "campaign_id": "synthetic",
                        "planned_order": 0,
                        "cache_condition": "cold",
                    }
                )
            },
        ),
        ("fixture", {"source_kind": "fixture"}),
        ("simulation", {"is_simulation": 1}),
        ("duplicate", {}),
        ("ambiguous", {"execution_status": "ambiguous"}),
        ("unlinked", None),
    ],
)
def test_unowned_or_unverifiable_link_does_not_recover_stale_manifest_outcome(
    monkeypatch, kind, fields
):
    plan = _plan(2 if kind == "duplicate" else 1)
    conn = _db(monkeypatch, plan)
    slot = plan.slots[0]
    # These mutable fields are intentionally not part of the signed plan hash.
    slot.source_kind = "live"
    slot.evidence_status = "verified"
    slot.run_id = 999
    slot.verification_status = "passed"
    slot.input_tokens = 999
    slot.evidence_ref = slot.evidence_hash = slot.notes = "stale"
    slot.exclusion_reasons = ["stale"]
    slot.quality_scores = {"stale": 1}
    assert plan.verify_integrity()
    if fields is None:
        assert campaign.claim_campaign_slot(
            conn, slot.campaign_id, slot.slot_id, "attempt"
        )[0]
        assert campaign.finalize_campaign_slot(
            conn,
            slot.campaign_id,
            slot.slot_id,
            "attempt",
            "completed",
            cost_usd=0.1,
            cost_complete=True,
        )
    else:
        run_id = _seed(
            conn,
            slot,
            status="ambiguous" if kind == "ambiguous" else "completed",
            **fields,
        )
        if kind == "duplicate":
            other = plan.slots[1]
            assert campaign.claim_campaign_slot(
                conn, other.campaign_id, other.slot_id, "other", slot_cap_usd=1.0
            )[0]
            assert campaign.finalize_campaign_slot(
                conn,
                other.campaign_id,
                other.slot_id,
                "other",
                "completed",
                run_id=run_id,
                cost_usd=0.1,
                cost_complete=True,
            )
    recovered = _resume(conn, plan)["manifest"].slots[0]
    assert (recovered.source_kind, recovered.evidence_status, recovered.run_id) == (
        "unknown",
        "unverified",
        None,
    )
    assert all(
        getattr(recovered, attr) is None
        for attr in (
            "verification_status",
            "input_tokens",
            "evidence_ref",
            "evidence_hash",
            "notes",
            "quality_scores",
        )
    )
    assert (
        recovered.cost_usd == 0.1
    )  # Retain known durable estimate even when provenance is unsupported.
    assert recovered.cost_status == "incomplete"
    assert recovered.exclusion_reasons == [
        "campaign_linked_run_missing_or_mismatched",
        "cost_incomplete",
    ]
    assert not campaign._is_slot_cost_eligible(recovered)
    assert not campaign._is_slot_empirical_measured(recovered)


@pytest.mark.parametrize(
    "fields,reason",
    [
        ({"cost_usd": 0.2}, "cost_incomplete"),
        ({"evidence_hash": None}, "campaign_linked_run_evidence_missing"),
        ({"exclusion_reasons": "malformed"}, "campaign_linked_run_metadata_invalid"),
        ({"evidence_status": "invalid"}, "campaign_linked_run_evidence_unverified"),
    ],
)
def test_owned_run_cannot_upgrade_inconsistent_spend_or_evidence(
    monkeypatch, fields, reason
):
    plan = _plan(1)
    conn = _db(monkeypatch, plan)
    _seed(conn, plan.slots[0], **fields)
    recovered = _resume(conn, plan)["manifest"].slots[0]
    assert recovered.source_kind == "live" and recovered.cost_usd == 0.1
    assert reason in recovered.exclusion_reasons
    if reason == "cost_incomplete":
        assert recovered.cost_status == "incomplete"
    else:
        assert recovered.evidence_status != "verified"
        assert recovered.evidence_ref is None and recovered.evidence_hash is None
        assert not campaign._is_slot_empirical_measured(recovered)


@pytest.mark.parametrize(
    "fields",
    [
        {"input_tokens": -100},
        {"input_tokens": None},
        {"output_tokens": "malformed"},
        {"thinking_tokens": -1},
        {"cache_read_tokens": 1.25},
        {"total_tokens": -1},
        {"total_tokens": 119},
        {"total_tokens": 135},
        {"cache_read_tokens": 110, "total_tokens": 124},
        {"thinking_tokens": 24, "total_tokens": 120},
    ],
)
def test_owned_malformed_usage_retains_known_spend_but_is_not_eligible(
    monkeypatch, fields
):
    plan = _plan(1)
    conn = _db(monkeypatch, plan)
    _seed(conn, plan.slots[0], **fields)
    recovered = _resume(conn, plan)["manifest"].slots[0]
    assert recovered.source_kind == "live" and recovered.cost_usd == 0.1
    assert recovered.cost_status == "incomplete"
    assert "campaign_linked_run_usage_invalid" in recovered.exclusion_reasons
    assert "cost_incomplete" in recovered.exclusion_reasons
    assert not campaign._is_slot_cost_eligible(recovered)
    assert not campaign._is_slot_empirical_measured(
        recovered, capture_policy="permissive"
    )


@pytest.mark.parametrize(
    "reason",
    [
        "partial_telemetry",
        "missing_usage_telemetry",
        "cost_incomplete",
        "cost_unavailable",
        "cost_unknown",
        "resolved_model_mismatch",
        "mixed_resolved_models",
        "resolved_model_unverified",
        "telemetry_conflict",
    ],
)
def test_owned_contradictory_exclusion_cannot_upgrade_cost(monkeypatch, reason):
    plan = _plan(1)
    conn = _db(monkeypatch, plan)
    _seed(conn, plan.slots[0], exclusion_reasons=json.dumps([reason]))
    recovered = _resume(conn, plan)["manifest"].slots[0]
    assert recovered.cost_usd == 0.1 and recovered.cost_status == "incomplete"
    assert reason in recovered.exclusion_reasons
    assert not campaign._is_slot_cost_eligible(recovered)
    assert not campaign._is_slot_empirical_measured(
        recovered, capture_policy="permissive"
    )


@pytest.mark.parametrize(
    "fields",
    [
        {
            "input_tokens": 0,
            "output_tokens": 0,
            "cache_read_tokens": 0,
            "thinking_tokens": 0,
            "total_tokens": 0,
            "cost_usd": 0.0,
        },
        {"cache_read_tokens": None, "thinking_tokens": None, "total_tokens": None},
        {"cache_read_tokens": None, "thinking_tokens": None, "total_tokens": 120},
        {"total_tokens": 120},
        {"total_tokens": 124},
        {"total_tokens": 130},
    ],
)
def test_owned_coherent_zero_or_historical_optional_counters_keep_eligibility(
    monkeypatch, fields
):
    plan = _plan(1)
    conn = _db(monkeypatch, plan)
    _seed(conn, plan.slots[0], amount=fields.get("cost_usd", 0.1), **fields)
    recovered = _resume(conn, plan)["manifest"].slots[0]
    assert recovered.cost_usd == fields.get("cost_usd", 0.1)
    assert recovered.cost_status == "usage_estimate"
    assert campaign._is_slot_cost_eligible(recovered)
    assert campaign._is_slot_empirical_measured(recovered, capture_policy="permissive")


def test_owned_malformed_verified_evidence_hash_cannot_qualify(monkeypatch):
    plan = _plan(1)
    conn = _db(monkeypatch, plan)
    _seed(conn, plan.slots[0], evidence_hash="not-a-sha256")
    recovered = _resume(conn, plan)["manifest"].slots[0]
    assert (
        recovered.evidence_status,
        recovered.evidence_ref,
        recovered.evidence_hash,
    ) == (
        "unverified",
        None,
        None,
    )
    assert "campaign_linked_run_evidence_missing" in recovered.exclusion_reasons


@pytest.mark.parametrize(
    "reason",
    [
        "mixed_resolved_models",
        "resolved_model_mismatch",
        "resolved_model_unverified",
        "telemetry_conflict",
    ],
)
def test_singleton_price_uncertainty_is_consistent_at_all_boundaries(
    monkeypatch, reason
):
    slot = _plan(1).slots[0]
    slot.input_tokens, slot.output_tokens = 100, 20
    slot.status, slot.cost_usd, slot.cost_status = "completed", 0.1, "usage_estimate"
    slot.exclusion_reasons = [reason]
    inputs = {
        "cost_usd": 0.1,
        "cost_status": "usage_estimate",
        "exclusion_reasons": [reason],
    }
    plan = _plan(1)
    conn = _db(monkeypatch, plan)
    run_id = ledger.record_run(
        task_id=slot.task_id,
        arm=slot.arm,
        model=slot.model,
        run_index=1,
        timestamp="offline",
        input_tokens=100,
        output_tokens=20,
        total_tokens=120,
        cost_usd=0.1,
        cost_status="usage_estimate",
        exclusion_reasons=[reason],
        conn=conn,
    )
    recorded = conn.execute(
        "SELECT cost_usd,cost_status FROM runs WHERE id=?", (run_id,)
    ).fetchone()
    assert tuple(recorded) == (None, "incomplete")
    assert not campaign._has_complete_cost(inputs, "completed")
    assert not campaign._slot_has_valid_cost(slot)
    assert not campaign._is_slot_cost_eligible(slot)


@pytest.mark.parametrize("bad_index", [0, 1])
@pytest.mark.parametrize("workers", [1, 2])
@pytest.mark.parametrize("budget,suspend", [(1.1, True), (1.1, False), (None, False)])
def test_false_complete_linked_receipt_blocks_batch_before_any_claim(
    monkeypatch, bad_index, workers, budget, suspend
):
    plan = _plan(2)
    conn = _db(monkeypatch, plan)
    _seed(
        conn, plan.slots[bad_index], exclusion_reasons=json.dumps(["partial_telemetry"])
    )
    before = _snapshot(conn)
    calls = []
    result = campaign.execute_campaign_batch(
        plan,
        db_path=Path("synthetic-not-used"),
        run_callable=lambda **kw: calls.append(kw) or {},
        budget_usd=budget,
        slot_cap_usd=1,
        suspend_on_missing_telemetry=suspend,
        max_workers=workers,
    )
    assert calls == [] and result["executed_count"] == 0
    assert result["halted_reason"] == "bookkeeping_conflict"
    recovered = result["manifest"].slots[bad_index]
    assert (recovered.cost_usd, recovered.cost_status) == (0.1, "incomplete")
    assert before == _snapshot(conn) and result["manifest"].verify_integrity()


@pytest.mark.parametrize("real_entry,expect_call", [(True, False), (False, True)])
def test_unlinked_legacy_amount_is_not_a_real_provider_receipt(
    monkeypatch, real_entry, expect_call
):
    plan = _plan(2)
    conn = _db(monkeypatch, plan)
    _seed(conn, plan.slots[0])
    with conn:
        conn.execute("UPDATE campaign_slots SET run_id=NULL WHERE slot_id='s0'")
    before = _snapshot(conn)
    calls = []

    def fake(**kw):
        calls.append(kw)
        return {
            "execution_status": "failed",
            "cost_status": "usage_estimate",
            "cost_usd": 0.1,
        }

    monkeypatch.setattr(campaign.runner, "run_benchmark_live", fake)
    result = campaign.execute_campaign_batch(
        plan,
        db_path=Path("synthetic-not-used"),
        run_callable=None if real_entry else fake,
        budget_usd=1.1,
        slot_cap_usd=1,
        suspend_on_missing_telemetry=True,
    )
    assert bool(calls) is expect_call
    if not expect_call:
        assert result[
            "halted_reason"
        ] == "bookkeeping_conflict" and before == _snapshot(conn)


@pytest.mark.parametrize("status,amount", [("completed", 0.0), ("failed", 0.1)])
def test_coherent_owned_resume_does_not_block_new_slot(monkeypatch, status, amount):
    plan = _plan(2)
    conn = _db(monkeypatch, plan)
    _seed(
        conn,
        plan.slots[0],
        status=status,
        amount=amount,
        cost_usd=amount,
        execution_status=status,
        verification_status="passed" if status == "completed" else "failed",
    )
    calls = []

    def fake(**kw):
        calls.append(kw)
        return {
            "execution_status": "failed",
            "cost_status": "usage_estimate",
            "cost_usd": 0.1,
        }

    result = campaign.execute_campaign_batch(
        plan,
        db_path=Path("synthetic-not-used"),
        run_callable=fake,
        budget_usd=1.1,
        slot_cap_usd=1,
        suspend_on_missing_telemetry=True,
    )
    assert (
        result["halted_reason"] is None and len(calls) == result["executed_count"] == 1
    )


@pytest.mark.parametrize("cached", [False, True])
@pytest.mark.parametrize(
    "reason",
    [
        "partial_telemetry",
        "missing_usage_telemetry",
        "cost_incomplete",
        "cost_unavailable",
        "cost_unknown",
        "mixed_resolved_models",
        "resolved_model_mismatch",
        "resolved_model_unverified",
        "telemetry_conflict",
        "harmless_note",
    ],
)
def test_stored_cost_flags_keep_correctness_but_cannot_enter_comparisons(
    cached, reason
):
    slot = _plan(1).slots[0]
    row = {
        **slot.to_ledger_run(),
        "source_kind": "live",
        "is_simulation": 0,
        "evidence_status": "verified",
        "verification_status": "passed",
        "execution_status": "completed",
        "cost_status": "usage_estimate",
        "cost_usd": 0.1,
        "input_tokens": 100,
        "output_tokens": 20,
        "exclusion_reasons": json.dumps([reason]),
    }
    # Permissive mode is a testing policy; the cached branch follows the same
    # production snapshot interface without needing any private evidence file.
    provenance = (
        ledger.evaluate_run_provenance(row, capture_policy="permissive")
        if cached
        else None
    )
    outcome = ledger.evaluate_run_eligibility(
        row, capture_policy="permissive", provenance=provenance
    )
    eligible = reason == "harmless_note"
    assert outcome["provenance_valid"] and outcome["is_correct"] is True
    assert outcome["is_cost_complete"] is eligible
    assert outcome["is_measurement_eligible"] is eligible
    assert outcome["is_comparison_eligible"] is eligible
    assert outcome["category"] == ("measured" if eligible else "historical")
    if not eligible:
        assert reason in outcome["cost_reasons"]
