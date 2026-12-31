"""Offline checks for benchmark revisions and historical campaign isolation."""

import json
import shutil

import pytest

import campaign
import runner


@pytest.mark.parametrize("number", ["024", "026", "031"])
def test_planner_uses_installed_contract_and_preserves_explicit_history(number):
    task = f"BENCH-{number}"
    for spec in [task, {"task_id": task}]:
        plan = campaign.plan_campaign([spec])
        assert plan.tasks[0]["task_version"] == "2.0.0"
        assert plan.verify_integrity()
        preview = campaign.execute_campaign_batch(plan, dry_run=True)
        assert {row["task_version"] for row in preview["execution_plan"]} == {"2.0.0"}
        for slot in plan.slots:
            assert json.loads(slot.to_ledger_run()["notes"])["task_version"] == "2.0.0"

    old = campaign.plan_campaign([{"task_id": task, "task_version": "1.0.0"}])
    assert campaign.CampaignManifest.from_json(old.to_json()).verify_integrity()
    with pytest.raises(ValueError, match="task version mismatch"):
        campaign.execute_campaign_batch(
            old, run_callable=lambda **kw: pytest.fail("unexpected dispatch")
        )


def test_campaign_rejects_unversioned_history_for_a_revised_slot():
    plan = campaign.plan_campaign(["BENCH-026"])
    run = plan.slots[0].to_ledger_run()
    run["id"] = 42
    report = campaign.generate_campaign_report(manifest=plan, runs=[run])
    assert not report["reconciliation_issues"]["mismatched_runs"]

    notes = json.loads(run["notes"])
    del notes["task_version"]
    run["notes"] = json.dumps(notes)
    report = campaign.generate_campaign_report(manifest=plan, runs=[run])
    mismatches = report["reconciliation_issues"]["mismatched_runs"]
    assert [row["run_id"] for row in mismatches] == [42]


def test_campaign_differences_never_pair_different_revisions():
    assert runner.benchmark_version("BENCH-001") == "1.0.0"
    plan = campaign.plan_campaign(["BENCH-024"])
    for slot in plan.slots:
        slot.input_tokens = 10
        slot.output_tokens = 5
        slot.cost_status = "usage_estimate"
        slot.cost_usd = 1.0
        slot.status = "completed"
        slot.verification_status = "passed"

    def pairs():
        stats = campaign._compute_savings_and_pairs(
            plan.slots, {"baseline": {}, "icm": {}}
        )
        return stats["paired_differences"]["complete_pairs_count"]

    assert pairs() == 1
    plan.slots[0].task_version = "1.0.0"
    assert not plan.verify_integrity()
    assert pairs() == 0


@pytest.mark.parametrize(
    ("task", "module", "before", "after", "check"),
    [
        (
            "024",
            "scheduler",
            "progressed = True",
            "progressed = True\n                break",
            "scheduler_checks",
        ),
        (
            "026",
            "memtable",
            "return sum(entry.value is not TOMBSTONE for entry in self._entries.values())",
            "return len(self._entries)",
            "memtable_checks",
        ),
        ("026", "store", "if not entries:", "if not len(self.mem):", "store_checks"),
        (
            "031",
            "merge3",
            "return text, conflicts",
            'return text, [{"ours": a, "theirs": b} for a, b in conflicts]',
            "merge3_checks",
        ),
    ],
)
def test_grader_rejects_wrong_interpretation(
    tmp_path, task, module, before, after, check
):
    root = runner.WORKSPACE_ROOT / "benchmarks" / f"BENCH-{task}"
    workspace = tmp_path / "candidate"
    shutil.copytree(
        root / "reference", workspace, ignore=shutil.ignore_patterns("__pycache__")
    )
    target = workspace / f"{module}.py"
    source = target.read_text(encoding="utf-8")
    assert source.count(before) == 1
    target.write_text(source.replace(before, after), encoding="utf-8")
    result = runner.ProtectedEvaluator(root / "evaluator").evaluate_workspace(workspace)
    assert result.verification_status == "failed"
    assert check in result.output, result.output
