"""Unit tests verifying deploy-dashboard.yml is gated on CI workflow_run completion."""

from pathlib import Path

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
    ci = _load_yaml(CI_WORKFLOW_PATH)["jobs"]["verify-stack"]["steps"]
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
    assert set(ci_jobs) == {"verify-stack"}
    assert ci_jobs["verify-stack"]["timeout-minutes"] == 15
    assert pages_jobs["build"]["timeout-minutes"] == 10
    assert pages_jobs["deploy"]["timeout-minutes"] == 5
