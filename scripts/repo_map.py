#!/usr/bin/env python3
"""
scripts/repo_map.py - Structural AST Repository Mapper with Binary-Search Token Pruning

Features:
- Traverses repository tree or specific target files.
- Uses `grep-ast` TreeContext and tree-sitter AST parsing to extract:
  - Class definitions
  - Function / method signatures and type annotations
  - Docstrings
- Uses `tiktoken` (cl100k_base) to measure token budget.
- Tokenizer Margin Rule: Enforces a strict internal target of 1,800 tokens
  (accounting for OpenAI BPE vs. Gemini tokenizer variance, guaranteeing <= 2,000 in Antigravity).
- Employs binary search pruning when extracted symbols exceed the budget.
"""

import argparse
import os
import sys
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Set, Tuple

import tiktoken
from grep_ast import TreeContext, filename_to_lang

# Ensure UTF-8 output encoding on all platforms including Windows
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

DEFAULT_TARGET_TOKENS = 1800
ENCODING_NAME = "cl100k_base"

IGNORE_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    ".system_generated",
    ".idea",
    ".vscode",
    "dist",
    "build",
    "egg-info",
}

DEF_NODE_TYPES = {
    # Python
    "class_definition",
    "function_definition",
    "decorated_definition",
    # JavaScript / TypeScript
    "class_declaration",
    "function_declaration",
    "method_definition",
    "interface_declaration",
    "type_alias_declaration",
    "export_statement",
    # Go
    "function_declaration",
    "method_declaration",
    "type_declaration",
    # Rust
    "function_item",
    "struct_item",
    "enum_item",
    "trait_item",
    "impl_item",
    # Java / C / C++
    "class_declaration",
    "method_declaration",
    "field_declaration",
}


def count_tokens(text: str, enc) -> int:
    """Calculate token count using tiktoken."""
    return len(enc.encode(text))


def extract_symbols_from_file(file_path: Path) -> Optional[str]:
    """
    Extract class definitions, function signatures, and docstrings from a single file
    using grep-ast TreeContext.
    """
    try:
        code = file_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None

    if not code.strip():
        return None

    # Check if grep-ast supports this file
    lang = filename_to_lang(str(file_path))
    if not lang:
        return None

    try:
        tc = TreeContext(
            filename=str(file_path),
            code=code,
            color=False,
            line_number=True,
            mark_lois=False,
            margin=0,
            parent_context=False,
            child_context=False,
            last_line=False,
            loi_pad=0,
        )
    except Exception:
        return None

    lois: Set[int] = set()

    # Traverse AST nodes
    for line_idx, nodes in enumerate(tc.nodes):
        for node in nodes:
            if node.type in DEF_NODE_TYPES:
                block_start = None
                for child in node.children:
                    if child.type in (
                        "block",
                        "statement_block",
                        "body",
                        "declaration_list",
                    ):
                        block_start = child.start_point[0]
                        # Capture docstrings
                        for sub in child.children:
                            if sub.type == "string" or (
                                sub.type == "expression_statement"
                                and any(e.type == "string" for e in sub.children)
                            ):
                                for doc_l in range(
                                    sub.start_point[0], sub.end_point[0] + 1
                                ):
                                    lois.add(doc_l)
                            # Only check the first statement in the block for docstring
                            break
                        break

                sig_end = block_start if block_start is not None else node.end_point[0]
                for sig_l in range(node.start_point[0], sig_end):
                    lois.add(sig_l)

    # Top-of-file module docstring detection (skips shebang, encoding comments, blank lines)
    for i, line in enumerate(tc.lines):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s.startswith(('"""', "'''", 'r"""', "r'''", 'u"""', "u'''")):
            delimiter = s[:3] if s.startswith(('"""', "'''")) else s[1:4]
            rest = s[len(delimiter) :]
            lois.add(i)
            if delimiter in rest:
                break
            for j in range(i + 1, len(tc.lines)):
                lois.add(j)
                if delimiter in tc.lines[j]:
                    break
            break
        break

    # Fallback to regex if AST didn't capture symbols
    if not lois:
        import re

        patterns = [
            re.compile(r"^\s*(?:async\s+)?def\s+[a-zA-Z_]"),
            re.compile(r"^\s*class\s+[a-zA-Z_]"),
            re.compile(
                r"^\s*(?:export\s+)?(?:default\s+)?(?:class|interface|type|function)\s+[a-zA-Z_]"
            ),
        ]
        for idx, line in enumerate(tc.lines):
            if any(p.search(line) for p in patterns):
                lois.add(idx)

    if not lois:
        return None

    tc.add_lines_of_interest(lois)
    tc.add_context()
    formatted = tc.format()
    return formatted.strip()


def collect_target_files(target_path: Path, root_path: Path) -> List[Path]:
    """Collect all source files matching the target criteria."""
    collected = []
    if target_path.is_file():
        return [target_path]

    if not target_path.exists():
        return []

    for root, dirs, files in os.walk(target_path):
        dirs[:] = sorted(d for d in dirs if d not in IGNORE_DIRS)
        for f in sorted(files):
            fp = Path(root, f)
            if filename_to_lang(str(fp)):
                collected.append(fp)

    return collected


def format_map_candidate(
    file_blocks: List[Tuple[str, str]],
    num_full_files: int,
    partial_lines: Optional[int],
    max_tokens: int,
    enc,
    *,
    total_files: Optional[int] = None,
    estimated_tokens: Optional[int] = None,
) -> Tuple[str, int]:
    """Format full repository map candidate with telemetry header and return (rendered_text, token_count)."""
    effective_total = len(file_blocks) if total_files is None else total_files
    chunks = []

    for i in range(num_full_files):
        path, content = file_blocks[i]
        chunks.append(f"### {path}\n{content}")

    prune_msg = ""
    if partial_lines is not None and num_full_files < len(file_blocks):
        path, content = file_blocks[num_full_files]
        lines = content.splitlines()
        if partial_lines > 0:
            sub = "\n".join(lines[:partial_lines])
            chunks.append(f"### {path}\n{sub}")
            if num_full_files > 0:
                prune_msg = (
                    f"\n\n# [Repo map pruned via binary search: {num_full_files} full files + "
                    f"first {partial_lines}/{len(lines)} lines of {path} included]"
                )
            else:
                prune_msg = (
                    f"\n\n# [Repo map pruned via binary search: "
                    f"first {partial_lines}/{len(lines)} lines included]"
                )
    elif num_full_files < effective_total:
        prune_msg = (
            f"\n\n# [Repo map pruned via binary search: {num_full_files}/{effective_total} files "
            f"included to enforce token budget]"
        )

    body = "\n\n".join(chunks)
    if prune_msg:
        body += prune_msg

    # Telemetry header: compute exact token count with header included in total
    header_prefix = f"# Repository Map (Symbols: {effective_total} files | Tokens: "
    header_suffix = f" / {max_tokens})\n"
    if estimated_tokens is not None:
        candidate_tokens = estimated_tokens
    else:
        header_est = count_tokens(f"{header_prefix}{max_tokens}{header_suffix}", enc)
        candidate_tokens = header_est + count_tokens(body, enc)

    candidate_header = f"# Repository Map (Symbols: {effective_total} files | Tokens: {candidate_tokens} / {max_tokens})\n"
    full_output = candidate_header + body
    exact_tokens = count_tokens(full_output, enc)
    if exact_tokens != candidate_tokens:
        candidate_header = f"# Repository Map (Symbols: {effective_total} files | Tokens: {exact_tokens} / {max_tokens})\n"
        full_output = candidate_header + body
        exact_tokens = count_tokens(full_output, enc)

    return full_output, exact_tokens


def empty_repo_map(max_tokens: int, enc) -> str:
    """Explain the empty map only when the complete message fits the budget."""
    message = "# Repository Map: No AST symbols detected."
    return (
        message if max_tokens > 0 and count_tokens(message, enc) <= max_tokens else ""
    )


def _incremental_prune(
    file_blocks: List[Tuple[str, str]],
    max_tokens: int,
    enc,
    *,
    total_files: Optional[int] = None,
    block_token_counts: Optional[List[int]] = None,
) -> str:
    """
    Incrementally pack file blocks and boundary-file lines within max_tokens using
    per-entry token accounting, followed by a single exact verification/trim pass.
    """
    if not file_blocks:
        return empty_repo_map(max_tokens, enc)

    if max_tokens <= 0:
        return ""

    effective_total = len(file_blocks) if total_files is None else total_files
    cached_tokens: List[Optional[int]] = (
        list(block_token_counts)
        if block_token_counts is not None
        else [None] * len(file_blocks)
    )

    def _get_block_tokens(idx: int) -> int:
        tok = cached_tokens[idx]
        if tok is None:
            path, content = file_blocks[idx]
            tok = count_tokens(f"### {path}\n{content}\n\n", enc)
            cached_tokens[idx] = tok
        return tok

    header_tokens = count_tokens(
        f"# Repository Map (Symbols: {effective_total} files | Tokens: {max_tokens} / {max_tokens})\n",
        enc,
    )

    # 1. Incrementally accumulate full file blocks up to max_tokens
    used_tokens = header_tokens
    num_full_files = 0
    for i in range(len(file_blocks)):
        bt = _get_block_tokens(i)
        if used_tokens + bt <= max_tokens:
            used_tokens += bt
            num_full_files += 1
        else:
            break

    # 2. If all files in the repository fit, verify once and return
    if num_full_files == len(file_blocks) and effective_total == len(file_blocks):
        full_text, exact_tokens = format_map_candidate(
            file_blocks,
            num_full_files,
            None,
            max_tokens,
            enc,
            total_files=effective_total,
            estimated_tokens=used_tokens,
        )
        if exact_tokens <= max_tokens:
            return full_text
        # Rare BPE edge case where exact slightly exceeded incremental estimate: drop last file and prune
        num_full_files -= 1
        used_tokens -= _get_block_tokens(num_full_files)

    # 3. Pruning is needed: ensure full files + prune footer fit within max_tokens
    while num_full_files > 0:
        prune_msg = (
            f"\n\n# [Repo map pruned via binary search: {num_full_files}/{effective_total} files "
            f"included to enforce token budget]"
        )
        prune_tokens = count_tokens(prune_msg, enc)
        if used_tokens + prune_tokens <= max_tokens:
            break
        num_full_files -= 1
        used_tokens -= _get_block_tokens(num_full_files)

    # 4. Incrementally include partial lines of the boundary file if budget remains
    partial_lines: Optional[int] = None
    estimated_total = used_tokens
    if num_full_files < len(file_blocks):
        next_path, next_content = file_blocks[num_full_files]
        next_lines = next_content.splitlines()
        if next_lines:
            if num_full_files > 0:
                est_partial_prune = (
                    f"\n\n# [Repo map pruned via binary search: {num_full_files} full files + "
                    f"first {len(next_lines)}/{len(next_lines)} lines of {next_path} included]"
                )
            else:
                est_partial_prune = (
                    f"\n\n# [Repo map pruned via binary search: "
                    f"first {len(next_lines)}/{len(next_lines)} lines included]"
                )
            partial_prune_tokens = count_tokens(est_partial_prune, enc)
            file_header_tokens = count_tokens(f"### {next_path}\n", enc)
            remaining_for_lines = (
                max_tokens - used_tokens - file_header_tokens - partial_prune_tokens
            )

            if remaining_for_lines > 0:
                line_used = 0
                included_lines = 0
                for line in next_lines:
                    lt = count_tokens(line + "\n", enc)
                    if line_used + lt <= remaining_for_lines:
                        line_used += lt
                        included_lines += 1
                    else:
                        break
                if included_lines > 0:
                    partial_lines = included_lines
                    estimated_total = (
                        used_tokens
                        + file_header_tokens
                        + line_used
                        + partial_prune_tokens
                    )

    # 5. Final exact token-budget verification and trim if needed
    best_text, exact_tokens = format_map_candidate(
        file_blocks,
        num_full_files,
        partial_lines,
        max_tokens,
        enc,
        total_files=effective_total,
        estimated_tokens=min(estimated_total, max_tokens),
    )

    while exact_tokens > max_tokens and partial_lines is not None and partial_lines > 0:
        partial_lines -= 1
        next_partial = partial_lines if partial_lines > 0 else None
        best_text, exact_tokens = format_map_candidate(
            file_blocks,
            num_full_files,
            next_partial,
            max_tokens,
            enc,
            total_files=effective_total,
        )
        if next_partial is None:
            partial_lines = None

    while exact_tokens > max_tokens and num_full_files > 0:
        num_full_files -= 1
        best_text, exact_tokens = format_map_candidate(
            file_blocks,
            num_full_files,
            None,
            max_tokens,
            enc,
            total_files=effective_total,
        )

    # 6. Fallback for extremely tight budgets: ensure <= max_tokens
    if not best_text or exact_tokens > max_tokens:
        minimal_header = f"# Repository Map (Symbols: {effective_total} files | Tokens: {max_tokens} / {max_tokens})\n"
        best_text = minimal_header
        encoded = enc.encode(best_text)
        if len(encoded) > max_tokens:
            best_text = enc.decode(encoded[:max_tokens])

    return best_text


def binary_search_prune(
    file_blocks: List[Tuple[str, str]],
    max_tokens: int,
    enc,
    *,
    total_files: Optional[int] = None,
) -> str:
    """
    Prune file blocks and lines to maximize symbol payload while strictly
    guaranteeing the total emitted output remains <= max_tokens.
    """
    return _incremental_prune(file_blocks, max_tokens, enc, total_files=total_files)


def build_lazy_repo_map(
    ranked_files: Sequence[Tuple[str, Path]],
    max_tokens: int,
    enc,
    *,
    extractor: Optional[Callable[[Path], Optional[str]]] = None,
) -> str:
    """
    Lazily parse AST symbols in ranked file order, stopping once the token budget
    is filled, then emit a strictly token-bounded repository map.
    """
    if not ranked_files:
        return empty_repo_map(max_tokens, enc)

    if max_tokens <= 0:
        return ""

    extract_fn = extract_symbols_from_file if extractor is None else extractor
    total_candidates = len(ranked_files)
    header_reserve = count_tokens(
        f"# Repository Map (Symbols: {total_candidates} files | Tokens: {max_tokens} / {max_tokens})\n",
        enc,
    )

    parsed_blocks: List[Tuple[str, str]] = []
    block_token_counts: List[int] = []
    used_tokens = header_reserve
    remaining_unparsed = total_candidates

    for idx, (rel_path, fp) in enumerate(ranked_files):
        symbols = extract_fn(fp)
        remaining_unparsed = total_candidates - idx - 1
        if not symbols:
            continue

        block_tokens = count_tokens(f"### {rel_path}\n{symbols}\n\n", enc)
        parsed_blocks.append((rel_path, symbols))
        block_token_counts.append(block_tokens)
        used_tokens += block_tokens

        if used_tokens > max_tokens:
            break

    if not parsed_blocks:
        return empty_repo_map(max_tokens, enc)

    effective_total = len(parsed_blocks) + remaining_unparsed
    return _incremental_prune(
        parsed_blocks,
        max_tokens,
        enc,
        total_files=effective_total,
        block_token_counts=block_token_counts,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Extract structural AST repository symbol map with tiktoken budget pruning."
    )
    parser.add_argument(
        "--target",
        type=str,
        default=None,
        help="Target file or directory to map (defaults to repository root).",
    )
    parser.add_argument(
        "--root",
        type=str,
        default=".",
        help="Root directory of the workspace (default: current directory).",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=DEFAULT_TARGET_TOKENS,
        help=f"Maximum allowed tokens (Tokenizer Margin Rule target, default: {DEFAULT_TARGET_TOKENS}).",
    )
    args = parser.parse_args()

    workspace_root = Path(args.root).resolve()
    target_path = Path(args.target).resolve() if args.target else workspace_root
    max_tokens = args.max_tokens

    enc = tiktoken.get_encoding(ENCODING_NAME)

    files = collect_target_files(target_path, workspace_root)
    if not files:
        sys.stderr.write(f"No parseable source files found in target: {target_path}\n")
        sys.exit(0)

    ranked_files: List[Tuple[str, Path]] = []
    for fp in files:
        try:
            rel_path = fp.relative_to(workspace_root)
        except ValueError:
            rel_path = fp
        ranked_files.append((str(rel_path).replace("\\", "/"), fp))
    ranked_files.sort(key=lambda item: item[0])

    # Lazily parse AST symbols and incrementally prune against max_tokens (strictly bounded)
    final_output = build_lazy_repo_map(ranked_files, max_tokens, enc)
    sys.stdout.write(final_output)


if __name__ == "__main__":
    main()
