import threading
import pytest

from scripts import evaluate_all_quality as eaq
from scripts.evaluate_all_quality import _load_db_verdicts, evaluate_all
from scripts.ledger import record_run


@pytest.mark.parametrize("older_icm", [False, True])
def test_load_db_verdicts_uses_latest_lite_verification(tmp_path, older_icm):
    db = tmp_path / "verdicts.db"
    runs = [("baseline", "failed")]
    if older_icm:
        runs.append(("icm", "failed"))
    runs.append(("icm_lite", "passed"))
    for index, (arm, status) in enumerate(runs):
        record_run(
            task_id="EXP-001",
            arm=arm,
            model="gemini-2.5-pro",
            run_index=1,
            timestamp=f"2026-09-09T17:0{index}:00+00:00",
            input_tokens=1,
            output_tokens=1,
            source_kind="live",
            verification_status=status,
            db_path=db,
        )

    assert _load_db_verdicts(db) == {
        ("EXP-001", "baseline"): False,
        ("EXP-001", "governed"): True,
    }


def test_evaluate_all_runs_pytest_targets_concurrently_and_preserves_order(
    tmp_path, monkeypatch
):
    """Regression test: evaluate_all runs independent pytest targets concurrently and preserves EXP-001..011 order."""
    missing_db = tmp_path / "does_not_exist.db"
    barrier = threading.Barrier(2, timeout=2.0)
    lock = threading.Lock()
    call_count = 0
    active = 0
    max_concurrent = 0
    invoked_targets = []

    def fake_run_pytest(target, cwd, pythonpath=None):
        nonlocal call_count, active, max_concurrent
        with lock:
            idx = call_count
            call_count += 1
            active += 1
            max_concurrent = max(max_concurrent, active)
            invoked_targets.append(str(target))
        try:
            # Fails immediately with BrokenBarrierError if execution reverts to serial.
            if idx < 2:
                barrier.wait()
            return True
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(eaq, "_run_pytest_target", fake_run_pytest)

    report = evaluate_all(db_path=missing_db, max_workers=4)

    assert max_concurrent >= 2, (
        "Expected concurrent execution of independent pytest targets"
    )
    assert len(invoked_targets) >= 4
    task_ids = [row["task_id"] for row in report["tasks"]]
    assert task_ids[:4] == ["EXP-001", "EXP-002", "EXP-003", "EXP-004"]
    assert task_ids == sorted(task_ids, key=lambda tid: int(tid.split("-")[1]))
    assert report["quality_ci"]["sample_count"] == len(task_ids)


def test_evaluate_all_rejects_invalid_max_workers(tmp_path):
    with pytest.raises(ValueError, match="max_workers"):
        evaluate_all(db_path=tmp_path / "missing.db", max_workers=0)
