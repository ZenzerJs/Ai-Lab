import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

import ledger
import build_data
import evaluate_all_quality


@pytest.fixture(scope="module", autouse=True)
def reuse_unchanged_quality_targets():
    """These export tests change their temp ledgers, not the checked-in quality targets."""
    run_target = evaluate_all_quality._run_pytest_target
    root = evaluate_all_quality.ROOT
    stable = {
        root / "src/test_slugify.py",
        root / "src/test_dead_code_finder.py",
        root / "sandbox/multi_file_runs/exp-010_baseline/tests",
        root / "sandbox/multi_file_runs/exp-010_icm/tests",
    }
    passed = set()

    def run_once(target, cwd, pythonpath=None):
        # New, clock-sensitive, randomized, and threaded targets always run.
        if target not in stable:
            return run_target(target, cwd, pythonpath)
        key = (target, cwd, pythonpath)
        if key in passed:
            return True
        result = run_target(target, cwd, pythonpath)
        if result:
            passed.add(key)
        return result

    # Only successful subprocess results are shared. DB lookups, scores, and export
    # construction are always recomputed; tests of the evaluator run outside this module.
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(evaluate_all_quality, "_run_pytest_target", run_once)
        yield


def test_exp_01_ledger_and_export_agreement(tmp_path: Path):
    """
    EXP-01: Compare shared ledger report with JSON export.
    Expected: Same counts, eligibility decisions, costs, and completeness labels.
    """
    db_file = tmp_path / "exp01.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "exp01_ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    # 1. Eligible measured baseline & icm pair
    ledger.record_run(
        task_id="EXP-MEASURED",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=100_000,
        output_tokens=10_000,
        cache_read_tokens=20_000,
        num_turns=3,
        duration_seconds=15.0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="EXP-MEASURED",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=50_000,
        output_tokens=8_000,
        cache_read_tokens=40_000,
        num_turns=2,
        duration_seconds=9.0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )

    # 2. Fixture run
    ledger.record_run(
        task_id="EXP-FIXTURE",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T13:00:00Z",
        input_tokens=80_000,
        output_tokens=5_000,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )

    # 3. Legacy unknown run
    ledger.record_run(
        task_id="EXP-LEGACY",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-01T10:00:00Z",
        input_tokens=90_000,
        output_tokens=7_000,
        source_kind="unknown",
        evidence_status="unverified",
        conn=conn,
    )

    # 4. Incomplete cost run
    ledger.record_run(
        task_id="EXP-INCOMPLETE",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T14:00:00Z",
        input_tokens=20_000,
        output_tokens=1_000,
        cost_status="incomplete",
        exclusion_reasons=["partial_telemetry"],
        conn=conn,
    )

    # Get ledger report
    cum_ledger = ledger.cumulative_savings(conn=conn)
    ledger.task_summary("EXP-MEASURED", conn=conn)

    # Get export payload
    payload = build_data.build_data_payload(db_path=db_file)

    # Keep the real quality report wired through the exporter, not a stub/None.
    quality = payload["quality_rubric"]
    assert quality["has_data"] is True
    assert any(row["task_id"] == "EXP-001" and row["baseline"]["correctness"] == 5 for row in quality["tasks"])

    # Verify counts agreement
    assert payload["cumulative"]["total_runs"] == cum_ledger["total_runs"] == 2
    assert payload["cumulative"]["fixture_runs_count"] == cum_ledger["fixture_runs_count"] == 1
    assert payload["cumulative"]["historical_runs_count"] == cum_ledger["historical_runs_count"] == 2  # legacy + incomplete
    assert len(payload["runs"]) == 5

    # Verify cumulative financial metrics agreement
    assert payload["cumulative"]["has_measured_data"] is True
    assert cum_ledger["has_measured_data"] is True
    assert payload["cumulative"]["total_baseline_cost_usd"] == cum_ledger["total_baseline_cost_usd"]
    assert payload["cumulative"]["total_icm_cost_usd"] == cum_ledger["total_icm_cost_usd"]
    assert payload["cumulative"]["cumulative_savings_usd"] == cum_ledger["cumulative_savings_usd"]
    assert payload["cumulative"]["cumulative_savings_percent"] == cum_ledger["cumulative_savings_percent"]

    # Verify individual run eligibility & classification in export
    runs_by_task = {r["task_id"]: r for r in payload["runs"]}
    for run in payload["runs"]:
        assert "is_eligible" not in run
        assert "reporting_category" not in run
        for col in ("avg_fresh_input_per_call", "max_consecutive_tool_streak", "manifest_id", "num_turns"):
            assert col in run
    assert runs_by_task["EXP-MEASURED"]["is_comparison_eligible"] is True
    assert runs_by_task["EXP-FIXTURE"]["is_comparison_eligible"] is False
    assert runs_by_task["EXP-FIXTURE"]["source_kind"] == "fixture"
    assert runs_by_task["EXP-LEGACY"]["is_comparison_eligible"] is False
    assert runs_by_task["EXP-LEGACY"]["source_kind"] == "unknown"
    assert runs_by_task["EXP-INCOMPLETE"]["is_comparison_eligible"] is False
    assert runs_by_task["EXP-INCOMPLETE"]["cost_status"] == "incomplete"

    conn.close()


def test_exp_02_export_redacts_private_paths_and_secrets(tmp_path: Path):
    """
    EXP-02: Put sentinel secrets and private paths in raw evidence and notes.
    Expected: Public export (build_data_payload, export_data, and nested string keys) omits all 7 patterns.
    """
    db_file = tmp_path / "exp02.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    secret_key = "sk-live_99887766554433221100998877665544"
    openai_proj_key = "sk-proj-99887766554433221100998877665544"
    github_token = "ghp_1234567890abcdef1234567890abcdef12345678"
    github_pat = "github_pat_" + ("a1B2c3D4e5" * 5)
    google_key = "AIzaSyDa94_SampleValidGeminiKeySecret12345"
    anthropic_key = "sk-ant-api03-abcdef1234567890abcdef12345678"
    generic_kv_secret = "super_secret_value_42"
    win_path = r"C:\Users\AliceSmith\Confidential\evidence.ndjson"
    win_fwd_path = "C:/Users/CarolDanvers/evidence2.ndjson"
    unix_path = "/home/bobjones/sensitive/run_trace.ndjson"
    macos_path = "/Users/diana_prince/private/trace.ndjson"

    ledger.record_run(
        task_id="EXP-SEC-01",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=10_000,
        output_tokens=1_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=win_path,
        notes=(
            f"Authorized with token: {github_token} and pat {github_pat} "
            f"and secret: {secret_key} and proj {openai_proj_key} "
            f"and api_key={generic_kv_secret} "
            f"and google: {google_key} and anthropic: {anthropic_key} "
            f"on {unix_path}, {macos_path}, and {win_fwd_path}"
        ),
        conn=conn,
    )

    payload = build_data.build_data_payload(db_path=db_file)
    out_file = tmp_path / "data.json"
    build_data.export_data(output_file=out_file, db_path=db_file)
    exported_text = out_file.read_text(encoding="utf-8")

    # Convert entire export payload to string to scan for leaked strings across all nested structures (Finding 3)
    for dumped in (json.dumps(payload), exported_text):
        # 1. Private username paths must NOT be present
        assert "AliceSmith" not in dumped
        assert "bobjones" not in dumped
        assert "CarolDanvers" not in dumped
        assert "diana_prince" not in dumped
        assert r"C:\Users\AliceSmith" not in dumped
        assert "C:/Users/CarolDanvers" not in dumped
        assert "/home/bobjones" not in dumped
        assert "/Users/diana_prince" not in dumped

        # 2. All 7 secret patterns must be redacted
        assert secret_key not in dumped
        assert openai_proj_key not in dumped
        assert github_token not in dumped
        assert github_pat not in dumped
        assert google_key not in dumped
        assert anthropic_key not in dumped
        assert generic_kv_secret not in dumped
        assert "[REDACTED_SECRET]" in dumped

    # 3. Nested string dictionary keys are sanitized without mutating shared containers
    unchanged_child = {"safe_key": "safe_value", "items": ["ok", 42]}
    nested_input = {
        "unchanged": unchanged_child,
        f"/home/bobjones/key_{github_token}": [
            {f"api_key={generic_kv_secret}": f"{macos_path} {google_key} {anthropic_key} {openai_proj_key} {github_pat}"},
            win_path,
        ],
    }
    nested_snapshot = json.dumps(nested_input)
    sanitized_nested = build_data.sanitize_export_payload(nested_input)
    sanitized_dumped = json.dumps(sanitized_nested)

    # Original input must not be mutated
    assert json.dumps(nested_input) == nested_snapshot
    # Unchanged subtree is returned without copying
    assert sanitized_nested["unchanged"] is unchanged_child
    assert sanitized_nested["unchanged"]["items"] is unchanged_child["items"]
    # Secrets and paths in both nested keys and values are redacted
    for leaked in (
        "bobjones",
        "diana_prince",
        "AliceSmith",
        github_token,
        github_pat,
        generic_kv_secret,
        google_key,
        anthropic_key,
        openai_proj_key,
    ):
        assert leaked not in sanitized_dumped

    # 4. Exact 5-char generic secret boundary is still redacted
    assert build_data.sanitize_export_text("key=x") == "[REDACTED_SECRET]"
    assert build_data.sanitize_export_text("ok") == "ok"

    conn.close()


def test_export_data_skips_full_json_rescan_and_memoizes_strings(tmp_path: Path, monkeypatch):
    """
    Regression test: export_data must not pass raw_json to sanitize_export_text,
    sanitize_export_payload must scan each distinct string at most once, and
    build_data_payload must reuse LedgerSnapshot pre-sanitized run fields.
    """
    db_file = tmp_path / "exp_memo.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    for idx in range(1, 5):
        ledger.record_run(
            task_id="EXP-MEMO-01",
            arm="baseline" if idx % 2 else "icm",
            model="gemini-2.5-pro",
            run_index=idx,
            timestamp="2026-09-10T12:00:00Z",
            input_tokens=10_000,
            output_tokens=1_000,
            source_kind="live",
            evidence_status="verified",
            evidence_ref=f"/home/user/run_{idx}.ndjson",
            notes="shared repeated note across runs",
            conn=conn,
        )
    conn.close()

    # 1. Verify sanitize_export_payload scans each distinct string once
    payload_calls = []
    orig_build_sanitize = build_data.sanitize_export_text

    def tracking_build_sanitize(text):
        payload_calls.append(text)
        return orig_build_sanitize(text)

    monkeypatch.setattr(build_data, "sanitize_export_text", tracking_build_sanitize)
    sample = {
        "repeated_key": ["same_value", "same_value", "other_value"],
        "nested": [
            {"repeated_key": "same_value"},
            {"repeated_key": "same_value"},
        ],
    }
    build_data.sanitize_export_payload(sample)
    assert len(payload_calls) == len(set(payload_calls))
    assert payload_calls.count("same_value") == 1
    assert payload_calls.count("repeated_key") == 1

    # 2. Verify export_data does not sanitize raw_json and passes pre_sanitized to to_public_run
    payload_calls.clear()
    to_public_pre_sanitized = []
    orig_to_public_run = ledger.to_public_run

    def tracking_to_public_run(run, sanitize=True, pre_sanitized=None):
        to_public_pre_sanitized.append(pre_sanitized)
        return orig_to_public_run(run, sanitize=sanitize, pre_sanitized=pre_sanitized)

    monkeypatch.setattr(ledger, "to_public_run", tracking_to_public_run)

    out_file = tmp_path / "memo_data.json"
    build_data.export_data(output_file=out_file, db_path=db_file)
    exported_json = out_file.read_text(encoding="utf-8")

    # raw_json must never be passed to sanitize_export_text
    assert exported_json not in payload_calls
    assert not any(isinstance(s, str) and s.startswith('{"schema_version":') for s in payload_calls)
    # Within export_data's sanitize_export_payload pass, every distinct string is scanned once
    assert len(payload_calls) == len(set(payload_calls))
    # Every run in build_data_payload reused LedgerSnapshot pre-sanitized fields
    assert len(to_public_pre_sanitized) >= 4
    assert all(ps is not None for ps in to_public_pre_sanitized)


def test_rep_04_honest_empty_state_when_zero_measured_runs(tmp_path: Path):
    """
    REP-04 / UI-04: No eligible measured runs exist.
    Expected: Honest empty state; no synthetic substitute, no fake savings.
    """
    db_file = tmp_path / "rep04.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    # Only fixture runs exist in DB
    ledger.record_run(
        task_id="EXP-008",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=50_000,
        output_tokens=2_000,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )

    # 1. Ledger cumulative savings must be an honest empty state
    cum = ledger.cumulative_savings(conn=conn)
    assert cum["has_measured_data"] is False
    assert cum["cumulative_savings_usd"] is None
    assert cum["cumulative_savings_percent"] is None
    assert cum["total_baseline_cost_usd"] is None
    assert cum["total_icm_cost_usd"] is None
    assert cum["total_runs"] == 0
    assert cum["fixture_runs_count"] == 1

    # 2. Export payload must also be an honest empty state
    payload = build_data.build_data_payload(db_path=db_file)
    assert payload["has_data"] is False
    assert payload["cumulative"]["has_measured_data"] is False
    assert "timeline" not in payload

    conn.close()


def test_exp_icm_subagents_governed_arm_in_timeline_and_cumulative(tmp_path: Path):
    """
    EXP-01 / EXP-03: Governed arm named icm-subagents (as in EXP-006, EXP-007, EXP-008).
    Expected: Correctly paired against baseline in cumulative savings and export timeline.
    """
    db_file = tmp_path / "exp_subagents.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)
    ev_file = tmp_path / "sub_ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    ledger.record_run(
        task_id="EXP-006",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=100_000,
        output_tokens=10_000,
        cache_read_tokens=20_000,
        num_turns=3,
        duration_seconds=15.0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="EXP-006",
        arm="icm-subagents",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=40_000,
        output_tokens=5_000,
        cache_read_tokens=10_000,
        num_turns=2,
        duration_seconds=8.0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )

    cum = ledger.cumulative_savings(conn=conn)
    assert cum["has_measured_data"] is True
    assert cum["total_runs"] == 2
    assert cum["cumulative_savings_usd"] is not None and cum["cumulative_savings_usd"] > 0

    payload = build_data.build_data_payload(db_path=db_file)
    assert payload["has_data"] is True
    assert "timeline" not in payload
    assert payload["tasks"][0]["governed_arm"] == "icm-subagents"
    assert payload["cumulative"]["cumulative_savings_usd"] == cum["cumulative_savings_usd"]

    conn.close()


def test_ui_01_demo_fixture_report_banner_and_metric_suppression(tmp_path: Path):
    """
    UI-01: When fixture/demo report is active, payload has is_demo_report=True,
    has_measured_data=False, and empirical headline metrics are None (suppressed).
    """
    db_file = tmp_path / "ui01_demo.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    # Record 2 fixture runs
    ledger.record_run(
        task_id="EXP-FIXTURE-DEMO",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=10_000,
        output_tokens=1_000,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )
    ledger.record_run(
        task_id="EXP-FIXTURE-DEMO",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=5_000,
        output_tokens=500,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )

    payload = build_data.build_data_payload(db_path=db_file)

    assert payload["is_demo_report"] is True
    assert payload["has_data"] is False
    assert payload["cumulative"]["has_measured_data"] is False
    assert payload["cumulative"]["is_demo_report"] is True
    assert payload["cumulative"]["cumulative_savings_usd"] is None
    assert payload["cumulative"]["cumulative_savings_percent"] is None
    assert payload["cumulative"]["total_baseline_cost_usd"] is None
    assert payload["cumulative"]["total_icm_cost_usd"] is None
    assert payload["cumulative"]["fixture_runs_count"] == 2

    # Task summary also marks is_demo_report
    task = payload["tasks"][0]
    assert task["is_demo_report"] is True
    assert task["savings"] is None

    conn.close()


def test_ui_02_per_arm_counts_and_provenance_tracking(tmp_path: Path):
    """
    UI-02 / EXP-02: Detailed per-arm counts (scheduled, completed, verified, failed, excluded)
    and provenance tags (source_kinds, evidence_statuses, exclusion_reasons).
    """
    db_file = tmp_path / "ui02_counts.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    # 1. Baseline: 1 verified, 1 failed verification (excluded)
    ledger.record_run(
        task_id="TASK-MIXED",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=10_000,
        output_tokens=1_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        execution_status="completed",
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="TASK-MIXED",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=2,
        timestamp="2026-09-10T12:10:00Z",
        input_tokens=8_000,
        output_tokens=800,
        source_kind="live",
        evidence_status="invalid",
        execution_status="completed",
        verification_status="failed",
        exclusion_reasons=["failed_verification"],
        conn=conn,
    )

    # 2. ICM: 1 verified, 1 execution failure
    ledger.record_run(
        task_id="TASK-MIXED",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=5_000,
        output_tokens=500,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        execution_status="completed",
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="TASK-MIXED",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=2,
        timestamp="2026-09-10T12:15:00Z",
        input_tokens=2_000,
        output_tokens=200,
        source_kind="live",
        evidence_status="unverified",
        execution_status="failed",
        verification_status="not_run",
        exclusion_reasons=["execution_failure"],
        conn=conn,
    )

    ts = ledger.task_summary("TASK-MIXED", conn=conn)
    assert ts["scheduled_count"] == 4
    assert ts["cost_eligible_count"] == 2
    assert ts["failed_count"] == 2
    assert "failed_verification" in ts["exclusion_reasons"]
    assert "execution_failure" in ts["exclusion_reasons"]

    # Baseline arm stats
    b = ts["arms"]["baseline"]
    assert b["scheduled_count"] == 2
    assert b["verified_count"] == 1
    assert b["failed_count"] == 1
    assert b["excluded_count"] == 1
    assert b["cost_eligible_count"] == 1

    # ICM arm stats
    i = ts["arms"]["icm"]
    assert i["scheduled_count"] == 2
    assert i["verified_count"] == 1
    assert i["failed_count"] == 1
    assert i["excluded_count"] == 1
    assert i["cost_eligible_count"] == 1

    # Cumulative per-arm aggregation
    cum = ledger.cumulative_savings(conn=conn)
    assert "baseline" in cum["per_arm_counts"]
    assert "icm" in cum["per_arm_counts"]
    assert cum["per_arm_counts"]["baseline"]["verified"] == 1
    assert cum["per_arm_counts"]["baseline"]["excluded"] == 1
    assert cum["per_arm_counts"]["icm"]["verified"] == 1
    assert cum["per_arm_counts"]["icm"]["excluded"] == 1

    conn.close()


def test_ui_04_zero_baseline_cost_safe_handling(tmp_path: Path):
    """
    UI-04: When baseline mean cost is 0.0, savings percent must be None
    (avoiding ZeroDivisionError, fake 0.0% or NaN).
    """
    db_file = tmp_path / "ui04_zero.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "ev.ndjson"
    ev_file.write_text('{"event": "done"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    # Both baseline and icm have 0 tokens (cost is 0.0)
    ledger.record_run(
        task_id="TASK-FREE",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=0,
        output_tokens=0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="TASK-FREE",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=0,
        output_tokens=0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )

    ts = ledger.task_summary("TASK-FREE", conn=conn)
    assert ts["savings"] is not None
    assert ts["savings"]["mean_savings_usd"] == 0.0
    # Must be None, not 0.0 or NaN
    assert ts["savings"]["mean_savings_percent"] is None

    conn.close()


def test_exp_01_campaign_export_parity(tmp_path: Path, monkeypatch):
    """
    EXP-01: Default export skips campaign report; explicit include_campaign=True includes it.
    """
    db_file = tmp_path / "exp01_campaign.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    calls = []
    orig_gen = build_data.campaign.generate_campaign_report

    def spy_gen(*args, **kwargs):
        calls.append(1)
        return orig_gen(*args, **kwargs)

    monkeypatch.setattr(build_data.campaign, "generate_campaign_report", spy_gen)

    default_payload = build_data.build_data_payload(db_path=db_file)
    assert "campaign" not in default_payload
    assert calls == []

    payload = build_data.build_data_payload(db_path=db_file, include_campaign=True)
    assert len(calls) == 1
    assert "campaign" in payload
    assert payload["campaign"] is not None
    assert "campaign_id" in payload["campaign"]
    assert "status" in payload["campaign"]
    assert "total_scheduled" in payload["campaign"]

    conn.close()


def test_ui_03_filtering_by_task_arm_source_and_evidence(tmp_path: Path):
    """
    UI-03: Filter runs by task, arm, source kind, and evidence status.
    Expected: Counts and filtered lists match criteria without data leakage.
    """
    db_file = tmp_path / "ui03_filter.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "ui03_ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    # 1. TASK-A Baseline live verified
    ledger.record_run(
        task_id="TASK-A",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=10_000,
        output_tokens=1_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    # 2. TASK-A ICM live verified
    ledger.record_run(
        task_id="TASK-A",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=5_000,
        output_tokens=500,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    # 3. TASK-B ICM-Subagents fixture unverified
    ledger.record_run(
        task_id="TASK-B",
        arm="icm-subagents",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T13:00:00Z",
        input_tokens=8_000,
        output_tokens=800,
        source_kind="fixture",
        evidence_status="unverified",
        exclusion_reasons=["fixture_replay"],
        conn=conn,
    )
    # 4. TASK-B Baseline imported invalid
    ledger.record_run(
        task_id="TASK-B",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T13:05:00Z",
        input_tokens=9_000,
        output_tokens=900,
        source_kind="imported",
        evidence_status="invalid",
        exclusion_reasons=["evidence_hash_mismatch"],
        conn=conn,
    )

    payload = build_data.build_data_payload(db_path=db_file)
    runs = payload["runs"]
    assert len(runs) == 4

    # Filter by task TASK-A
    task_a_runs = [r for r in runs if r["task_id"] == "TASK-A"]
    assert len(task_a_runs) == 2
    assert all(r["task_id"] == "TASK-A" for r in task_a_runs)

    # Filter by arm icm-subagents
    subagent_runs = [r for r in runs if r["arm"].lower() == "icm-subagents"]
    assert len(subagent_runs) == 1
    assert subagent_runs[0]["task_id"] == "TASK-B"

    # Filter by source_kind fixture
    fixture_runs = [r for r in runs if r.get("source_kind") == "fixture"]
    assert len(fixture_runs) == 1
    assert fixture_runs[0]["arm"] == "icm-subagents"

    # Filter by evidence_status invalid
    invalid_runs = [r for r in runs if r.get("evidence_status") == "invalid"]
    assert len(invalid_runs) == 1
    assert "evidence_hash_mismatch" in invalid_runs[0]["exclusion_reasons"]

    conn.close()


def test_ui_05_pricing_simulator_separation_and_accuracy(tmp_path: Path):
    """
    UI-05 / ACC-06: Pricing simulator reprices token workload against target rate card.
    Expected: Simulation is clearly distinguished from empirical actuals, empirical totals
    remain untouched, and cascade projects accurately.
    """
    db_file = tmp_path / "ui05_sim.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "ui05_ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    # Empirical baseline & icm on gemini-2.5-pro
    ledger.record_run(
        task_id="EXP-SIM-01",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:00:00Z",
        input_tokens=1_000_000,
        output_tokens=100_000,
        cache_read_tokens=200_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    ledger.record_run(
        task_id="EXP-SIM-01",
        arm="icm",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-09-10T12:05:00Z",
        input_tokens=200_000,
        output_tokens=20_000,
        cache_read_tokens=600_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )

    # 1. Baseline empirical totals
    cum_actual = ledger.cumulative_savings(conn=conn)
    assert cum_actual["is_simulation"] is False
    assert cum_actual["has_measured_data"] is True
    emp_baseline_cost = cum_actual["total_baseline_cost_usd"]
    emp_icm_cost = cum_actual["total_icm_cost_usd"]
    emp_savings = cum_actual["cumulative_savings_usd"]

    # 2. Simulated re-pricing on claude-sonnet-5-5
    cum_sim = ledger.cumulative_savings(conn=conn, model_override="claude-sonnet-5-5")
    assert cum_sim["is_simulation"] is True
    assert cum_sim["total_baseline_cost_usd"] != emp_baseline_cost
    assert cum_sim["total_icm_cost_usd"] != emp_icm_cost
    assert cum_sim["cumulative_savings_usd"] != emp_savings

    # Verify rates applied correctly from pricing config (claude-sonnet-5-5 uses subset cache accounting)
    rates = ledger.get_pricing("claude-sonnet-5-5", conn=conn)
    uncached_b_in = max(0, 1_000_000 - 200_000)
    expected_b_cost = (
        uncached_b_in * rates["input_usd_per_mtok"]
        + 200_000 * rates["cache_read_usd_per_mtok"]
        + 100_000 * rates["output_usd_per_mtok"]
    ) / 1_000_000.0
    uncached_i_in = max(0, 200_000 - 600_000)
    expected_i_cost = (
        uncached_i_in * rates["input_usd_per_mtok"]
        + 600_000 * rates["cache_read_usd_per_mtok"]
        + 20_000 * rates["output_usd_per_mtok"]
    ) / 1_000_000.0
    assert abs(cum_sim["total_baseline_cost_usd"] - expected_b_cost) < 1e-4
    assert abs(cum_sim["total_icm_cost_usd"] - expected_i_cost) < 1e-4

    # 3. Export payload cascade
    payload = build_data.build_data_payload(db_path=db_file)
    assert "cascade" in payload
    cascade_models = [c["model"] for c in payload["cascade"]]
    assert "claude-sonnet-5-5" in cascade_models
    assert "gemini-2.5-pro" in cascade_models

    claude_cascade = next(c for c in payload["cascade"] if c["model"] == "claude-sonnet-5-5")
    assert abs(claude_cascade["total_baseline_cost_usd"] - expected_b_cost) < 1e-4

    conn.close()


def test_unmigrated_legacy_database_export_safe_handling(tmp_path: Path):
    """
    Test that an unmigrated legacy database lacking source_kind and evidence_status
    columns is read without crashing, safely treated as unknown/unverified,
    and suppressed from empirical headlines.
    """
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id TEXT NOT NULL,
            arm TEXT NOT NULL,
            model TEXT NOT NULL,
            run_index INTEGER NOT NULL,
            timestamp TEXT NOT NULL,
            input_tokens INTEGER,
            output_tokens INTEGER,
            thinking_tokens INTEGER,
            cache_read_tokens INTEGER,
            total_tokens INTEGER,
            num_turns INTEGER NOT NULL,
            duration_seconds REAL NOT NULL,
            cost_usd REAL
        );
        CREATE TABLE pricing (
            model TEXT PRIMARY KEY,
            input_usd_per_mtok REAL NOT NULL,
            cache_read_usd_per_mtok REAL NOT NULL,
            output_usd_per_mtok REAL NOT NULL,
            source_url TEXT NOT NULL,
            fetched_at TEXT NOT NULL
        );
    """)
    conn.execute(
        "INSERT INTO pricing VALUES ('gemini-2.5-pro', 1.25, 0.3125, 5.0, 'https://example.com', '2026-09-01')"
    )
    conn.execute(
        "INSERT INTO runs (task_id, arm, model, run_index, timestamp, input_tokens, output_tokens, num_turns, duration_seconds) "
        "VALUES ('LEGACY-01', 'baseline', 'gemini-2.5-pro', 1, '2026-08-01T10:00:00Z', 50000, 5000, 3, 10.0)"
    )
    conn.commit()
    conn.close()

    # Must build payload without crashing
    payload = build_data.build_data_payload(db_path=legacy_db)
    assert payload["has_data"] is False
    assert payload["is_demo_report"] is True
    assert payload["cumulative"]["has_measured_data"] is False
    assert len(payload["runs"]) == 1
    assert payload["runs"][0]["source_kind"] == "unknown"
    assert payload["runs"][0]["evidence_status"] == "unverified"
    assert "is_eligible" not in payload["runs"][0]
    assert payload["runs"][0]["is_comparison_eligible"] is False


def test_processed_runs_and_arm_stats_expose_cache_diagnostics(tmp_path: Path, monkeypatch):
    """processed_runs and ArmStats expose cache diagnostics and contract metadata cleanly (None when absent)."""
    monkeypatch.setattr(build_data, "OPS_DB_PATH", tmp_path / "missing.db")
    db_file = tmp_path / "cache_diag.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    ledger.record_run(
        task_id="DIAG-WITH",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T10:00:00Z",
        input_tokens=10_000,
        output_tokens=1_000,
        cache_read_tokens=2_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        llm_calls_count=6,
        peak_context_tokens=18_000,
        avg_fresh_input_per_call=2_500.0,
        cache_bust_count=2,
        tools_per_llm_call=1.5,
        conn=conn,
    )
    ledger.record_run(
        task_id="DIAG-WITH",
        arm="icm_v3",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T10:01:00Z",
        input_tokens=4_000,
        output_tokens=500,
        cache_read_tokens=6_000,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        llm_calls_count=3,
        peak_context_tokens=9_500,
        avg_fresh_input_per_call=1_200.0,
        cache_bust_count=0,
        tools_per_llm_call=3.0,
        contract_version="icm_v3",
        contract_hash="abc123",
        conn=conn,
    )
    ledger.record_run(
        task_id="DIAG-WITHOUT",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T10:02:00Z",
        input_tokens=5_000,
        output_tokens=500,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    conn.close()

    payload = build_data.build_data_payload(db_path=db_file)

    v3_run = next(r for r in payload["runs"] if r["arm"] == "icm_v3")
    for key in (
        "llm_calls_count",
        "peak_context_tokens",
        "avg_fresh_input_per_call",
        "cache_bust_count",
        "tools_per_llm_call",
        "contract_version",
        "contract_hash",
    ):
        assert key in v3_run
    assert v3_run["llm_calls_count"] == 3
    assert v3_run["peak_context_tokens"] == 9_500
    assert v3_run["avg_fresh_input_per_call"] == 1_200.0
    assert v3_run["cache_bust_count"] == 0
    assert v3_run["tools_per_llm_call"] == 3.0
    assert v3_run["contract_version"] == "icm_v3"
    assert v3_run["contract_hash"] == "abc123"

    tasks_by_id = {t["task_id"]: t for t in payload["tasks"]}
    v3_arm_stats = tasks_by_id["DIAG-WITH"]["arms"]["icm_v3"]
    assert v3_arm_stats["mean_llm_calls"] == 3.0
    assert v3_arm_stats["mean_tools_per_llm_call"] == 3.0
    assert v3_arm_stats["mean_avg_fresh_input_per_call"] == 1_200.0
    assert v3_arm_stats["peak_context_tokens"] == 9_500
    assert v3_arm_stats["total_cache_busts"] == 0

    absent_arm_stats = tasks_by_id["DIAG-WITHOUT"]["arms"]["baseline"]
    assert absent_arm_stats["mean_llm_calls"] is None
    assert absent_arm_stats["mean_tools_per_llm_call"] is None
    assert absent_arm_stats["mean_avg_fresh_input_per_call"] is None
    assert absent_arm_stats["peak_context_tokens"] is None
    assert absent_arm_stats["total_cache_busts"] is None


def test_iteration_lineage_rep06_zero_passes_and_rep05_zero_baseline(tmp_path: Path, monkeypatch):
    """REP-06: cost_per_passing_patch_usd is None on 0 passes; REP-05: delta is None when baseline cost is 0."""
    monkeypatch.setattr(build_data, "OPS_DB_PATH", tmp_path / "missing.db")
    db_file = tmp_path / "rep_edge.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "ev.ndjson"
    ev_file.write_text('{"event": "done"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    # Zero-cost baseline (REP-05)
    ledger.record_run(
        task_id="BENCH-ZERO",
        arm="baseline",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T11:00:00Z",
        input_tokens=0,
        output_tokens=0,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        conn=conn,
    )
    # Passing icm_v3 on zero-cost baseline task
    ledger.record_run(
        task_id="BENCH-ZERO",
        arm="icm_v3",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T11:01:00Z",
        input_tokens=1_000,
        output_tokens=500,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        contract_version="icm_v3",
        conn=conn,
    )
    # Failing icm_v2 run (REP-06: passed_count == 0 even though priced_n_runs == 1)
    ledger.record_run(
        task_id="BENCH-ZERO",
        arm="icm_v2",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T11:02:00Z",
        input_tokens=2_000,
        output_tokens=500,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="failed",
        contract_version="icm_v2",
        conn=conn,
    )
    conn.close()

    payload = build_data.build_data_payload(db_path=db_file)
    lineage = payload["iteration_lineage"]
    assert lineage["has_data"] is True
    by_ver = {v["version"]: v for v in lineage["versions"]}

    # REP-05: baseline matched cost is 0.0 -> deltas must be None
    v3 = by_ver["icm_v3"]
    assert v3["matched_baseline_task_ids"] == ["BENCH-ZERO"]
    assert v3["cost_delta_vs_baseline_pct"] is None
    assert v3["savings_vs_baseline_pct"] is None

    # REP-06: 0 passes -> cost_per_passing_patch_usd must be None (never 0.0)
    v2 = by_ver["icm_v2"]
    assert v2["n_runs"] == 1
    assert v2["passed_count"] == 0
    assert v2["pass_rate"] == 0.0
    assert v2["priced_n_runs"] == 1
    assert v2["mean_cost_usd"] is not None and v2["mean_cost_usd"] > 0
    assert v2["cost_per_passing_patch_usd"] is None


def test_iteration_lineage_empty_placeholder_and_secret_redaction(tmp_path: Path, monkeypatch):
    """Empty DB placeholder includes iteration_lineage and payload sanitization redacts secrets."""
    out_file = tmp_path / "placeholder.json"
    monkeypatch.setenv("AI_LAB_DB_PATH", str(tmp_path / "missing.db"))
    monkeypatch.setenv("AI_LAB_OUTPUT_PATH", str(out_file))
    build_data.main()
    placeholder = json.loads(out_file.read_text(encoding="utf-8"))
    assert placeholder["iteration_lineage"] == {"has_data": False, "versions": [], "contracts": []}

    # Secret/private-path redaction across iteration_lineage contracts and run payload
    monkeypatch.setattr(build_data, "OPS_DB_PATH", tmp_path / "missing_ops.db")
    db_file = tmp_path / "redact.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)
    ev_file = tmp_path / "ev.ndjson"
    ev_file.write_text('{"event":"ok"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()
    ledger.record_run(
        task_id="SEC-1",
        arm="icm_v3",
        model="gemini-2.5-pro",
        run_index=1,
        timestamp="2026-11-22T12:00:00Z",
        input_tokens=1000,
        output_tokens=100,
        source_kind="live",
        evidence_status="verified",
        evidence_ref=str(ev_file),
        evidence_hash=ev_hash,
        verification_status="passed",
        notes=r"C:\Users\PrivatePerson\secret.txt ghp_1234567890abcdef1234567890abcdef12345678",
        conn=conn,
    )
    conn.close()

    monkeypatch.setattr(
        build_data,
        "load_contract_registry",
        lambda: {
            "icm_v3": {
                "id": "icm_v3",
                "hypothesis": "Path /home/secretuser/repo key sk-ant-api03-abcdef1234567890abcdef12345678",
                "changes_from_prev": [r"C:\Users\PrivatePerson\notes"],
                "parent_version": "icm_v2",
                "execution_strategy": "single_session",
            }
        },
    )
    dumped = json.dumps(build_data.build_data_payload(db_path=db_file))
    assert "PrivatePerson" not in dumped
    assert "secretuser" not in dumped
    assert "ghp_1234567890" not in dumped
    assert "sk-ant-api03" not in dumped
    assert "[REDACTED_SECRET]" in dumped


def test_export_data_compact_json_without_duplicate_blocks(tmp_path: Path):
    """export_data writes compact JSON and omits cumulative.tasks and campaign.all_attempts."""
    db_file = tmp_path / "compact_export.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)

    ev_file = tmp_path / "compact_ev.ndjson"
    ev_file.write_text('{"event": "start"}\n{"event": "complete"}\n', encoding="utf-8")
    ev_hash = hashlib.sha256(ev_file.read_bytes()).hexdigest()

    for arm, inp, out in (("baseline", 10_000, 1_000), ("icm", 5_000, 500)):
        ledger.record_run(
            task_id="TASK-COMPACT",
            arm=arm,
            model="gemini-2.5-pro",
            run_index=1,
            timestamp="2026-11-22T12:00:00Z",
            input_tokens=inp,
            output_tokens=out,
            source_kind="live",
            evidence_status="verified",
            evidence_ref=str(ev_file),
            evidence_hash=ev_hash,
            verification_status="passed",
            conn=conn,
        )
    conn.close()

    out_file = tmp_path / "data.json"
    build_data.export_data(output_file=out_file, db_path=db_file)
    raw_text = out_file.read_text(encoding="utf-8")

    # Compact serialization: no indent=2 pretty-printing
    assert "\n  " not in raw_text
    assert "\n" not in raw_text

    exported = json.loads(raw_text)
    assert raw_text == json.dumps(exported, separators=(",", ":"))

    # Duplicate arrays and unused top-level blocks stripped while preserving top-level tasks
    assert "tasks" in exported and len(exported["tasks"]) == 1
    assert "cumulative" in exported and "tasks" not in exported["cumulative"]
    assert "campaign" not in exported
    assert "timeline" not in exported

    with_campaign = build_data.build_data_payload(db_path=db_file, include_campaign=True)
    assert "campaign" in with_campaign and with_campaign["campaign"] is not None
    assert "all_attempts" not in with_campaign["campaign"]
    assert "by_task" not in with_campaign["campaign"]
    assert "campaign_id" in with_campaign["campaign"]
    assert "status" in with_campaign["campaign"]
    assert "total_scheduled" in with_campaign["campaign"]

    # Reconstruct each task record, including task-only metadata and fields
    # omitted from the task copy, then compare with the uncompressed ledger API.
    top_runs = {r["id"]: r for r in exported["runs"]}
    for run in top_runs.values():
        assert "is_eligible" not in run
        assert "reporting_category" not in run

    def restore(ref):
        if isinstance(ref, int):
            return top_runs[ref]
        run_id, overrides, removed = ref
        return {k: v for k, v in {**top_runs[run_id], **overrides}.items() if k not in removed}

    task_entry = exported["tasks"][0]
    for arm_stats in task_entry["arms"].values():
        assert arm_stats["runs"]
        arm_stats["runs"] = [restore(ref) for ref in arm_stats["runs"]]
    task_entry["excluded_runs"] = [restore(ref) for ref in task_entry["excluded_runs"]]

    summary = ledger.task_summary("TASK-COMPACT", db_path=db_file)
    assert all(isinstance(r, dict) for r in summary["arms"]["baseline"]["runs"])
    cum = ledger.cumulative_savings(db_path=db_file)
    expected_tasks = build_data.sanitize_export_payload(cum["tasks"])
    for expected_task in expected_tasks:
        for arm_stats in expected_task["arms"].values():
            for run in arm_stats.get("runs", []):
                run.pop("is_eligible", None)
                run.pop("reporting_category", None)
        for run in expected_task.get("excluded_runs", []):
            run.pop("is_eligible", None)
            run.pop("reporting_category", None)
    assert exported["tasks"] == expected_tasks
    for run in task_entry["arms"]["baseline"]["runs"]:
        assert run["provenance_valid"] is True
        assert "provenance_valid" not in top_runs[run["id"]]


def test_export_rejects_key_collisions_and_redacts_tuple_items():
    import pytest

    with pytest.raises(ValueError, match="collide after redaction"):
        build_data.sanitize_export_payload({"/home/alice/x": 1, "/home/bob/x": 2})
    result = build_data.sanitize_export_payload({"values": ("/home/alice/test",)})
    assert result["values"] == (".../test",)


def test_sanitizer_reuses_equal_but_distinct_clean_strings_and_containers():
    # A decoder or database can produce equal strings which are not the same object.
    first, second = (bytearray(b"repeated safe field").decode() for _ in range(2))
    assert first == second and first is not second
    clean = [{first: [first]}, {second: [second]}]
    assert build_data.sanitize_export_payload(clean) is clean

    # Actual redactions must still propagate even after a cache hit.
    private = [bytearray(b"/home/alice/private.txt").decode() for _ in range(2)]
    mixed = {"clean": clean, "paths": tuple(private)}
    result = build_data.sanitize_export_payload(mixed)
    assert result["clean"] is clean
    assert result["paths"] == (".../private.txt", ".../private.txt")
    assert mixed["paths"] == tuple(private)

    # An unchanged key can collide with a transformed key in either order.
    import pytest

    for keys in ([".../private.txt", private[0]], [private[0], ".../private.txt"]):
        with pytest.raises(ValueError, match="collide after redaction"):
            build_data.sanitize_export_payload(dict.fromkeys(keys))


def test_redaction_does_not_use_custom_string_equality_on_cache_hits():
    class AlwaysEqual(str):
        __hash__ = str.__hash__

        def __eq__(self, other):
            return True

    value = AlwaysEqual("/home/alice/private.txt")
    sanitized = build_data.sanitize_export_payload([value, value])
    assert json.dumps(sanitized) == '[".../private.txt", ".../private.txt"]'
