"""Unit tests verifying actionlint CI step, pre-commit hook, and workflow lint runner."""

from pathlib import Path

import yaml

from scripts import lint_workflows

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
PRE_COMMIT_CONFIG_PATH = REPO_ROOT / ".pre-commit-config.yaml"


def _load_yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_ci_workflow_runs_pinned_actionlint_immediately_after_checkout():
    ci_workflow = _load_yaml(CI_WORKFLOW_PATH)
    steps = ci_workflow["jobs"]["verify-stack"]["steps"]

    assert steps[0]["uses"].startswith("actions/checkout@")
    actionlint_step = steps[1]
    assert actionlint_step["uses"] == "docker://rhysd/actionlint:1.7.7"
    assert not actionlint_step.get("continue-on-error", False)


def test_pre_commit_config_has_workflow_scoped_actionlint_hook():
    config = _load_yaml(PRE_COMMIT_CONFIG_PATH)
    hooks = [hook for repo in config["repos"] for hook in repo["hooks"]]
    actionlint_hooks = [hook for hook in hooks if hook["id"] == "actionlint"]

    assert len(actionlint_hooks) == 1
    hook = actionlint_hooks[0]
    assert hook["files"] == r"^\.github/workflows/.*\.ya?ml$"
    assert hook["entry"] == "python scripts/lint_workflows.py"
    assert hook["language"] == "system"


def test_lint_workflows_uses_local_actionlint_when_available(monkeypatch):
    monkeypatch.setattr(
        lint_workflows.shutil,
        "which",
        lambda name: "/usr/local/bin/actionlint" if name == "actionlint" else None,
    )
    cmd = lint_workflows.build_command([".github/workflows/ci.yml"])
    assert cmd == ["/usr/local/bin/actionlint", ".github/workflows/ci.yml"]


def test_lint_workflows_falls_back_to_pinned_docker_image(monkeypatch):
    monkeypatch.setattr(
        lint_workflows.shutil,
        "which",
        lambda name: "/usr/bin/docker" if name == "docker" else None,
    )
    cmd = lint_workflows.build_command([str(CI_WORKFLOW_PATH)])
    assert cmd == [
        "/usr/bin/docker",
        "run",
        "--rm",
        "-v",
        f"{REPO_ROOT}:/repo",
        "-w",
        "/repo",
        "rhysd/actionlint:1.7.7",
        ".github/workflows/ci.yml",
    ]


def test_lint_workflows_exits_nonzero_when_no_runner_available(monkeypatch, capsys):
    monkeypatch.setattr(lint_workflows.shutil, "which", lambda _name: None)
    rc = lint_workflows.main([".github/workflows/ci.yml"])
    captured = capsys.readouterr()

    assert rc == 1
    assert "actionlint" in captured.err
    assert "rhysd/actionlint:1.7.7" in captured.err
