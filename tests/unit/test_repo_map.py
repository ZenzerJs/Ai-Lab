"""Unit tests for lazy AST parsing and incremental token pruning in scripts/repo_map.py."""

import re
import sys
import time
from pathlib import Path
from typing import List, Tuple

import pytest
import tiktoken

import complexity_router
import repo_map


class _CountingEncoder:
    """Spy wrapper around a tiktoken encoding tracking encode calls and total chars encoded."""

    def __init__(self, enc):
        self._enc = enc
        self.encode_calls = 0
        self.total_chars_encoded = 0
        self.max_single_call_chars = 0

    def encode(self, text: str, *args, **kwargs):
        self.encode_calls += 1
        n = len(text)
        self.total_chars_encoded += n
        if n > self.max_single_call_chars:
            self.max_single_call_chars = n
        return self._enc.encode(text, *args, **kwargs)

    def decode(self, tokens, *args, **kwargs):
        return self._enc.decode(tokens, *args, **kwargs)


def _write_sample_module(path: Path, index: int) -> None:
    path.write_text(
        f'"""Module {index} service utilities."""\n'
        f"class Service{index}:\n"
        f'    """Service {index} handler."""\n'
        f"    def process_{index}(self, payload: dict, retries: int = 3) -> dict:\n"
        f'        """Process payload for service {index}."""\n'
        f"        return payload\n"
        f"    def validate_{index}(self, payload: dict) -> bool:\n"
        f"        return bool(payload)\n",
        encoding="utf-8",
    )


def test_build_compact_repo_map_parses_files_lazily(tmp_path, monkeypatch):
    """Only the top-ranked files needed to fill the token budget should be AST-parsed."""
    num_files = 120
    for i in range(num_files):
        _write_sample_module(tmp_path / f"mod_{i:03d}.py", i)

    parsed_files: List[str] = []
    real_extract = repo_map.extract_symbols_from_file

    def tracking_extract(fp: Path):
        parsed_files.append(fp.name)
        return real_extract(fp)

    monkeypatch.setattr(repo_map, "extract_symbols_from_file", tracking_extract)

    output = complexity_router.build_compact_repo_map(tmp_path, max_tokens=600)
    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)

    assert len(enc.encode(output)) <= 600
    assert "mod_000.py" in output
    # Should parse only a small prefix (~7-10 files), nowhere near all 120 files
    assert len(parsed_files) < 20
    assert parsed_files == sorted(parsed_files)


def test_build_lazy_repo_map_skips_symbolless_files_and_stops_at_budget(tmp_path):
    """Files without AST symbols are skipped without prematurely halting or losing determinism."""
    for i in range(5):
        (tmp_path / f"a_empty_{i:02d}.py").write_text(
            "# comment only\nX = 1\n", encoding="utf-8"
        )
    for i in range(40):
        _write_sample_module(tmp_path / f"b_mod_{i:02d}.py", i)

    ranked = sorted(
        [(fp.relative_to(tmp_path).as_posix(), fp) for fp in tmp_path.glob("*.py")],
        key=lambda item: item[0],
    )
    parsed: List[str] = []

    def tracking_extract(fp: Path):
        parsed.append(fp.name)
        return repo_map.extract_symbols_from_file(fp)

    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    out_a = repo_map.build_lazy_repo_map(ranked, 400, enc, extractor=tracking_extract)
    out_b = repo_map.build_lazy_repo_map(ranked, 400, enc)

    assert out_a == out_b
    assert len(enc.encode(out_a)) <= 400
    assert "a_empty_00.py" not in out_a
    assert "b_mod_00.py" in out_a
    # Parsed the 5 empty files + only the small prefix of symbol-bearing files
    assert len(parsed) < 20


def test_binary_search_prune_avoids_repeated_full_prefix_retokenization():
    """Incremental pruning must scale with emitted budget, not full repository size."""
    file_blocks: List[Tuple[str, str]] = [
        (
            f"pkg/mod_{i:03d}.py",
            "\n".join(
                [
                    f"1: class Service{i}:",
                    f'2:     """Service {i} docstring."""',
                    f"3:     def run_{i}(self, data: dict, timeout: float = 5.0) -> dict:",
                    f'4:         """Execute service {i}."""',
                    f"5:     def check_{i}(self, item_id: str) -> bool:",
                ]
            ),
        )
        for i in range(500)
    ]

    base_enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    spy_enc = _CountingEncoder(base_enc)

    output = repo_map.binary_search_prune(file_blocks, 600, spy_enc)
    exact_tokens = len(base_enc.encode(output))

    assert exact_tokens <= 600
    assert "pkg/mod_000.py" in output
    assert "pruned via binary search" in output

    total_repo_chars = sum(len(p) + len(c) for p, c in file_blocks)
    # Previously binary_search_prune encoded ~100x-800x output chars; incremental stays well under 5x
    assert spy_enc.total_chars_encoded < len(output) * 5
    assert spy_enc.total_chars_encoded < total_repo_chars * 0.25
    assert spy_enc.max_single_call_chars <= len(output) + 200


def test_binary_search_prune_full_fit_has_exact_header_and_no_prune_footer():
    """When all files fit within budget, emit every file with no prune notice and exact token count."""
    file_blocks = [
        ("alpha.py", "1: def alpha() -> int:"),
        ("beta.py", "1: class Beta:\n2:     def run(self) -> None:"),
    ]
    base_enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    spy_enc = _CountingEncoder(base_enc)

    output = repo_map.binary_search_prune(file_blocks, 600, spy_enc)
    actual_tokens = len(base_enc.encode(output))

    assert actual_tokens <= 600
    assert "### alpha.py" in output
    assert "### beta.py" in output
    assert "pruned via binary search" not in output
    assert (
        f"# Repository Map (Symbols: 2 files | Tokens: {actual_tokens} / 600)\n"
        in output
    )
    # Should only encode header + 2 blocks + final verification (very few calls)
    assert spy_enc.encode_calls <= 6


@pytest.mark.parametrize("max_tokens", [0, 1, 5, 15, 30, 50, 100, 200, 600, 1200])
def test_strict_token_budget_adherence_across_budgets(max_tokens):
    """Token budget must never be exceeded, from 0 tokens up to large budgets."""
    file_blocks = [
        (
            f"src/file_{i:02d}.py",
            "\n".join(
                f"{line}: def func_{i}_{line}(arg_{line}: int, flag: bool = False) -> str:"
                for line in range(1, 15)
            ),
        )
        for i in range(25)
    ]
    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    output = repo_map.binary_search_prune(file_blocks, max_tokens, enc)
    actual_tokens = len(enc.encode(output))

    assert actual_tokens <= max_tokens
    if max_tokens == 0:
        assert output == ""
    elif max_tokens >= 50:
        match = re.search(r"Tokens: (\d+) / (\d+)\)", output)
        assert match is not None
        assert int(match.group(1)) == actual_tokens
        assert int(match.group(2)) == max_tokens


def test_partial_lines_of_single_large_file_are_included():
    """When the first file exceeds the budget, partial lines of it should still be included."""
    lines = [f"{i}: def handler_{i}(request: dict) -> dict:" for i in range(1, 80)]
    file_blocks = [("big_module.py", "\n".join(lines))]
    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)

    output = repo_map.binary_search_prune(file_blocks, 150, enc)
    actual_tokens = len(enc.encode(output))

    assert actual_tokens <= 150
    assert "### big_module.py" in output
    assert "def handler_1(" in output
    assert "first " in output
    assert "/79 lines included]" in output


def test_empty_inputs_return_no_symbols_message(tmp_path):
    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    assert (
        repo_map.binary_search_prune([], 600, enc)
        == "# Repository Map: No AST symbols detected."
    )
    assert (
        repo_map.build_lazy_repo_map([], 600, enc)
        == "# Repository Map: No AST symbols detected."
    )

    empty_file = tmp_path / "only_comments.py"
    empty_file.write_text("# nothing to extract\nVALUE = 42\n", encoding="utf-8")
    assert (
        repo_map.build_lazy_repo_map([("only_comments.py", empty_file)], 600, enc)
        == "# Repository Map: No AST symbols detected."
    )


def test_repo_map_cli_main_parses_lazily(tmp_path, monkeypatch, capsys):
    """CLI entrypoint scripts/repo_map.py should also parse lazily and stay within budget."""
    for i in range(60):
        _write_sample_module(tmp_path / f"cli_mod_{i:02d}.py", i)

    parsed_count = 0
    real_extract = repo_map.extract_symbols_from_file

    def counting_extract(fp: Path):
        nonlocal parsed_count
        parsed_count += 1
        return real_extract(fp)

    monkeypatch.setattr(repo_map, "extract_symbols_from_file", counting_extract)
    monkeypatch.setattr(
        sys,
        "argv",
        ["repo_map.py", "--root", str(tmp_path), "--max-tokens", "500"],
    )

    repo_map.main()
    stdout = capsys.readouterr().out.strip()
    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)

    assert len(enc.encode(stdout)) <= 500
    assert "cli_mod_00.py" in stdout
    assert parsed_count < 15


def test_large_repo_lazy_map_builds_rapidly(tmp_path):
    """Building a 600-token map over 300 files should finish well under 2 seconds."""
    for i in range(300):
        _write_sample_module(tmp_path / f"svc_{i:03d}.py", i)

    start = time.perf_counter()
    output = complexity_router.build_compact_repo_map(tmp_path, max_tokens=600)
    elapsed = time.perf_counter() - start

    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    assert len(enc.encode(output)) <= 600
    assert "svc_000.py" in output
    assert elapsed < 2.0


@pytest.mark.parametrize("budget", [0, 1])
def test_empty_and_symbol_free_maps_respect_tiny_budget(tmp_path, budget):
    enc = tiktoken.get_encoding(repo_map.ENCODING_NAME)
    path = tmp_path / "without_symbols.py"
    for output in (
        repo_map.binary_search_prune([], budget, enc),
        repo_map.build_lazy_repo_map([], budget, enc),
        repo_map.build_lazy_repo_map(
            [(path.name, path)], budget, enc, extractor=lambda _: None
        ),
        complexity_router.build_compact_repo_map(None, budget),
        complexity_router.build_compact_repo_map(tmp_path, budget),
    ):
        assert len(enc.encode(output)) <= budget
