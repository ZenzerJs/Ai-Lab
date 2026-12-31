"""File selection and ordering are part of the persisted workspace digest."""

import hashlib
import os
from pathlib import Path

import pytest

import runner


def assert_tree(root, names):
    paths = sorted(root / name for name in names)
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\x00")
        digest.update(path.read_bytes() + b"\x00")
    assert runner._hash_directory_tree(root) == digest.hexdigest()
    return [path.relative_to(root).as_posix() for path in paths]


def test_workspace_walk_prunes_without_changing_scope_or_digest(tmp_path, monkeypatch):
    # Root's own name does not exclude all of its contents. Only relative parts count.
    root = tmp_path / "__pycache__"
    included = [
        "a/sub",
        "a.txt",
        ".env.example",
        ".pyc",
        "plain",
        "foo.pyc/kept",
        ".github/workflow",
    ]
    excluded = [
        "pkg/__pycache__/nested/x",
        ".git/objects/a",
        "pkg/.pytest_cache/a",
        "ignored.pyo",
        "x.pyc",
        "pkg/.git",
    ]
    for i, name in enumerate(included + excluded):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([i, 0, 255]))
    if hasattr(os, "mkfifo"):
        os.mkfifo(root / "not-a-file")

    visited = set()
    scandir = os.scandir

    def track(path):
        visited.add(Path(path).relative_to(root).as_posix())
        return scandir(path)

    monkeypatch.setattr(os, "scandir", track)
    wanted = assert_tree(root, included)
    assert list(runner._tree_files(root)) == wanted
    assert not any(
        {".git", ".pytest_cache", "__pycache__"}.intersection(Path(name).parts)
        for name in visited
    )


def test_workspace_walk_keeps_file_links_but_not_directory_links(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "target").write_text("same")
    outside = tmp_path / "outside"
    outside.write_text("different")
    try:
        (root / "alias").symlink_to(root / "target")
        (root / "outside-link").symlink_to(outside)
        (root / "loop").symlink_to(root, target_is_directory=True)
        (root / "missing-link").symlink_to(root / "missing")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"file symlinks unavailable: {exc}")
    # Hash and scope historically differ on external-file symlinks: preserve that contract.
    assert_tree(root, ["alias", "outside-link", "target"])
    assert list(runner._tree_files(root)) == ["alias", "target"]
