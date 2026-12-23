"""Run actionlint on GitHub Actions workflow files using local binary or pinned Docker image."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ACTIONLINT_IMAGE = "rhysd/actionlint:1.7.7"
REPO_ROOT = Path(__file__).resolve().parents[1]


def normalize_args(args: list[str], repo_root: Path = REPO_ROOT) -> list[str]:
    """Convert file paths to repo-relative POSIX paths while preserving CLI flags."""
    normalized: list[str] = []
    for arg in args:
        if arg.startswith("-"):
            normalized.append(arg)
            continue
        candidate = Path(arg)
        resolved = candidate.resolve() if candidate.is_absolute() else (repo_root / candidate).resolve()
        try:
            normalized.append(resolved.relative_to(repo_root).as_posix())
        except ValueError:
            normalized.append(arg.replace("\\", "/"))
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
            "-v",
            f"{repo_root}:/repo",
            "-w",
            "/repo",
            ACTIONLINT_IMAGE,
            *normalized,
        ]

    return None


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cmd = build_command(args)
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
