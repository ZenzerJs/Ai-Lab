"""Unit tests verifying deploy-dashboard.yml is gated on CI workflow_run completion."""

import itertools
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
DEPLOY_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "deploy-dashboard.yml"


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _get_triggers(workflow: dict) -> dict:
    # PyYAML 1.1 parses bare `on:` as boolean True
    return workflow.get("on") or workflow.get(True) or {}


def _action_steps(steps: list[dict], action: str) -> list[dict]:
    return [step for step in steps if step.get("uses", "").partition("@")[0] == action]


def test_deploy_workflow_triggers_on_ci_workflow_run_not_push():
    ci_workflow = _load_yaml(CI_WORKFLOW_PATH)
    deploy_workflow = _load_yaml(DEPLOY_WORKFLOW_PATH)
    triggers = _get_triggers(deploy_workflow)

    assert "push" not in triggers, (
        "deploy-dashboard.yml must not trigger directly on push"
    )
    assert "workflow_dispatch" in triggers, (
        "workflow_dispatch trigger must be preserved"
    )
    assert "workflow_run" in triggers, (
        "deploy-dashboard.yml must trigger on workflow_run"
    )

    wf_run = triggers["workflow_run"]
    assert wf_run["workflows"] == [ci_workflow["name"]]
    assert wf_run["types"] == ["completed"]
    assert wf_run["branches"] == ["main"]


def test_deploy_workflow_preserves_least_privilege_and_concurrency():
    deploy_workflow = _load_yaml(DEPLOY_WORKFLOW_PATH)

    assert deploy_workflow["permissions"] == {"contents": "read"}
    assert deploy_workflow["concurrency"] == {
        "group": "pages",
        "cancel-in-progress": False,
    }
    assert deploy_workflow["jobs"]["deploy"]["permissions"] == {
        "pages": "write",
        "id-token": "write",
    }
    assert deploy_workflow["jobs"]["deploy"]["environment"]["name"] == "github-pages"


def test_deploy_workflow_gates_build_checks_out_verified_sha_and_verifies_tip():
    deploy_workflow = _load_yaml(DEPLOY_WORKFLOW_PATH)
    build_job = deploy_workflow["jobs"]["build"]
    deploy_job = deploy_workflow["jobs"]["deploy"]

    assert " ".join(build_job["if"].split()) == (
        "(github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main') || "
        "(github.event_name == 'workflow_run' && "
        "github.event.workflow_run.event == 'push' && "
        "github.event.workflow_run.conclusion == 'success' && "
        "github.event.workflow_run.head_branch == 'main' && "
        "github.event.workflow_run.head_repository.full_name == github.repository && "
        "github.event.workflow_run.head_sha != '')"
    )

    steps = build_job["steps"]
    checkout_step = steps[0]
    assert _action_steps(steps, "actions/checkout") == [checkout_step]
    assert checkout_step["with"]["ref"] == (
        "${{ github.event_name == 'workflow_run' && "
        "github.event.workflow_run.head_sha || github.sha }}"
    )

    tip_steps = [s for s in steps if s.get("id") == "tip_check"]
    assert len(tip_steps) == 1
    tip_step = tip_steps[0]
    assert tip_step["if"] == "github.event_name == 'workflow_run'"
    assert tip_step["env"]["HEAD_SHA"] == "${{ github.event.workflow_run.head_sha }}"
    assert "origin/main" in tip_step["run"]
    assert "is_current=false" in tip_step["run"]
    assert "is_current=true" in tip_step["run"]

    assert build_job["outputs"]["should_deploy"] == (
        "${{ github.event_name == 'workflow_dispatch' || "
        "steps.tip_check.outputs.is_current == 'true' }}"
    )
    assert deploy_job["needs"] == "build"
    assert deploy_job["if"] == "needs.build.outputs.should_deploy == 'true'"


def test_deploy_workflow_preserves_dashboard_build_and_pages_steps():
    deploy_workflow = _load_yaml(DEPLOY_WORKFLOW_PATH)
    build_steps = deploy_workflow["jobs"]["build"]["steps"]
    deploy_steps = deploy_workflow["jobs"]["deploy"]["steps"]

    run_cmds = [s.get("run", "") for s in build_steps]
    assert any("python dashboard/build_data.py" in cmd for cmd in run_cmds)
    assert any(cmd.strip() == "npm ci" for cmd in run_cmds)

    vite_steps = [s for s in build_steps if s.get("run", "").strip() == "npm run build"]
    assert len(vite_steps) == 1
    assert vite_steps[0]["working-directory"] == "dashboard"
    assert vite_steps[0]["env"]["VITE_BASE_PATH"] == "/Ai-Lab/"

    upload_steps = _action_steps(build_steps, "actions/upload-pages-artifact")
    assert len(upload_steps) == 1
    assert upload_steps[0]["with"]["path"] == "dashboard/dist"
    assert "steps.tip_check.outputs.is_current == 'true'" in upload_steps[0]["if"]

    assert len(_action_steps(deploy_steps, "actions/deploy-pages")) == 1


def test_deploy_workflow_matches_ci_toolchain():
    jobs = _load_yaml(CI_WORKFLOW_PATH)["jobs"]
    ci = [step for job in jobs.values() for step in job.get("steps", [])]
    deploy = _load_yaml(DEPLOY_WORKFLOW_PATH)["jobs"]["build"]["steps"]
    for action, with_keys in (
        ("actions/checkout", ()),
        ("actions/setup-python", ("python-version", "cache")),
        ("actions/setup-node", ("node-version",)),
    ):
        ci_steps = _action_steps(ci, action)
        deploy_steps = _action_steps(deploy, action)
        assert ci_steps and len(deploy_steps) == 1
        deploy_step = deploy_steps[0]
        assert "@" in deploy_step["uses"]
        assert {step["uses"] for step in ci_steps} == {deploy_step["uses"]}
        for key in with_keys:
            assert {step["with"][key] for step in ci_steps} == {
                deploy_step["with"][key],
            }


def test_workflow_job_timeouts_leave_deployment_in_the_separate_workflow():
    ci_jobs = _load_yaml(CI_WORKFLOW_PATH)["jobs"]
    pages_jobs = _load_yaml(DEPLOY_WORKFLOW_PATH)["jobs"]
    assert {key: job["timeout-minutes"] for key, job in ci_jobs.items()} == {
        "snapshot-guard": 5,
        "python-unit": 10,
        "python-integration": 10,
        "dashboard": 10,
        "verify-stack": 5,
    }
    assert pages_jobs["build"]["timeout-minutes"] == 10
    assert pages_jobs["deploy"]["timeout-minutes"] == 5


def test_ci_parallel_worker_graph_and_current_main_contract():
    workflow = _load_yaml(CI_WORKFLOW_PATH)
    assert workflow["name"] == "CI & Governance Checks"
    assert _get_triggers(workflow) == {
        "push": {"branches": ["main"]},
        "pull_request": {
            "branches": ["main"],
            "types": [
                "opened",
                "synchronize",
                "reopened",
                "labeled",
                "unlabeled",
            ],
        },
    }
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"] == {
        "group": "ci-${{ github.workflow }}-${{ github.event.pull_request.number || github.run_id }}",
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }
    jobs = workflow["jobs"]
    workers = ["snapshot-guard", "python-unit", "python-integration", "dashboard"]
    assert jobs["verify-stack"]["if"] == "always()"
    assert jobs["verify-stack"]["needs"] == workers
    assert all("needs" not in jobs[job] for job in workers)
    assert jobs["snapshot-guard"]["if"] == "github.event_name == 'pull_request'"
    assert all("if" not in jobs[job] for job in workers[1:])
    for worker in ("snapshot-guard", "dashboard"):
        assert (
            _action_steps(jobs[worker]["steps"], "actions/checkout")[0]["with"][
                "fetch-depth"
            ]
            == 0
        )
    for worker in workers[1:]:
        install = next(
            x
            for x in jobs[worker]["steps"]
            if x["name"] == "Install Python Dependencies"
        )
        assert install["run"] == "pip install -r requirements.txt"
    integration = next(
        x["run"]
        for x in jobs["python-integration"]["steps"]
        if x["name"] == "Test Dry-Run A/B Benchmark & Ledger"
    )
    assert '--dry-run --db "$RUNNER_TEMP/ci_mock_usage.db"' in integration
    assert 'summary MOCK-001 --db "$RUNNER_TEMP/ci_mock_usage.db"' in integration
    dashboard = {step["name"]: step for step in jobs["dashboard"]["steps"]}
    assert "npm run typecheck" in dashboard["Test Dashboard Arm Compatibility"]["run"]
    assert "npm test" in dashboard["Test Dashboard Arm Compatibility"]["run"]
    assert dashboard["Test Dashboard Arm Compatibility"]["env"]["FORMAT_BASE"] == (
        "${{ github.event.pull_request.base.sha || github.event.before }}"
    )
    assert list(dashboard).index("Test Dashboard Arm Compatibility") < list(
        dashboard
    ).index("Build Dashboard Data & Compile Vite App")


def test_ci_aggregator_fail_closed_for_all_job_results():
    cancellation, step = _load_yaml(CI_WORKFLOW_PATH)["jobs"]["verify-stack"]["steps"]
    assert cancellation == {
        "name": "Fail Cancelled Workflow",
        "if": "cancelled()",
        "shell": "bash",
        "run": "exit 1",
    }
    assert step["if"] == "always()"
    assert step["shell"] == "bash"
    assert step["env"] == {
        "CI_EVENT_NAME": "${{ github.event_name }}",
        "SNAPSHOT_GUARD_RESULT": "${{ needs.snapshot-guard.result }}",
        "PYTHON_UNIT_RESULT": "${{ needs.python-unit.result }}",
        "PYTHON_INTEGRATION_RESULT": "${{ needs.python-integration.result }}",
        "DASHBOARD_RESULT": "${{ needs.dashboard.result }}",
    }
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash not available to execute workflow shell")
    keys = list(step["env"])
    base = {key: val for key, val in os.environ.items() if key not in keys}
    assert (
        subprocess.run([bash, "-c", cancellation["run"]], check=False).returncode != 0
    )
    cases = ("success", "failure", "cancelled", "skipped", "", None)
    # Every single worker outcome, every pair of non-success worker outcomes,
    # missing or unknown events. The explicit cancellation step above handles
    # a cancelled workflow even if worker results happen to be success.
    for event, expected_snapshot in [("pull_request", "success"), ("push", "skipped")]:
        normal = [event, expected_snapshot, "success", "success", "success"]
        candidates = [normal]
        for index in range(1, 5):
            for value in cases:
                altered = normal.copy()
                altered[index] = value
                candidates.append(altered)
        for left, right in itertools.combinations(range(1, 5), 2):
            altered = normal.copy()
            altered[left], altered[right] = "cancelled", "skipped"
            candidates.append(altered)
        for value in ("", None, "schedule"):
            altered = normal.copy()
            altered[0] = value
            candidates.append(altered)
        for values in candidates:
            env = {**base, **{k: v for k, v in zip(keys, values) if v is not None}}
            proc = subprocess.run(
                [bash, "-eo", "pipefail", "-c", step["run"]],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            expected = values == normal
            assert (proc.returncode == 0) is expected, (
                values,
                proc.stdout,
                proc.stderr,
            )


@pytest.mark.parametrize(
    "changed,labels,base_mode,expected",
    [
        (False, "[]", "valid", True),
        (True, "[]", "valid", False),
        (True, '["data-publish"]', "valid", True),
        (True, '["not-data-publish"]', "valid", False),
        (True, '"data-publish"', "valid", False),
        (True, '["data-publish"', "valid", False),
        (False, "[]", "missing", False),
        (False, "[]", "unknown", False),
        (False, "[]", "not_ancestor", False),
    ],
)
def test_snapshot_guard_fails_closed_on_history_or_label_error(
    tmp_path, changed, labels, base_mode, expected
):
    bash = shutil.which("bash")
    git = shutil.which("git")
    if bash is None or git is None:
        pytest.skip("bash/git not available")

    def g(*args):
        return subprocess.check_output([git, *args], cwd=tmp_path, text=True).strip()

    g("init", "-q")
    g("config", "user.email", "test@example.invalid")
    g("config", "user.name", "CI Test")
    (tmp_path / "dashboard/public").mkdir(parents=True)
    data = tmp_path / "dashboard/public/data.json"
    data.write_text("{}")
    g("add", ".")
    g("commit", "-qm", "base")
    base = g("rev-parse", "HEAD")
    if changed:
        data.write_text('{"changed":true}')
    else:
        (tmp_path / "unrelated").write_text("unrelated")
    g("add", ".")
    g("commit", "-qm", "head")
    if base_mode == "not_ancestor":
        g("checkout", "-q", "--detach", base)
        (tmp_path / "other").write_text("other")
        g("add", ".")
        g("commit", "-qm", "other")
        sibling = g("rev-parse", "HEAD")
        g("checkout", "-q", "-")
        base = sibling
    elif base_mode == "missing":
        base = ""
    elif base_mode == "unknown":
        base = "f" * 40
    step = _load_yaml(CI_WORKFLOW_PATH)["jobs"]["snapshot-guard"]["steps"][1]
    assert step["shell"] == "bash"
    assert step["env"]["PR_BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"
    result = subprocess.run(
        [bash, "-eo", "pipefail", "-c", step["run"]],
        cwd=tmp_path,
        env={**os.environ, "PR_BASE_SHA": base, "PR_LABELS": labels},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) is expected, (result.stdout, result.stderr)
