import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
EVIDENCE_DIR = ROOT / "experiments" / "evidence"


def test_evidence_gitattributes_unset(tmp_path):
    """TSK-017: Git must never translate evidence bytes, even with autocrlf enabled."""
    paths = sorted(
        os.fsencode(p.relative_to(ROOT).as_posix())
        for p in EVIDENCE_DIR.glob("*.ndjson")
    )
    assert paths, "Expected at least one evidence file"

    # Use repository rules, not a developer's index, info/attributes or global overrides.
    # An isolated Git directory also allows this check to run from a source archive.
    git_dir = tmp_path / "attrs.git"
    subprocess.run(
        ["git", "init", "--quiet", "--bare", "--template=", str(git_dir)],
        cwd=ROOT,
        check=True,
    )
    result = subprocess.run(
        [
            "git",
            f"--git-dir={git_dir}",
            f"--work-tree={ROOT}",
            "-c",
            f"core.attributesFile={os.devnull}",
            "check-attr",
            "-z",
            "--stdin",
            "text",
        ],
        cwd=ROOT,
        env={**os.environ, "GIT_ATTR_NOSYSTEM": "1"},
        input=b"\0".join(paths) + b"\0",
        capture_output=True,
        check=True,
    )
    fields = result.stdout.split(b"\0")
    assert fields.pop() == b"", "Expected NUL-terminated Git attribute records"
    for name, path, attr, value in zip(
        paths, fields[::3], fields[1::3], fields[2::3], strict=True
    ):
        assert (path, attr, value) == (name, b"text", b"unset"), os.fsdecode(name)


def test_evidence_files_no_crlf():
    """Verify that all evidence ndjson files contain pure LF line endings."""
    if not EVIDENCE_DIR.exists():
        pytest.skip("No evidence directory found")
    ndjson_files = list(EVIDENCE_DIR.glob("*.ndjson"))
    assert len(ndjson_files) > 0, "Expected at least one evidence file"
    for file_path in ndjson_files:
        content = file_path.read_bytes()
        assert b"\r\n" not in content, f"CRLF detected in {file_path}"
