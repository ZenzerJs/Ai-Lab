"""Run actionlint on GitHub Actions workflow files using local binary or pinned Docker image."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ACTIONLINT_IMAGE = "rhysd/actionlint:1.7.7@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9"
REPO_ROOT = Path(__file__).resolve().parents[1]


def normalize_args(args: list[str], repo_root: Path = REPO_ROOT) -> list[str]:
    """Only allow repository workflow files, not options or paths outside the workflow tree."""
    workflows = repo_root / ".github" / "workflows"
    normalized: list[str] = []
    for arg in args:
        candidate = (repo_root / arg).resolve()
        if candidate.parent != workflows or candidate.suffix not in {".yml", ".yaml"}:
            raise ValueError(f"not a repository workflow file: {arg}")
        normalized.append(candidate.relative_to(repo_root).as_posix())
    return normalized


def build_command(args: list[str], repo_root: Path = REPO_ROOT) -> list[str] | None:
    """Build the actionlint invocation using a local binary or pinned Docker image."""
    normalized = normalize_args(args, repo_root)
    actionlint_bin = shutil.which("actionlint")
    if actionlint_bin:
        return [actionlint_bin, *normalized]

    docker_bin = shutil.which("docker")
    if docker_bin:
        return [
            docker_bin,
            "run",
            "--rm",
            "--network=none",
            "--read-only",
            "-v",
            f"{repo_root}:/repo:ro",
            "-w",
            "/repo",
            ACTIONLINT_IMAGE,
            *normalized,
        ]

    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        cmd = build_command(args)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if cmd is None:
        print(
            "Error: neither 'actionlint' nor 'docker' was found on PATH.\n"
            f"Install actionlint locally or run Docker with {ACTIONLINT_IMAGE} to lint .github/workflows/ files.",
            file=sys.stderr,
        )
        return 1

    completed = subprocess.run(cmd, cwd=REPO_ROOT, check=False)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
