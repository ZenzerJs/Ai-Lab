#!/usr/bin/env python3
"""
scripts/ledger.py - SQLite Storage Engine for A/B Token Usage & Cost Analytics

Manages tables for runs, tasks, and cache-aware model pricing.
Enforces auditable rate seeding from config/PRICING.json.
Provides analytical functions for per-task comparison and cumulative savings.
"""

import ast
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

# Ensure UTF-8 output encoding
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

DEFAULT_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = DEFAULT_ROOT
DEFAULT_DB_PATH = DEFAULT_ROOT / "data" / "usage.db"
DEFAULT_PRICING_PATH = DEFAULT_ROOT / "config" / "PRICING.json"

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from pricing import validate_acus_consumed  # noqa: E402

_CACHE_DIAGNOSTIC_COLUMNS: Tuple[Tuple[str, str], ...] = (
    ("llm_calls_count", "INTEGER"),
    ("peak_context_tokens", "INTEGER"),
    ("avg_fresh_input_per_call", "REAL"),
    ("cache_bust_count", "INTEGER"),
    ("tools_per_llm_call", "REAL"),
    ("contract_version", "TEXT"),
    ("contract_hash", "TEXT"),
)

# Trailing effort levels telemetry appends to a base model id
# (e.g. gemini-4-argon-low -> gemini-4-argon).
EFFORT_SUFFIXES = frozenset({"low", "medium", "high", "xhigh"})

# These reasons make the requested model's quoted price unusable, even if
# the linked historical row or caller supplied a numerical estimate.
UNPRICEABLE_USAGE_REASONS = frozenset(
    {
        "mixed_resolved_models",
        "resolved_model_mismatch",
        "resolved_model_unverified",
        "telemetry_conflict",
    }
)
COST_EXCLUSION_REASONS = UNPRICEABLE_USAGE_REASONS | {
    "partial_telemetry",
    "missing_usage_telemetry",
    "cost_incomplete",
    "cost_unavailable",
    "cost_unknown",
}


def base_model_id(model: str) -> str:
    """Strip one trailing effort suffix for pricing fallback lookups."""
    if not isinstance(model, str):
        return model
    base, sep, suffix = model.rpartition("-")
    if sep and base and suffix.lower() in EFFORT_SUFFIXES:
        return base
    return model


_RE_WIN_USER_PATH = re.compile(r"[A-Za-z]:[\\/][Uu]sers[\\/][^\\/]+[\\/]")
_RE_UNIX_USER_PATH = re.compile(r"/(?:home|Users)/[^/]+/")
_RE_GENERIC_SECRET = re.compile(
    r"(?:(?:api[_-]?)?key|secret|token|password|auth|bearer)\s*[:=]\s*[^\s,;\"'}{]+",
    flags=re.IGNORECASE,
)
_RE_GEMINI_KEY = re.compile(r"AIzaSy[a-zA-Z0-9_-]{30,}")
_RE_ANTHROPIC_KEY = re.compile(r"sk-ant-[a-zA-Z0-9_-]{20,}")
_RE_OPENAI_KEY = re.compile(r"sk-(?:proj-)?[a-zA-Z0-9_-]{20,}")
_RE_GITHUB_TOKEN = re.compile(
    r"(?:gh[pours]_[a-zA-Z0-9]{36}|github_pat_[a-zA-Z0-9_]{50,})"
)
_RE_PATH_SPLIT = re.compile(r"[\\/]")


def sanitize_export_text(text: Optional[str]) -> Optional[str]:
    """Redact private file paths and sentinel secrets from public export."""
    if not text or len(text) < 5:
        return text
    cleaned = text
    # Windows user paths (both backslash and forward slash)
    if ":" in cleaned and ("/" in cleaned or "\\" in cleaned):
        cleaned = _RE_WIN_USER_PATH.sub(r".../...", cleaned)
    # Unix user paths
    if "/" in cleaned:
        cleaned = _RE_UNIX_USER_PATH.sub(".../", cleaned)
    # Generic key-value secret patterns: api_key=..., key: ..., token: ..., secret=..., password=...
    if ":" in cleaned or "=" in cleaned:
        cleaned = _RE_GENERIC_SECRET.sub("[REDACTED_SECRET]", cleaned)
    # Provider-specific key tokens:
    # Google AI Studio / Gemini: AIzaSy...
    if "AIzaSy" in cleaned:
        cleaned = _RE_GEMINI_KEY.sub("[REDACTED_SECRET]", cleaned)
    if "sk-" in cleaned:
        # Anthropic API Key: sk-ant-...
        if "sk-ant-" in cleaned:
            cleaned = _RE_ANTHROPIC_KEY.sub("[REDACTED_SECRET]", cleaned)
        # OpenAI API Key: sk-... (including sk-proj-...)
        cleaned = _RE_OPENAI_KEY.sub("[REDACTED_SECRET]", cleaned)
    # GitHub Token: ghp_..., gho_..., github_pat_...
    if "gh" in cleaned or "github_pat_" in cleaned:
        cleaned = _RE_GITHUB_TOKEN.sub("[REDACTED_SECRET]", cleaned)
    return cleaned


PUBLIC_RUN_KEYS = {
    "id",
    "task_id",
    "arm",
    "model",
    "run_index",
    "timestamp",
    "input_tokens",
    "output_tokens",
    "thinking_tokens",
    "cache_read_tokens",
    "total_tokens",
    "num_turns",
    "duration_seconds",
    "source_kind",
    "evidence_status",
    "exclusion_reasons",
    "cost_status",
    "cost_usd",
    "acus_consumed",
    "is_simulation",
    "execution_status",
    "verification_status",
    "manifest_id",
    "evaluator_hash",
    "is_eligible",
    "is_comparison_eligible",
    "provenance_valid",
    "reporting_category",
    "evidence_ref",
    "notes",
    "tool_calls_count",
    "tool_errors_count",
    "max_consecutive_tool_streak",
    "loop_detected",
    "llm_calls_count",
    "peak_context_tokens",
    "avg_fresh_input_per_call",
    "cache_bust_count",
    "tools_per_llm_call",
    "contract_version",
    "contract_hash",
}


def to_public_run(
    run: Dict[str, Any],
    sanitize: bool = True,
    pre_sanitized: Optional[Tuple[Optional[str], Optional[str]]] = None,
) -> Dict[str, Any]:
    """Convert an internal run dict to an allowlisted sanitized public representation."""
    out = {}
    for k in PUBLIC_RUN_KEYS:
        if k in run:
            out[k] = run[k]

    out.setdefault("source_kind", run.get("source_kind") or "unknown")
    out.setdefault("evidence_status", run.get("evidence_status") or "unverified")

    if isinstance(out.get("exclusion_reasons"), str):
        try:
            out["exclusion_reasons"] = json.loads(out["exclusion_reasons"])
        except Exception:
            pass

    if sanitize:
        if pre_sanitized is not None:
            san_ev, san_notes = pre_sanitized
            if out.get("evidence_ref"):
                out["evidence_ref"] = san_ev
            if out.get("notes"):
                out["notes"] = san_notes
        else:
            if out.get("evidence_ref"):
                ref_str = str(out["evidence_ref"])
                filename = _RE_PATH_SPLIT.split(ref_str)[-1]
                out["evidence_ref"] = sanitize_export_text(filename)
            if out.get("notes"):
                out["notes"] = sanitize_export_text(str(out["notes"]))

    return out


class TelemetryValidationError(ValueError):
    """Raised when telemetry NDJSON syntax or fields are invalid."""

    def __init__(
        self,
        message: str,
        line_number: Optional[int] = None,
        event_data: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.line_number = line_number
        self.event_data = event_data


class DuplicateConflictError(ValueError):
    """Raised when an import arrives with an existing import_id but conflicting data."""

    pass


def reconstruct_total_tokens(
    input_tokens: Optional[int],
    output_tokens: Optional[int],
    thinking_tokens: Optional[int],
    cache_read_tokens: Optional[int],
    adapter_name: Optional[str],
) -> Optional[int]:
    """
    Reconstruct total_tokens strictly under an explicit adapter schema (Finding 4).
    Prevents double-counting when cache_read or thinking tokens overlap with input/output.
    """
    if input_tokens is None:
        return None

    out = output_tokens or 0
    has_extra = cache_read_tokens is not None or thinking_tokens is not None

    # If neither cache nor thinking counters are present, total is simply input + output
    if not has_extra:
        return input_tokens + out

    # Extra counters present: require explicit adapter schema to avoid double-counting
    if not adapter_name:
        return None

    adapter = str(adapter_name).lower()
    cache = cache_read_tokens or 0

    if "subset" in adapter or any(m in adapter for m in ("anthropic", "claude")):
        # In Anthropic / subset schema:
        # - input_tokens already includes cache_read_tokens
        # - output_tokens already includes thinking_tokens
        return input_tokens + out
    elif "separate" in adapter or any(m in adapter for m in ("gemini", "openai")):
        # In separate schema:
        # - input_tokens does not include cache_read_tokens
        # - output_tokens already includes thinking_tokens or separate
        return input_tokens + out + cache
    return None


_TOOL_TARGET_PARAM_KEYS = (
    "target_path",
    "TargetFile",
    "AbsolutePath",
    "path",
    "file_path",
    "FilePath",
    "DirectoryPath",
    "SearchPath",
    "SearchDirectory",
    "NotebookPath",
)


def _iter_ndjson_lines(stream: Any) -> List[Any]:
    """Normalize Path, str, bytes, file-like, or sequence into a list of raw lines/dicts."""
    if stream is None:
        return []
    if isinstance(stream, (Path, os.PathLike)):
        return Path(stream).read_text(encoding="utf-8", errors="replace").splitlines()
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace").splitlines()
    if isinstance(stream, str):
        return stream.splitlines()
    if hasattr(stream, "read"):
        content = stream.read()
        if isinstance(content, bytes):
            content = content.decode("utf-8", errors="replace")
        return content.splitlines()
    if isinstance(stream, (list, tuple)):
        return list(stream)
    return list(stream)


def _extract_target_path(step_update: Dict[str, Any]) -> Optional[str]:
    """Extract target file or directory path from a step_update tool payload."""
    if step_update.get("target_path"):
        return str(step_update["target_path"])
    tool_info = step_update.get("tool_info")
    if isinstance(tool_info, dict):
        params = tool_info.get("parameters")
        if isinstance(params, dict):
            for key in _TOOL_TARGET_PARAM_KEYS:
                val = params.get(key)
                if val:
                    return str(val)
    return None


def _is_numeric_nonbool(value: Any) -> bool:
    """Return True if value is a finite int/float and not a bool."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def parse_ndjson_events(
    stream: Any,
) -> Tuple[List[Dict[str, Any]], Optional[TelemetryValidationError]]:
    """
    Decode raw NDJSON lines once into a list of valid event dicts.

    Pre-parsed dict items pass through unchanged without invoking ``json.loads``.
    Returns ``(events, first_error)`` where ``first_error`` is the first
    ``TelemetryValidationError`` (with 1-based line number) encountered on any
    malformed JSON or non-object item, or ``None`` if all items are valid.
    """
    raw_items = _iter_ndjson_lines(stream)
    events: List[Dict[str, Any]] = []
    first_error: Optional[TelemetryValidationError] = None

    for idx, raw_item in enumerate(raw_items, start=1):
        if isinstance(raw_item, dict):
            events.append(raw_item)
            continue

        if not isinstance(raw_item, str):
            if first_error is None:
                first_error = TelemetryValidationError(
                    f"Line {idx}: Event must be a JSON object, got {type(raw_item).__name__}",
                    line_number=idx,
                )
            continue

        line = raw_item.strip()
        if not line:
            continue

        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            if first_error is None:
                first_error = TelemetryValidationError(
                    f"Line {idx}: Malformed NDJSON syntax: {exc}",
                    line_number=idx,
                )
            continue

        if not isinstance(event, dict):
            if first_error is None:
                first_error = TelemetryValidationError(
                    f"Line {idx}: Event must be a JSON object, got {type(event).__name__}",
                    line_number=idx,
                )
            continue

        events.append(event)

    return events, first_error


def _deduplicate_step_updates(raw_lines: List[Any]) -> List[Dict[str, Any]]:
    """
    Parse raw NDJSON items/lines and deduplicate `step_update` records by numeric
    `step_index`, keeping the final state per step in ascending step_index order.
    """
    steps_by_index: Dict[Tuple[int, int], Dict[str, Any]] = {}
    anon_seq = 0

    for item in raw_lines:
        if isinstance(item, dict):
            ev = item
        else:
            line = str(item).strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue

        if ev.get("event") != "step_update":
            continue

        su = ev.get("step_update") if isinstance(ev.get("step_update"), dict) else ev
        step_idx = su.get("step_index")
        if step_idx is not None:
            try:
                key = (0, int(step_idx))
            except (TypeError, ValueError):
                anon_seq += 1
                key = (1, anon_seq)
        else:
            anon_seq += 1
            key = (1, anon_seq)
        steps_by_index[key] = su

    return [steps_by_index[k] for k in sorted(steps_by_index.keys())]


def extract_ndjson_tool_metrics(
    stream: Any,
    streak_threshold: int = 6,
    error_threshold: int = 3,
) -> Dict[str, Any]:
    """
    Parse agy and Gemini CLI stream-json NDJSON lines for tool calls, tool errors,
    and loop detection. Deduplicates `step_update` records by `step_index`, keeping
    the final state per step, and computes metrics over steps with `step_type == "tool"`.
    When no `step_update` tool records are present, parses Gemini CLI `tool_use` and
    `tool_result` events.
    """
    raw_lines = _iter_ndjson_lines(stream)
    ordered_steps = _deduplicate_step_updates(raw_lines)
    tool_steps = [step for step in ordered_steps if step.get("step_type") == "tool"]

    if not tool_steps:
        gemini_events: List[Dict[str, Any]] = []
        gemini_by_id: Dict[str, Dict[str, Any]] = {}
        unmatched_errors = 0
        for item in raw_lines:
            if isinstance(item, dict):
                ev = item
            else:
                line = str(item).strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(ev, dict):
                    continue

            ev_type = ev.get("type")
            if ev_type == "tool_use":
                params = (
                    ev.get("parameters")
                    if isinstance(ev.get("parameters"), dict)
                    else {}
                )
                tool_name = ev.get("tool_name")
                tool_name_str = str(tool_name) if tool_name else None
                entry = {
                    "seq": len(gemini_events) + 1,
                    "phase": "tool",
                    "tool_name": tool_name_str,
                    "target_path": _extract_target_path(
                        {"tool_info": {"parameters": params}}
                    ),
                    "status": "UNKNOWN",
                }
                gemini_events.append(entry)
                tool_id = ev.get("tool_id")
                if tool_id is not None:
                    gemini_by_id[str(tool_id)] = entry
            elif ev_type == "tool_result":
                is_err = (str(ev.get("status") or "").lower() == "error") or bool(
                    ev.get("error")
                )
                result_status = (
                    "ERROR" if is_err else str(ev.get("status") or "SUCCESS").upper()
                )
                tool_id = ev.get("tool_id")
                if tool_id is not None and str(tool_id) in gemini_by_id:
                    gemini_by_id[str(tool_id)]["status"] = result_status
                elif is_err:
                    unmatched_errors += 1

        if gemini_events or unmatched_errors:
            tool_calls_count = len(gemini_events)
            tool_errors_count = (
                sum(1 for e in gemini_events if e["status"] == "ERROR")
                + unmatched_errors
            )
            max_streak = 0
            cur_streak = 0
            prev_tool: Optional[str] = None
            for e in gemini_events:
                tn = e["tool_name"]
                if tn and tn == prev_tool:
                    cur_streak += 1
                elif tn:
                    cur_streak = 1
                    prev_tool = tn
                else:
                    cur_streak = 0
                    prev_tool = None
                if cur_streak > max_streak:
                    max_streak = cur_streak

            loop_detected = bool(
                max_streak >= streak_threshold or tool_errors_count >= error_threshold
            )
            return {
                "tool_calls_count": tool_calls_count,
                "tool_errors_count": tool_errors_count,
                "max_consecutive_tool_streak": max_streak,
                "loop_detected": loop_detected,
                "events": gemini_events,
            }

    tool_calls_count = len(tool_steps)
    tool_errors_count = 0
    max_streak = 0
    cur_streak = 0
    prev_tool: Optional[str] = None
    events: List[Dict[str, Any]] = []

    for seq, step in enumerate(tool_steps, start=1):
        tool_info = (
            step.get("tool_info") if isinstance(step.get("tool_info"), dict) else {}
        )
        tool_name = step.get("tool_name") or tool_info.get("name")
        tool_name_str = str(tool_name) if tool_name else None
        status = str(step.get("state") or step.get("status") or "UNKNOWN")

        if status == "ERROR":
            tool_errors_count += 1

        if tool_name_str and tool_name_str == prev_tool:
            cur_streak += 1
        elif tool_name_str:
            cur_streak = 1
            prev_tool = tool_name_str
        else:
            cur_streak = 0
            prev_tool = None

        if cur_streak > max_streak:
            max_streak = cur_streak

        events.append(
            {
                "seq": seq,
                "phase": str(step.get("phase") or "tool"),
                "tool_name": tool_name_str,
                "target_path": _extract_target_path(step),
                "status": status,
            }
        )

    loop_detected = bool(
        max_streak >= streak_threshold or tool_errors_count >= error_threshold
    )

    return {
        "tool_calls_count": tool_calls_count,
        "tool_errors_count": tool_errors_count,
        "max_consecutive_tool_streak": max_streak,
        "loop_detected": loop_detected,
        "events": events,
    }


def extract_ndjson_cache_diagnostics(
    stream: Any,
    tool_calls_count: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Extract per-call LLM turn and cache-health diagnostics from agy NDJSON stream.
    Deduplicates `step_update` records by numeric `step_index`, keeping the final
    state per step, and inspects `step_type == "agent_response"` steps with dict usage.
    """
    raw_lines = _iter_ndjson_lines(stream)
    ordered_steps = _deduplicate_step_updates(raw_lines)
    calls: List[Dict[str, Any]] = [
        step["usage"]
        for step in ordered_steps
        if step.get("step_type") == "agent_response"
        and isinstance(step.get("usage"), dict)
    ]

    llm_calls_count: Optional[int] = len(calls) if calls else None

    context_totals: List[int] = []
    for u in calls:
        inp = u.get("input_tokens")
        cr = u.get("cache_read_tokens")
        if _is_numeric_nonbool(inp) or _is_numeric_nonbool(cr):
            context_totals.append(
                (int(inp) if _is_numeric_nonbool(inp) else 0)
                + (int(cr) if _is_numeric_nonbool(cr) else 0)
            )
    peak_context_tokens: Optional[int] = max(context_totals) if context_totals else None

    valid_input_calls = [u for u in calls if _is_numeric_nonbool(u.get("input_tokens"))]
    if len(valid_input_calls) >= 2:
        turn2_plus_inputs = [
            int(u["input_tokens"])
            for u in calls[1:]
            if _is_numeric_nonbool(u.get("input_tokens"))
        ]
        avg_fresh_input_per_call: Optional[float] = (
            sum(turn2_plus_inputs) / len(turn2_plus_inputs)
            if turn2_plus_inputs
            else None
        )
    else:
        avg_fresh_input_per_call = None

    numeric_cache_calls = sum(
        1 for u in calls if _is_numeric_nonbool(u.get("cache_read_tokens"))
    )
    if numeric_cache_calls < 2:
        cache_bust_count: Optional[int] = None
    else:
        busts = 0
        for i in range(1, len(calls)):
            prev_cr = calls[i - 1].get("cache_read_tokens")
            curr_cr = calls[i].get("cache_read_tokens")
            if _is_numeric_nonbool(prev_cr) and _is_numeric_nonbool(curr_cr):
                if float(curr_cr) < float(prev_cr):
                    busts += 1
        cache_bust_count = busts

    if tool_calls_count is None:
        tool_calls_count = sum(
            1 for step in ordered_steps if step.get("step_type") == "tool"
        )

    if (
        llm_calls_count is not None
        and llm_calls_count > 0
        and _is_numeric_nonbool(tool_calls_count)
    ):
        tools_per_llm_call: Optional[float] = int(tool_calls_count) / llm_calls_count
    else:
        tools_per_llm_call = None

    return {
        "llm_calls_count": llm_calls_count,
        "peak_context_tokens": peak_context_tokens,
        "avg_fresh_input_per_call": avg_fresh_input_per_call,
        "cache_bust_count": cache_bust_count,
        "tools_per_llm_call": tools_per_llm_call,
    }


def validate_and_parse_telemetry(
    stream: Any,
    adapter_name: Optional[str] = None,
    *,
    events_out: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Parse and validate NDJSON telemetry event stream.
    Enforces:
    - TEL-01: Malformed JSON or invalid event objects raise TelemetryValidationError with line number.
    - TEL-02: Missing usage counters remain None (unknown), not 0.
    - TEL-03: Negative or non-numeric counters/durations rejected.
    - TEL-04: Replayed identical events deduplicated without double counting.
    - TEL-05: Final cumulative usage from run_complete is not double-summed with per-turn events.
    """
    if isinstance(stream, str):
        lines = stream.splitlines()
    elif isinstance(stream, list):
        lines = stream
    else:
        raise TelemetryValidationError(
            "Telemetry stream must be a list of strings or a single string"
        )

    seen_event_ids: Dict[str, Dict[str, Any]] = {}
    seen_event_lines: set = set()
    seen_turns: Dict[int, Dict[str, Any]] = {}

    task_id = None
    arm = None
    model = None
    run_index = None
    timestamp = None
    resolved_adapter_name = adapter_name
    num_turns = 0
    duration_seconds = 0.0
    acus_consumed: Optional[float] = None
    devin_session_id: Optional[str] = None

    cumulative_usage: Optional[Dict[str, Any]] = None
    turn_usages: List[Dict[str, Any]] = []
    has_run_complete = False
    parsed_events: List[Dict[str, Any]] = []

    for idx, raw_line in enumerate(lines, start=1):
        if isinstance(raw_line, dict):
            event = raw_line
        elif isinstance(raw_line, str):
            line = raw_line.strip()
            if not line:
                continue

            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise TelemetryValidationError(
                    f"Line {idx}: Malformed NDJSON syntax: {exc}", line_number=idx
                ) from exc

            if not isinstance(event, dict):
                raise TelemetryValidationError(
                    f"Line {idx}: Event must be a JSON object, got {type(event).__name__}",
                    line_number=idx,
                )
        else:
            raise TelemetryValidationError(
                f"Line {idx}: Event must be a JSON object, got {type(raw_line).__name__}",
                line_number=idx,
            )

        parsed_events.append(event)

        if "task_id" in event and event["task_id"]:
            task_id = str(event["task_id"])
        if "arm" in event and event["arm"]:
            arm = str(event["arm"])
        if "model" in event and event["model"]:
            model = str(event["model"])
        elif (
            model is None
            and isinstance(event.get("init"), dict)
            and event["init"].get("model")
        ):
            model = str(event["init"]["model"])
        if "timestamp" in event and event["timestamp"]:
            timestamp = str(event["timestamp"])
        if "adapter_name" in event and event["adapter_name"]:
            resolved_adapter_name = str(event["adapter_name"])
        elif "adapter" in event and event["adapter"]:
            resolved_adapter_name = str(event["adapter"])
        elif "cache_accounting" in event and event["cache_accounting"]:
            resolved_adapter_name = str(event["cache_accounting"])
        elif isinstance(event.get("usage"), dict):
            if "adapter_name" in event["usage"] and event["usage"]["adapter_name"]:
                resolved_adapter_name = str(event["usage"]["adapter_name"])
            elif (
                "cache_accounting" in event["usage"]
                and event["usage"]["cache_accounting"]
            ):
                resolved_adapter_name = str(event["usage"]["cache_accounting"])

        raw_devin_id = (
            event.get("devin_session_id")
            or event.get("devin_id")
            or (
                event["devin_session"].get("session_id")
                or event["devin_session"].get("devin_id")
                if isinstance(event.get("devin_session"), dict)
                else None
            )
        )
        if raw_devin_id:
            devin_session_id = str(raw_devin_id)

        if "run_index" in event and event["run_index"] is not None:
            try:
                ridx = int(event["run_index"])
                if ridx < 0:
                    raise TelemetryValidationError(
                        f"Line {idx}: 'run_index' cannot be negative ({ridx})",
                        line_number=idx,
                    )
                run_index = ridx
            except (ValueError, TypeError):
                raise TelemetryValidationError(
                    f"Line {idx}: Invalid 'run_index': {event['run_index']}",
                    line_number=idx,
                )

        def _check_int(val: Any, field_name: str) -> Optional[int]:
            if val is None:
                return None
            if isinstance(val, bool):
                raise TelemetryValidationError(
                    f"Line {idx}: Counter '{field_name}' must be an integer, got boolean: {val}",
                    line_number=idx,
                    event_data=event,
                )
            if isinstance(val, float):
                if math.isnan(val) or math.isinf(val):
                    raise TelemetryValidationError(
                        f"Line {idx}: Counter '{field_name}' cannot be non-finite float (NaN/Inf): {val}",
                        line_number=idx,
                        event_data=event,
                    )
                if not val.is_integer():
                    raise TelemetryValidationError(
                        f"Line {idx}: Counter '{field_name}' cannot be a non-integer float: {val}",
                        line_number=idx,
                        event_data=event,
                    )
                val = int(val)
            try:
                ival = int(val)
            except (ValueError, TypeError):
                raise TelemetryValidationError(
                    f"Line {idx}: Counter '{field_name}' must be an integer, got: {val}",
                    line_number=idx,
                    event_data=event,
                )
            if ival < 0:
                raise TelemetryValidationError(
                    f"Line {idx}: Counter '{field_name}' cannot be negative ({val})",
                    line_number=idx,
                    event_data=event,
                )
            return ival

        def _check_float(val: Any, field_name: str) -> Optional[float]:
            if val is None:
                return None
            if isinstance(val, bool):
                raise TelemetryValidationError(
                    f"Line {idx}: Field '{field_name}' must be a float, got boolean: {val}",
                    line_number=idx,
                    event_data=event,
                )
            try:
                fval = float(val)
            except (ValueError, TypeError):
                raise TelemetryValidationError(
                    f"Line {idx}: Field '{field_name}' must be a float, got: {val}",
                    line_number=idx,
                    event_data=event,
                )
            if math.isnan(fval) or math.isinf(fval):
                raise TelemetryValidationError(
                    f"Line {idx}: Field '{field_name}' cannot be non-finite float (NaN/Inf): {val}",
                    line_number=idx,
                    event_data=event,
                )
            if fval < 0.0:
                raise TelemetryValidationError(
                    f"Line {idx}: Field '{field_name}' cannot be negative ({val})",
                    line_number=idx,
                    event_data=event,
                )
            return fval

        if "duration_seconds" in event and event["duration_seconds"] is not None:
            dur = _check_float(event["duration_seconds"], "duration_seconds")
            if dur is not None:
                duration_seconds = dur

        ev_type = str(event.get("type") or event.get("event") or "").lower()

        raw_acus = event.get("acus_consumed")
        if raw_acus is None and isinstance(event.get("usage"), dict):
            raw_acus = event["usage"].get("acus_consumed")
        if raw_acus is None and isinstance(event.get("devin_session"), dict):
            raw_acus = event["devin_session"].get("acus_consumed")
        if raw_acus is None and isinstance(event.get("result"), dict):
            res_dict = event["result"]
            raw_acus = res_dict.get("acus_consumed")
            if raw_acus is None and isinstance(res_dict.get("usage"), dict):
                raw_acus = res_dict["usage"].get("acus_consumed")

        is_turn_event = ev_type == "turn" or "turn" in event
        is_result_event = (
            ev_type in ("run_complete", "session_end", "summary", "result")
            or "result" in event
        )

        # Deduplication (TEL-04)
        ev_id = event.get("event_id") or event.get("id")
        if ev_id is not None:
            ev_id_str = str(ev_id)
            if ev_id_str in seen_event_ids:
                if seen_event_ids[ev_id_str] == event:
                    continue  # Exact duplicate event replayed
                else:
                    raise TelemetryValidationError(
                        f"Line {idx}: Duplicate event_id '{ev_id_str}' with conflicting content",
                        line_number=idx,
                        event_data=event,
                    )
            seen_event_ids[ev_id_str] = event
        elif is_turn_event or is_result_event or raw_acus is not None:
            event_hash = json.dumps(event, sort_keys=True)
            if event_hash in seen_event_lines:
                continue  # Exact line duplication replayed
            seen_event_lines.add(event_hash)
        else:
            continue

        if raw_acus is not None:
            try:
                acus_consumed = validate_acus_consumed(raw_acus)
            except ValueError as exc:
                raise TelemetryValidationError(
                    f"Line {idx}: Invalid 'acus_consumed': {exc}",
                    line_number=idx,
                    event_data=event,
                ) from exc

        # Turn event
        if is_turn_event:
            t = _check_int(event.get("turn", 0), "turn")
            if t and t > num_turns:
                num_turns = t

            u_obj = (
                event.get("usage") if isinstance(event.get("usage"), dict) else event
            )
            has_turn_usage = any(
                k in u_obj
                for k in (
                    "input_tokens",
                    "output_tokens",
                    "thinking_tokens",
                    "cache_read_tokens",
                    "total_tokens",
                )
            )
            if has_turn_usage:
                turn_u = {
                    "input_tokens": _check_int(
                        u_obj.get("input_tokens"), "input_tokens"
                    ),
                    "output_tokens": _check_int(
                        u_obj.get("output_tokens"), "output_tokens"
                    ),
                    "thinking_tokens": _check_int(
                        u_obj.get("thinking_tokens"), "thinking_tokens"
                    ),
                    "cache_read_tokens": _check_int(
                        u_obj.get("cache_read_tokens"), "cache_read_tokens"
                    ),
                    "total_tokens": _check_int(
                        u_obj.get("total_tokens"), "total_tokens"
                    ),
                }
                if t is not None:
                    if t in seen_turns:
                        if seen_turns[t] != turn_u:
                            raise TelemetryValidationError(
                                f"Line {idx}: Conflicting turn usage for turn {t}",
                                line_number=idx,
                                event_data=event,
                            )
                    else:
                        seen_turns[t] = turn_u
                        turn_usages.append(turn_u)
                else:
                    turn_usages.append(turn_u)

        # Run complete / summary / agy result event
        if is_result_event:
            res_obj = (
                event.get("result") if isinstance(event.get("result"), dict) else event
            )
            if "num_turns" in res_obj and res_obj["num_turns"] is not None:
                nt = _check_int(res_obj["num_turns"], "num_turns")
                if nt:
                    num_turns = nt
            if (
                "duration_seconds" in res_obj
                and res_obj["duration_seconds"] is not None
            ):
                dur = _check_float(res_obj["duration_seconds"], "duration_seconds")
                if dur is not None:
                    duration_seconds = dur

            if "usage" in res_obj and isinstance(res_obj["usage"], dict):
                ev_u = res_obj["usage"]
                new_cumulative = {
                    "input_tokens": _check_int(
                        ev_u.get("input_tokens"), "input_tokens"
                    ),
                    "output_tokens": _check_int(
                        ev_u.get("output_tokens"), "output_tokens"
                    ),
                    "thinking_tokens": _check_int(
                        ev_u.get("thinking_tokens"), "thinking_tokens"
                    ),
                    "cache_read_tokens": _check_int(
                        ev_u.get("cache_read_tokens"), "cache_read_tokens"
                    ),
                    "total_tokens": _check_int(
                        ev_u.get("total_tokens"), "total_tokens"
                    ),
                }
                if (
                    new_cumulative["total_tokens"] is None
                    and new_cumulative["input_tokens"] is not None
                ):
                    new_cumulative["total_tokens"] = reconstruct_total_tokens(
                        input_tokens=new_cumulative["input_tokens"],
                        output_tokens=new_cumulative["output_tokens"],
                        thinking_tokens=new_cumulative["thinking_tokens"],
                        cache_read_tokens=new_cumulative["cache_read_tokens"],
                        adapter_name=resolved_adapter_name,
                    )
                if (
                    has_run_complete
                    and cumulative_usage is not None
                    and cumulative_usage != new_cumulative
                ):
                    raise TelemetryValidationError(
                        f"Line {idx}: Multiple conflicting run_complete/result events in stream",
                        line_number=idx,
                        event_data=event,
                    )
                cumulative_usage = new_cumulative
            has_run_complete = True

    turns_with_usage = set(seen_turns.keys())
    is_partial_turn_coverage = bool(
        num_turns > 1
        and len(turns_with_usage) > 0
        and len(turns_with_usage) < num_turns
    )

    # Resolve usage counters
    if cumulative_usage is not None:
        # TEL-05: Final cumulative usage chosen; per-turn usage not double-counted
        final_usage = cumulative_usage
        is_partial_telemetry = False
        field_completeness = {
            "input_tokens": cumulative_usage["input_tokens"] is not None,
            "output_tokens": cumulative_usage["output_tokens"] is not None,
            "thinking_tokens": cumulative_usage["thinking_tokens"] is not None,
            "cache_read_tokens": cumulative_usage["cache_read_tokens"] is not None,
        }
    elif turn_usages:
        has_in = any(u["input_tokens"] is not None for u in turn_usages)
        has_out = any(u["output_tokens"] is not None for u in turn_usages)
        has_think = any(u["thinking_tokens"] is not None for u in turn_usages)
        has_cache = any(u["cache_read_tokens"] is not None for u in turn_usages)
        has_total = any(u["total_tokens"] is not None for u in turn_usages)

        any_in_missing = any(u["input_tokens"] is None for u in turn_usages)
        any_out_missing = any(u["output_tokens"] is None for u in turn_usages)
        any_think_missing = any(u["thinking_tokens"] is None for u in turn_usages)
        any_cache_missing = any(u["cache_read_tokens"] is None for u in turn_usages)
        is_partial_telemetry = (
            is_partial_turn_coverage or any_in_missing or any_out_missing
        )

        sum_in = (
            sum(u["input_tokens"] for u in turn_usages if u["input_tokens"] is not None)
            if has_in
            else None
        )
        sum_out = (
            sum(
                u["output_tokens"]
                for u in turn_usages
                if u["output_tokens"] is not None
            )
            if has_out
            else None
        )
        sum_think = (
            sum(
                u["thinking_tokens"]
                for u in turn_usages
                if u["thinking_tokens"] is not None
            )
            if has_think
            else None
        )
        sum_cache = (
            sum(
                u["cache_read_tokens"]
                for u in turn_usages
                if u["cache_read_tokens"] is not None
            )
            if has_cache
            else None
        )
        sum_total = (
            sum(u["total_tokens"] for u in turn_usages if u["total_tokens"] is not None)
            if has_total
            else None
        )

        if sum_total is None and sum_in is not None and not is_partial_telemetry:
            sum_total = reconstruct_total_tokens(
                input_tokens=sum_in,
                output_tokens=sum_out,
                thinking_tokens=sum_think,
                cache_read_tokens=sum_cache,
                adapter_name=resolved_adapter_name,
            )

        final_usage = {
            "input_tokens": sum_in,
            "output_tokens": sum_out,
            "thinking_tokens": sum_think,
            "cache_read_tokens": sum_cache,
            "total_tokens": sum_total,
        }
        field_completeness = {
            "input_tokens": has_in
            and not any_in_missing
            and not is_partial_turn_coverage,
            "output_tokens": has_out
            and not any_out_missing
            and not is_partial_turn_coverage,
            "thinking_tokens": has_think
            and not any_think_missing
            and not is_partial_turn_coverage,
            "cache_read_tokens": has_cache
            and not any_cache_missing
            and not is_partial_turn_coverage,
        }
    else:
        # TEL-02: Omit usage counters from a completed run -> unknown (None), NOT zero
        is_partial_telemetry = False
        final_usage = {
            "input_tokens": None,
            "output_tokens": None,
            "thinking_tokens": None,
            "cache_read_tokens": None,
            "total_tokens": None,
        }
        field_completeness = {
            "input_tokens": False,
            "output_tokens": False,
            "thinking_tokens": False,
            "cache_read_tokens": False,
        }

    tool_metrics = extract_ndjson_tool_metrics(parsed_events)
    if events_out is not None:
        events_out.extend(parsed_events)

    return {
        "task_id": task_id,
        "arm": arm,
        "model": model,
        "run_index": run_index,
        "timestamp": timestamp,
        "usage": final_usage,
        "num_turns": num_turns if num_turns > 0 else 1,
        "duration_seconds": duration_seconds,
        "has_usage": final_usage["input_tokens"] is not None,
        "has_run_complete": has_run_complete,
        "is_partial": is_partial_telemetry,
        "is_partial_turn_coverage": is_partial_turn_coverage,
        "turns_with_usage_count": len(turns_with_usage),
        "adapter_name": resolved_adapter_name,
        "field_completeness": field_completeness,
        "tool_metrics": tool_metrics,
        "acus_consumed": acus_consumed,
        "devin_session_id": devin_session_id,
    }


_EVIDENCE_HASH_CHUNK_BYTES = 64 * 1024


def _hash_evidence_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_EVIDENCE_HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def validate_evidence_file(
    file_path: Any,
    expected_hash: Optional[str] = None,
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Validate a referenced evidence artifact.
    Returns validation status, integrity boolean, exclusion reason, and actual SHA-256.
    """
    if not file_path:
        return {
            "status": "missing",
            "is_valid": False,
            "exclusion_reason": "evidence_file_missing",
            "actual_hash": None,
            "expected_hash": expected_hash,
        }
    cache_key: Optional[Tuple[str, Optional[str]]] = None
    if evidence_cache is not None:
        cache_key = (os.path.abspath(os.fspath(file_path)), expected_hash)
        cached = evidence_cache.get(cache_key)
        if cached is not None:
            return dict(cached)

    path = Path(file_path)
    try:
        actual_hash = _hash_evidence_file(path)
    except (FileNotFoundError, IsADirectoryError):
        result = {
            "status": "missing",
            "is_valid": False,
            "exclusion_reason": "evidence_file_missing",
            "actual_hash": None,
            "expected_hash": expected_hash,
        }
        if evidence_cache is not None and cache_key is not None:
            evidence_cache[cache_key] = result
            return dict(result)
        return result
    except (OSError, PermissionError) as exc:
        if not path.is_file():
            result = {
                "status": "missing",
                "is_valid": False,
                "exclusion_reason": "evidence_file_missing",
                "actual_hash": None,
                "expected_hash": expected_hash,
            }
        else:
            result = {
                "status": "unreadable",
                "is_valid": False,
                "exclusion_reason": f"evidence_file_unreadable: {exc}",
                "actual_hash": None,
                "expected_hash": expected_hash,
            }
        if evidence_cache is not None and cache_key is not None:
            evidence_cache[cache_key] = result
            return dict(result)
        return result

    if expected_hash:
        if actual_hash.lower() != expected_hash.lower():
            result = {
                "status": "invalid",
                "is_valid": False,
                "exclusion_reason": "evidence_hash_mismatch",
                "actual_hash": actual_hash,
                "expected_hash": expected_hash,
            }
            if evidence_cache is not None and cache_key is not None:
                evidence_cache[cache_key] = result
                return dict(result)
            return result

    result = {
        "status": "verified",
        "is_valid": True,
        "exclusion_reason": None,
        "actual_hash": actual_hash,
        "expected_hash": expected_hash or actual_hash,
    }
    if evidence_cache is not None and cache_key is not None:
        evidence_cache[cache_key] = result
        return dict(result)
    return result


_MAX_IO_WORKERS = min(4, max(2, (os.cpu_count() or 2) // 2))
_PARALLEL_IO_THRESHOLD = 16


def _io_worker_count(item_count: int) -> int:
    if item_count < _PARALLEL_IO_THRESHOLD:
        return 1
    return min(item_count, _MAX_IO_WORKERS)


def _validate_evidence_chunk(
    chunk: List[Tuple[Tuple[str, Optional[str]], Path, Any]],
) -> List[Tuple[Tuple[str, Optional[str]], Dict[str, Any]]]:
    return [
        (cache_key, validate_evidence_file(p, ev_hash))
        for cache_key, p, ev_hash in chunk
    ]


def _resolve_evidence_file_path(ev_ref: Any) -> Path:
    """Resolve an evidence reference path against CWD or DEFAULT_ROOT."""
    p = Path(ev_ref)
    if not p.is_file() and not p.is_absolute():
        candidate = DEFAULT_ROOT / p
        if candidate.is_file():
            p = candidate
    return p


def evaluate_run_provenance(
    run: Mapping[str, Any],
    capture_policy: str = "approved",
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
    _resolved_path_cache: Optional[Dict[str, Tuple[Path, bool, Optional[str]]]] = None,
) -> Dict[str, Any]:
    """
    Evaluate cost-independent provenance validity and base reporting category for a run.
    Optionally deduplicates disk SHA-256 checks via ``evidence_cache`` keyed by
    ``(resolved_path, expected_hash)``.
    """
    provenance_reasons: List[str] = []

    source_kind = str(run.get("source_kind", "unknown")).lower()
    evidence_status = str(run.get("evidence_status", "unverified")).lower()
    is_simulation = bool(run.get("is_simulation", 0))

    policy = (capture_policy or run.get("capture_policy") or "approved").lower()

    def _resolve_and_check(ev_ref: Any) -> Tuple[Path, bool, Optional[str]]:
        if _resolved_path_cache is not None:
            ref_key = str(ev_ref)
            cached_path = _resolved_path_cache.get(ref_key)
            if cached_path is not None:
                return cached_path
            p = _resolve_evidence_file_path(ev_ref)
            exists = p.is_file()
            resolved_str = str(p.resolve()) if exists else None
            entry = (p, exists, resolved_str)
            _resolved_path_cache[ref_key] = entry
            return entry
        p = _resolve_evidence_file_path(ev_ref)
        exists = p.is_file()
        resolved_str = str(p.resolve()) if exists else None
        return (p, exists, resolved_str)

    def _validate_cached(
        p: Path, ev_hash: Optional[str], resolved_str: Optional[str] = None
    ) -> Dict[str, Any]:
        if evidence_cache is None:
            return validate_evidence_file(p, ev_hash)
        cache_key = (
            resolved_str if resolved_str is not None else str(p.resolve()),
            ev_hash,
        )
        cached = evidence_cache.get(cache_key)
        if cached is None:
            cached = validate_evidence_file(p, ev_hash)
            evidence_cache[cache_key] = cached
        return cached

    category = "measured"
    if source_kind == "fixture":
        provenance_reasons.append("fixture_replay")
        category = "fixture"
    elif source_kind == "unknown":
        provenance_reasons.append("legacy_unknown_provenance")
        category = "historical"
    elif source_kind == "imported":
        category = "imported"
        if evidence_status != "verified":
            provenance_reasons.append("unverified_import")
        else:
            provenance_reasons.append("imported_record")
    elif source_kind == "live":
        ev_ref = run.get("evidence_ref")
        ev_hash = run.get("evidence_hash")

        # Under approved capture policy (default), require validated supporting evidence record
        if policy in ("approved", "strict", "enforced"):
            if not ev_ref:
                provenance_reasons.append("evidence_missing")
                category = "historical"
            elif not ev_hash:
                provenance_reasons.append("evidence_hash_missing")
                category = "historical"
            else:
                p, exists, resolved_str = _resolve_and_check(ev_ref)
                if exists:
                    val = _validate_cached(p, ev_hash, resolved_str)
                    if not val["is_valid"]:
                        category = "historical"
                        provenance_reasons.append(val["exclusion_reason"])
                else:
                    provenance_reasons.append("evidence_file_missing")
                    category = "historical"
        else:
            # Permissive / legacy testing policy
            if evidence_status != "verified":
                category = "historical"
                if evidence_status == "invalid":
                    provenance_reasons.append("evidence_hash_mismatch")
                elif evidence_status == "missing":
                    provenance_reasons.append("evidence_missing")
                else:
                    provenance_reasons.append("unverified_evidence")
            elif ev_ref and ev_hash:
                p, exists, resolved_str = _resolve_and_check(ev_ref)
                if exists:
                    val = _validate_cached(p, ev_hash, resolved_str)
                    if not val["is_valid"]:
                        category = "historical"
                        provenance_reasons.append(val["exclusion_reason"])
    else:
        category = "historical"
        provenance_reasons.append(f"unrecognized_source_{source_kind}")

    if is_simulation:
        provenance_reasons.append("simulation")
        if category == "measured":
            category = "simulation"

    provenance_valid = len(provenance_reasons) == 0 and category == "measured"

    # Pre-parse stored exclusion reasons once per run (cost-independent)
    stored_reasons_parsed: List[Any] = []
    stored_reasons = run.get("exclusion_reasons")
    if stored_reasons:
        if isinstance(stored_reasons, str):
            try:
                parsed_r = json.loads(stored_reasons)
                if isinstance(parsed_r, list):
                    stored_reasons_parsed.extend(parsed_r)
            except Exception:
                pass
        elif isinstance(stored_reasons, list):
            stored_reasons_parsed.extend(stored_reasons)

    return {
        "provenance_valid": provenance_valid,
        "base_category": category,
        "provenance_reasons": tuple(provenance_reasons),
        "stored_reasons": tuple(stored_reasons_parsed),
    }


def evaluate_run_eligibility(
    run: Mapping[str, Any],
    capture_policy: str = "approved",
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
    provenance: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Shared eligibility, provenance validation, cost completeness, and correctness evaluation rules.
    Decouples provenance validity, correctness evaluation, cost completeness, and comparison eligibility (Finding 1 & 5).
    When precomputed ``provenance`` is supplied, skips disk evidence hashing and evaluates only
    cost completeness, execution status, correctness, and exclusion reasons in memory.
    """
    prov = (
        provenance
        if provenance is not None
        else evaluate_run_provenance(
            run, capture_policy=capture_policy, evidence_cache=evidence_cache
        )
    )
    provenance_reasons: List[str] = list(prov["provenance_reasons"])
    category: str = str(prov["base_category"])
    provenance_valid: bool = bool(prov["provenance_valid"])

    cost_reasons: List[str] = []
    execution_reasons: List[str] = []
    correctness_reasons: List[str] = []

    cost_status = str(run.get("cost_status", "unknown")).lower()

    # Cost completeness evaluation
    input_tokens = run.get("input_tokens")
    output_tokens = run.get("output_tokens")
    is_cost_complete = True

    if input_tokens is None or output_tokens is None:
        cost_reasons.append("missing_usage_telemetry")
        is_cost_complete = False

    if cost_status in ("unavailable", "incomplete", "unknown"):
        cost_reasons.append(f"cost_{cost_status}")
        is_cost_complete = False

    # Execution status evaluation
    exec_status = str(run.get("execution_status", "completed") or "completed").lower()
    if exec_status not in ("completed", ""):
        execution_reasons.append(f"execution_{exec_status}")

    # Correctness evaluation (decoupled from cost and provenance)
    verif_status = str(run.get("verification_status", "not_run") or "not_run").lower()
    is_correct: Optional[bool] = None
    if verif_status == "passed":
        is_correct = True
    elif verif_status in ("failed", "evaluator_error"):
        is_correct = False
        correctness_reasons.append(f"verification_{verif_status}")

    # Parse stored exclusion reasons (reuse pre-parsed tuple when provenance came from snapshot)
    if "stored_reasons" in prov and provenance is not None:
        stored_reasons_parsed = list(prov["stored_reasons"])
    else:
        stored_reasons_parsed = []
        stored_reasons = run.get("exclusion_reasons")
        if stored_reasons:
            if isinstance(stored_reasons, str):
                try:
                    parsed_r = json.loads(stored_reasons)
                    if isinstance(parsed_r, list):
                        stored_reasons_parsed.extend(parsed_r)
                except Exception:
                    pass
            elif isinstance(stored_reasons, list):
                stored_reasons_parsed.extend(stored_reasons)

    # Previously saved flags are evidence too: a nominal status or dollar
    # amount cannot reverse an explicit unusable-telemetry classification.
    for reason in stored_reasons_parsed:
        if isinstance(reason, str) and reason in COST_EXCLUSION_REASONS:
            is_cost_complete = False
            if reason not in cost_reasons:
                cost_reasons.append(reason)

    # Measurement exclusion reasons: provenance, cost, and execution issues (NOT correctness failures)
    measurement_exclusion_reasons: List[str] = []
    for r_item in (
        provenance_reasons + cost_reasons + execution_reasons + stored_reasons_parsed
    ):
        if r_item not in measurement_exclusion_reasons:
            measurement_exclusion_reasons.append(r_item)

    all_reasons: List[str] = []
    for r_item in measurement_exclusion_reasons + correctness_reasons:
        if r_item not in all_reasons:
            all_reasons.append(r_item)

    # A staged run without its planned handoff measures a different procedure.
    # Keep verified evidence and cost, but exclude it from measured comparisons.
    missing_staged_plan = "phase1_plan_missing" in stored_reasons_parsed
    if (
        not provenance_valid or not is_cost_complete or missing_staged_plan
    ) and category == "measured":
        category = "historical"

    is_measurement_eligible = bool(
        category == "measured" and exec_status in ("completed", "") and is_cost_complete
    )
    # Comparison eligibility requires both measurement eligibility AND task correctness
    is_comparison_eligible = bool(is_measurement_eligible and is_correct is True)
    # is_eligible reflects measurement eligibility, so test failures remain measurable attempts
    is_eligible = is_measurement_eligible

    return {
        "is_eligible": is_eligible,
        "is_measurement_eligible": is_measurement_eligible,
        "is_comparison_eligible": is_comparison_eligible,
        "provenance_valid": provenance_valid,
        "category": category,
        "exclusion_reasons": all_reasons,
        "measurement_exclusion_reasons": measurement_exclusion_reasons,
        "is_cost_complete": is_cost_complete,
        "correctness_status": verif_status,
        "verification_status": verif_status,
        "is_correct": is_correct,
        "execution_status": exec_status,
        "provenance_reasons": provenance_reasons,
        "cost_reasons": cost_reasons,
        "execution_reasons": execution_reasons,
        "correctness_reasons": correctness_reasons,
    }


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    """Connect to SQLite database and ensure schema exists."""
    path = Path(db_path) if db_path else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout = 30000")
        if str(path) != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.Error:
        pass
    init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create schema tables if they do not already exist without altering existing tables."""
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='runs'")
    runs_table_exists = bool(cursor.fetchone())

    if not runs_table_exists:
        with conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    arm TEXT NOT NULL,
                    model TEXT NOT NULL,
                    run_index INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    thinking_tokens INTEGER,
                    cache_read_tokens INTEGER,
                    total_tokens INTEGER,
                    num_turns INTEGER NOT NULL,
                    duration_seconds REAL NOT NULL,
                    source_kind TEXT NOT NULL DEFAULT 'unknown',
                    evidence_status TEXT NOT NULL DEFAULT 'unverified',
                    exclusion_reasons TEXT,
                    evidence_ref TEXT,
                    evidence_hash TEXT,
                    import_id TEXT,
                    cost_status TEXT NOT NULL DEFAULT 'unknown',
                    cost_usd REAL,
                    acus_consumed REAL,
                    is_simulation INTEGER NOT NULL DEFAULT 0,
                    notes TEXT,
                    execution_status TEXT NOT NULL DEFAULT 'completed',
                    verification_status TEXT NOT NULL DEFAULT 'not_run',
                    manifest_id TEXT,
                    evaluator_hash TEXT,
                    tool_calls_count INTEGER,
                    tool_errors_count INTEGER,
                    max_consecutive_tool_streak INTEGER,
                    loop_detected INTEGER,
                    llm_calls_count INTEGER,
                    peak_context_tokens INTEGER,
                    avg_fresh_input_per_call REAL,
                    cache_bust_count INTEGER,
                    tools_per_llm_call REAL,
                    contract_version TEXT,
                    contract_hash TEXT
                );

                CREATE TABLE IF NOT EXISTS run_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    seq INTEGER NOT NULL,
                    phase TEXT NOT NULL,
                    tool_name TEXT,
                    target_path TEXT,
                    status TEXT NOT NULL,
                    diff_hash TEXT,
                    rollback_ref TEXT,
                    timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    prompt_path TEXT,
                    notes TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pricing (
                    model TEXT PRIMARY KEY,
                    input_usd_per_mtok REAL NOT NULL,
                    cache_read_usd_per_mtok REAL NOT NULL,
                    output_usd_per_mtok REAL NOT NULL,
                    source_url TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    pricing_mode TEXT,
                    provider_note TEXT,
                    cache_accounting TEXT DEFAULT 'separate',
                    thinking_usd_per_mtok REAL,
                    thinking_billed_as TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_runs_task_arm ON runs(task_id, arm);
                CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_import_id ON runs(import_id) WHERE import_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_run_events_run_id ON run_events(run_id, seq);

                CREATE TABLE IF NOT EXISTS campaign_locks (
                    campaign_id TEXT PRIMARY KEY,
                    pid INTEGER NOT NULL,
                    started_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS campaign_slots (
                    campaign_id TEXT NOT NULL,
                    slot_id TEXT NOT NULL,
                    plan_hash TEXT NOT NULL,
                    planned_order INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    arm TEXT NOT NULL,
                    model TEXT NOT NULL,
                    repetition_index INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempt_id TEXT,
                    run_id INTEGER,
                    estimated_cost_usd REAL,
                    cost_complete INTEGER,
                    reserved_cost_usd REAL,
                    error_message TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (campaign_id, slot_id)
                );
            """)
    else:
        # Check if table already has provenance columns; if so, ensure Phase 2+ runner columns exist
        cursor.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cursor.fetchall()}
        if "source_kind" in cols:
            with conn:
                if "execution_status" not in cols:
                    conn.execute(
                        "ALTER TABLE runs ADD COLUMN execution_status TEXT NOT NULL DEFAULT 'completed'"
                    )
                if "verification_status" not in cols:
                    conn.execute(
                        "ALTER TABLE runs ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'not_run'"
                    )
                if "manifest_id" not in cols:
                    conn.execute("ALTER TABLE runs ADD COLUMN manifest_id TEXT")
                if "evaluator_hash" not in cols:
                    conn.execute("ALTER TABLE runs ADD COLUMN evaluator_hash TEXT")
                if "tool_calls_count" not in cols:
                    conn.execute("ALTER TABLE runs ADD COLUMN tool_calls_count INTEGER")
                if "tool_errors_count" not in cols:
                    conn.execute(
                        "ALTER TABLE runs ADD COLUMN tool_errors_count INTEGER"
                    )
                if "max_consecutive_tool_streak" not in cols:
                    conn.execute(
                        "ALTER TABLE runs ADD COLUMN max_consecutive_tool_streak INTEGER"
                    )
                if "loop_detected" not in cols:
                    conn.execute("ALTER TABLE runs ADD COLUMN loop_detected INTEGER")
                if "acus_consumed" not in cols:
                    conn.execute("ALTER TABLE runs ADD COLUMN acus_consumed REAL")
                for col_name, col_type in _CACHE_DIAGNOSTIC_COLUMNS:
                    if col_name not in cols:
                        conn.execute(
                            f"ALTER TABLE runs ADD COLUMN {col_name} {col_type}"
                        )

        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS run_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    seq INTEGER NOT NULL,
                    phase TEXT NOT NULL,
                    tool_name TEXT,
                    target_path TEXT,
                    status TEXT NOT NULL,
                    diff_hash TEXT,
                    rollback_ref TEXT,
                    timestamp TEXT NOT NULL
                )
            """)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_run_events_run_id ON run_events(run_id, seq)"
            )

        # Ensure pricing columns exist on existing pricing tables
        cursor.execute("PRAGMA table_info(pricing)")
        p_cols = {row[1] for row in cursor.fetchall()}
        if p_cols:
            with conn:
                if "pricing_mode" not in p_cols:
                    conn.execute("ALTER TABLE pricing ADD COLUMN pricing_mode TEXT")
                if "provider_note" not in p_cols:
                    conn.execute("ALTER TABLE pricing ADD COLUMN provider_note TEXT")
                if "cache_accounting" not in p_cols:
                    conn.execute(
                        "ALTER TABLE pricing ADD COLUMN cache_accounting TEXT DEFAULT 'separate'"
                    )
                if "thinking_usd_per_mtok" not in p_cols:
                    conn.execute(
                        "ALTER TABLE pricing ADD COLUMN thinking_usd_per_mtok REAL"
                    )
                if "thinking_billed_as" not in p_cols:
                    conn.execute(
                        "ALTER TABLE pricing ADD COLUMN thinking_billed_as TEXT"
                    )

        with conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS campaign_locks (
                    campaign_id TEXT PRIMARY KEY,
                    pid INTEGER NOT NULL,
                    started_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS campaign_slots (
                    campaign_id TEXT NOT NULL,
                    slot_id TEXT NOT NULL,
                    plan_hash TEXT NOT NULL,
                    planned_order INTEGER NOT NULL,
                    task_id TEXT NOT NULL,
                    arm TEXT NOT NULL,
                    model TEXT NOT NULL,
                    repetition_index INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempt_id TEXT,
                    run_id INTEGER,
                    estimated_cost_usd REAL,
                    cost_complete INTEGER,
                    reserved_cost_usd REAL,
                    error_message TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (campaign_id, slot_id)
                );
            """)

    # Existing ledgers lack cost-completeness and dispatch reservation evidence.
    # Keep those fields NULL for legacy rows rather than inventing settled costs.
    slot_cols = {row[1] for row in conn.execute("PRAGMA table_info(campaign_slots)")}
    if not {"cost_complete", "reserved_cost_usd"}.issubset(slot_cols):
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            # Re-read after acquiring the write lock; another worker may have
            # upgraded the schema while we waited.
            slot_cols = {
                row[1] for row in conn.execute("PRAGMA table_info(campaign_slots)")
            }
            if "cost_complete" not in slot_cols:
                conn.execute(
                    "ALTER TABLE campaign_slots ADD COLUMN cost_complete INTEGER"
                )
            if "reserved_cost_usd" not in slot_cols:
                conn.execute(
                    "ALTER TABLE campaign_slots ADD COLUMN reserved_cost_usd REAL"
                )


def migrate_db(conn: sqlite3.Connection) -> bool:
    """
    Migrate a legacy database to the Phase 1 provenance schema transactionally.
    Safe to re-run (idempotent).
    Preserves all existing rows and values.
    Assigns legacy records:
      source_kind = 'unknown'
      evidence_status = 'unverified'
      exclusion_reasons = '["legacy_record_unknown_provenance"]'
      cost_status = 'unavailable'
      is_simulation = 0
    Returns True if migration was applied, False if already migrated.
    """
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(runs)")
    cols = {row[1]: row for row in cursor.fetchall()}

    if not cols:
        init_db(conn)
        return True

    # MIG-02: Idempotent check & Phase 2+ column / run_events upgrade
    if "source_kind" in cols:
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='run_events'"
        )
        run_events_exists = bool(cursor.fetchone())
        applied_upgrade = False
        with conn:
            if "execution_status" not in cols:
                conn.execute(
                    "ALTER TABLE runs ADD COLUMN execution_status TEXT NOT NULL DEFAULT 'completed'"
                )
                applied_upgrade = True
            if "verification_status" not in cols:
                conn.execute(
                    "ALTER TABLE runs ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'not_run'"
                )
                applied_upgrade = True
            if "manifest_id" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN manifest_id TEXT")
                applied_upgrade = True
            if "evaluator_hash" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN evaluator_hash TEXT")
                applied_upgrade = True
            if "tool_calls_count" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN tool_calls_count INTEGER")
                applied_upgrade = True
            if "tool_errors_count" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN tool_errors_count INTEGER")
                applied_upgrade = True
            if "max_consecutive_tool_streak" not in cols:
                conn.execute(
                    "ALTER TABLE runs ADD COLUMN max_consecutive_tool_streak INTEGER"
                )
                applied_upgrade = True
            if "loop_detected" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN loop_detected INTEGER")
                applied_upgrade = True
            if "acus_consumed" not in cols:
                conn.execute("ALTER TABLE runs ADD COLUMN acus_consumed REAL")
                applied_upgrade = True
            for col_name, col_type in _CACHE_DIAGNOSTIC_COLUMNS:
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col_name} {col_type}")
                    applied_upgrade = True
            if not run_events_exists:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS run_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id INTEGER NOT NULL,
                        seq INTEGER NOT NULL,
                        phase TEXT NOT NULL,
                        tool_name TEXT,
                        target_path TEXT,
                        status TEXT NOT NULL,
                        diff_hash TEXT,
                        rollback_ref TEXT,
                        timestamp TEXT NOT NULL
                    )
                """)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_run_events_run_id ON run_events(run_id, seq)"
                )
                applied_upgrade = True
        return applied_upgrade

    # MIG-03: Transactional migration with rollback safety
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("""
            CREATE TABLE runs__migrating (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id TEXT NOT NULL,
                arm TEXT NOT NULL,
                model TEXT NOT NULL,
                run_index INTEGER NOT NULL,
                timestamp TEXT NOT NULL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                thinking_tokens INTEGER,
                cache_read_tokens INTEGER,
                total_tokens INTEGER,
                num_turns INTEGER NOT NULL,
                duration_seconds REAL NOT NULL,
                source_kind TEXT NOT NULL DEFAULT 'unknown',
                evidence_status TEXT NOT NULL DEFAULT 'unverified',
                exclusion_reasons TEXT,
                evidence_ref TEXT,
                evidence_hash TEXT,
                import_id TEXT,
                cost_status TEXT NOT NULL DEFAULT 'unknown',
                cost_usd REAL,
                acus_consumed REAL,
                is_simulation INTEGER NOT NULL DEFAULT 0,
                notes TEXT,
                execution_status TEXT NOT NULL DEFAULT 'completed',
                verification_status TEXT NOT NULL DEFAULT 'not_run',
                manifest_id TEXT,
                evaluator_hash TEXT,
                tool_calls_count INTEGER,
                tool_errors_count INTEGER,
                max_consecutive_tool_streak INTEGER,
                loop_detected INTEGER,
                llm_calls_count INTEGER,
                peak_context_tokens INTEGER,
                avg_fresh_input_per_call REAL,
                cache_bust_count INTEGER,
                tools_per_llm_call REAL,
                contract_version TEXT,
                contract_hash TEXT
            )
        """)

        legacy_exclusion = json.dumps(["legacy_record_unknown_provenance"])
        conn.execute(
            """
            INSERT INTO runs__migrating (
                id, task_id, arm, model, run_index, timestamp,
                input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                total_tokens, num_turns, duration_seconds,
                source_kind, evidence_status, exclusion_reasons,
                cost_status, is_simulation
            )
            SELECT
                id, task_id, arm, model, run_index, timestamp,
                input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                total_tokens, num_turns, duration_seconds,
                'unknown', 'unverified', ?,
                'unavailable', 0
            FROM runs
        """,
            (legacy_exclusion,),
        )

        # Verify row counts match before dropping
        cursor.execute("SELECT COUNT(*) FROM runs")
        orig_count = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM runs__migrating")
        new_count = cursor.fetchone()[0]
        if orig_count != new_count:
            raise RuntimeError(
                f"Row count mismatch during migration: {orig_count} vs {new_count}"
            )

        conn.execute("DROP TABLE runs")
        conn.execute("ALTER TABLE runs__migrating RENAME TO runs")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_import_id ON runs(import_id) WHERE import_id IS NOT NULL"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_runs_task_arm ON runs(task_id, arm)"
        )

        # Ensure pricing columns exist
        pricing_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(pricing)").fetchall()
        }
        if "pricing_mode" not in pricing_columns:
            conn.execute("ALTER TABLE pricing ADD COLUMN pricing_mode TEXT")
        if "provider_note" not in pricing_columns:
            conn.execute("ALTER TABLE pricing ADD COLUMN provider_note TEXT")
        if "cache_accounting" not in pricing_columns:
            conn.execute(
                "ALTER TABLE pricing ADD COLUMN cache_accounting TEXT DEFAULT 'separate'"
            )
        if "thinking_usd_per_mtok" not in pricing_columns:
            conn.execute("ALTER TABLE pricing ADD COLUMN thinking_usd_per_mtok REAL")
        if "thinking_billed_as" not in pricing_columns:
            conn.execute("ALTER TABLE pricing ADD COLUMN thinking_billed_as TEXT")

        conn.execute("""
            CREATE TABLE IF NOT EXISTS run_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL,
                seq INTEGER NOT NULL,
                phase TEXT NOT NULL,
                tool_name TEXT,
                target_path TEXT,
                status TEXT NOT NULL,
                diff_hash TEXT,
                rollback_ref TEXT,
                timestamp TEXT NOT NULL
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_run_events_run_id ON run_events(run_id, seq)"
        )

        conn.commit()
        return True
    except Exception:
        conn.rollback()
        raise


def seed_pricing(
    pricing_path: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    prune: bool = False,
) -> int:
    """Seed pricing table from config/PRICING.json. Never hardcodes rates in code."""
    path = Path(pricing_path) if pricing_path else DEFAULT_PRICING_PATH
    if not path.exists():
        raise FileNotFoundError(f"Pricing configuration file not found at: {path}")

    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)

    models = data.get("models", {})
    if not models:
        raise ValueError(f"No models declared in pricing config: {path}")

    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    count = 0
    with conn:
        if prune:
            placeholders = ",".join("?" for _ in models)
            conn.execute(
                f"DELETE FROM pricing WHERE model NOT IN ({placeholders})",
                tuple(models.keys()),
            )
        for model_id, rates in models.items():
            conn.execute(
                """
                INSERT INTO pricing (
                    model, input_usd_per_mtok, cache_read_usd_per_mtok,
                    output_usd_per_mtok, source_url, fetched_at, pricing_mode, provider_note,
                    cache_accounting, thinking_usd_per_mtok, thinking_billed_as
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(model) DO UPDATE SET
                    input_usd_per_mtok = excluded.input_usd_per_mtok,
                    cache_read_usd_per_mtok = excluded.cache_read_usd_per_mtok,
                    output_usd_per_mtok = excluded.output_usd_per_mtok,
                    source_url = excluded.source_url,
                    fetched_at = excluded.fetched_at,
                    pricing_mode = excluded.pricing_mode,
                    provider_note = excluded.provider_note,
                    cache_accounting = excluded.cache_accounting,
                    thinking_usd_per_mtok = excluded.thinking_usd_per_mtok,
                    thinking_billed_as = excluded.thinking_billed_as
                """,
                (
                    model_id,
                    float(rates["input_usd_per_mtok"]),
                    float(rates["cache_read_usd_per_mtok"]),
                    float(rates["output_usd_per_mtok"]),
                    str(rates["source_url"]),
                    str(
                        rates.get("fetched_at", datetime.now(timezone.utc).isoformat())
                    ),
                    rates.get("pricing_mode"),
                    rates.get("provider_note"),
                    rates.get("cache_accounting", "separate"),
                    float(rates["thinking_usd_per_mtok"])
                    if "thinking_usd_per_mtok" in rates
                    else None,
                    rates.get("thinking_billed_as"),
                ),
            )
            count += 1

    if should_close:
        conn.close()

    return count


def _declared_pricing_models() -> Set[str]:
    """Model ids declared in config/PRICING.json."""
    with open(DEFAULT_PRICING_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    models = data.get("models") or {}
    return set(models) if isinstance(models, dict) else set()


def _load_declared_pricing_rows() -> Dict[str, Dict[str, Any]]:
    """Load declared pricing rows from config/PRICING.json normalized to DB column names."""
    with open(DEFAULT_PRICING_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    models = data.get("models") or {}
    if not isinstance(models, dict):
        return {}
    rows: Dict[str, Dict[str, Any]] = {}
    for model_id, rates in models.items():
        if not isinstance(rates, dict):
            continue
        rows[model_id] = {
            "model": model_id,
            "input_usd_per_mtok": float(rates["input_usd_per_mtok"]),
            "cache_read_usd_per_mtok": float(rates["cache_read_usd_per_mtok"]),
            "output_usd_per_mtok": float(rates["output_usd_per_mtok"]),
            "source_url": str(rates["source_url"]),
            "fetched_at": str(rates.get("fetched_at", "")),
            "pricing_mode": rates.get("pricing_mode"),
            "provider_note": rates.get("provider_note"),
            "cache_accounting": rates.get("cache_accounting", "separate"),
            "thinking_usd_per_mtok": (
                float(rates["thinking_usd_per_mtok"])
                if "thinking_usd_per_mtok" in rates
                else None
            ),
            "thinking_billed_as": rates.get("thinking_billed_as"),
        }
    return rows


def _run_arm_index_sort_key(row: Mapping[str, Any]) -> Tuple[bool, str, bool, Any]:
    """Match SQLite ORDER BY arm, run_index (NULLs first)."""
    arm = row.get("arm")
    ridx = row.get("run_index")
    return (
        arm is not None,
        str(arm) if arm is not None else "",
        ridx is not None,
        ridx if ridx is not None else 0,
    )


class LedgerSnapshot:
    """
    Immutable in-memory read model of the ledger ``runs`` and ``pricing`` tables.

    Constructed once per export or reporting call, pre-validating evidence files
    and provenance fields once per unique ``(resolved_path, expected_hash)`` so
    all downstream aggregations, cascade simulations, and campaign reports run
    purely in memory without repeated SQL queries or disk SHA-256 checks.
    """

    __slots__ = (
        "_capture_policy",
        "_runs",
        "_pricing_rows",
        "_pricing_by_model",
        "_runs_by_task_model",
        "_runs_by_task",
        "_task_model_keys",
        "_provenance_by_run_obj",
        "_provenance_by_run_id",
        "_run_by_id",
        "_sanitized_fields_by_run_obj",
        "_source_kind_counts",
        "_evidence_status_counts",
        "_frozen",
    )

    def __init__(
        self,
        *,
        runs: Sequence[Mapping[str, Any]],
        pricing_rows: Sequence[Mapping[str, Any]],
        evidence_cache: Optional[
            Dict[Tuple[str, Optional[str]], Dict[str, Any]]
        ] = None,
        capture_policy: str = "approved",
    ) -> None:
        object.__setattr__(self, "_frozen", False)
        policy_norm = (capture_policy or "approved").lower()
        object.__setattr__(self, "_capture_policy", policy_norm)

        frozen_pricing_rows: Tuple[Mapping[str, Any], ...] = tuple(
            MappingProxyType(dict(p)) for p in pricing_rows
        )
        pricing_map: Dict[str, Mapping[str, Any]] = {}
        for p in frozen_pricing_rows:
            mdl = p.get("model")
            if mdl is not None:
                pricing_map[str(mdl)] = p

        frozen_runs: Tuple[Mapping[str, Any], ...] = tuple(
            MappingProxyType(dict(r)) for r in runs
        )

        # Pre-validate provenance once per run with per-snapshot evidence deduplication
        if evidence_cache is None:
            evidence_cache = {}
        resolved_path_cache: Dict[str, Tuple[Path, bool, Optional[str]]] = {}
        parent_resolved_cache: Dict[Path, Path] = {}
        pending_validations: List[Tuple[Tuple[str, Optional[str]], Path, Any]] = []
        seen_pending: Set[Tuple[str, Optional[str]]] = set()

        for r in frozen_runs:
            if str(r.get("source_kind", "unknown")).lower() != "live":
                continue
            ev_ref = r.get("evidence_ref")
            ev_hash = r.get("evidence_hash")
            if not ev_ref or not ev_hash:
                continue
            eff_policy = (
                capture_policy or r.get("capture_policy") or "approved"
            ).lower()
            if eff_policy not in ("approved", "strict", "enforced"):
                if str(r.get("evidence_status", "unverified")).lower() != "verified":
                    continue
            ref_key = str(ev_ref)
            cached_path = resolved_path_cache.get(ref_key)
            if cached_path is None:
                p = _resolve_evidence_file_path(ev_ref)
                exists = p.is_file()
                if exists:
                    if p.is_symlink():
                        resolved_str: Optional[str] = str(p.resolve())
                    else:
                        parent = p.parent
                        resolved_parent = parent_resolved_cache.get(parent)
                        if resolved_parent is None:
                            resolved_parent = parent.resolve()
                            parent_resolved_cache[parent] = resolved_parent
                        resolved_str = str(resolved_parent / p.name)
                else:
                    resolved_str = None
                cached_path = (p, exists, resolved_str)
                resolved_path_cache[ref_key] = cached_path
            else:
                p, exists, resolved_str = cached_path
            if not exists or resolved_str is None:
                continue
            cache_key = (resolved_str, ev_hash)
            if cache_key not in evidence_cache and cache_key not in seen_pending:
                seen_pending.add(cache_key)
                pending_validations.append((cache_key, p, ev_hash))

        workers = _io_worker_count(len(pending_validations))
        if workers <= 1:
            for cache_key, p, ev_hash in pending_validations:
                evidence_cache[cache_key] = validate_evidence_file(p, ev_hash)
        else:
            chunk_size = (len(pending_validations) + workers - 1) // workers
            chunks = [
                pending_validations[i : i + chunk_size]
                for i in range(0, len(pending_validations), chunk_size)
            ]
            with ThreadPoolExecutor(max_workers=len(chunks)) as executor:
                for chunk_results in executor.map(_validate_evidence_chunk, chunks):
                    for cache_key, val_result in chunk_results:
                        evidence_cache[cache_key] = val_result

        prov_by_obj: Dict[int, Mapping[str, Any]] = {}
        prov_by_id: Dict[int, Mapping[str, Any]] = {}
        run_by_id: Dict[int, Mapping[str, Any]] = {}
        sanitized_by_obj: Dict[int, Tuple[Optional[str], Optional[str]]] = {}

        grouped_tm: Dict[Tuple[Any, Any], List[Mapping[str, Any]]] = {}
        grouped_task: Dict[Any, List[Mapping[str, Any]]] = {}

        source_kind_counts: Dict[Any, int] = {}
        evidence_status_counts: Dict[Any, int] = {}
        has_source_kind_col = bool(frozen_runs) and ("source_kind" in frozen_runs[0])
        has_evidence_status_col = bool(frozen_runs) and (
            "evidence_status" in frozen_runs[0]
        )

        for r in frozen_runs:
            prov = MappingProxyType(
                evaluate_run_provenance(
                    r,
                    capture_policy=capture_policy,
                    evidence_cache=evidence_cache,
                    _resolved_path_cache=resolved_path_cache,
                )
            )
            prov_by_obj[id(r)] = prov
            rid = r.get("id")
            if rid is not None:
                prov_by_id[rid] = prov
                run_by_id[rid] = r

            raw_ev_ref = r.get("evidence_ref")
            san_ev = (
                sanitize_export_text(_RE_PATH_SPLIT.split(str(raw_ev_ref))[-1])
                if raw_ev_ref
                else None
            )
            raw_notes = r.get("notes")
            san_notes = sanitize_export_text(str(raw_notes)) if raw_notes else None
            sanitized_by_obj[id(r)] = (san_ev, san_notes)

            tid = r.get("task_id")
            mdl = r.get("model")
            grouped_tm.setdefault((tid, mdl), []).append(r)
            grouped_task.setdefault(tid, []).append(r)

            if has_source_kind_col:
                sk = r["source_kind"]
                source_kind_counts[sk] = source_kind_counts.get(sk, 0) + 1
            if has_evidence_status_col:
                es = r["evidence_status"]
                evidence_status_counts[es] = evidence_status_counts.get(es, 0) + 1

        if frozen_runs and not has_source_kind_col:
            source_kind_counts = {"unknown": len(frozen_runs)}
        if frozen_runs and not has_evidence_status_col:
            evidence_status_counts = {"unverified": len(frozen_runs)}

        sorted_tm_keys = tuple(
            sorted(
                grouped_tm.keys(),
                key=lambda tm: (
                    tm[0] is not None,
                    str(tm[0]) if tm[0] is not None else "",
                    tm[1] is not None,
                    str(tm[1]) if tm[1] is not None else "",
                ),
            )
        )
        frozen_runs_by_tm = MappingProxyType(
            {
                k: tuple(sorted(v, key=_run_arm_index_sort_key))
                for k, v in grouped_tm.items()
            }
        )
        frozen_runs_by_task = MappingProxyType(
            {
                k: tuple(sorted(v, key=_run_arm_index_sort_key))
                for k, v in grouped_task.items()
            }
        )

        object.__setattr__(self, "_runs", frozen_runs)
        object.__setattr__(self, "_pricing_rows", frozen_pricing_rows)
        object.__setattr__(self, "_pricing_by_model", MappingProxyType(pricing_map))
        object.__setattr__(self, "_runs_by_task_model", frozen_runs_by_tm)
        object.__setattr__(self, "_runs_by_task", frozen_runs_by_task)
        object.__setattr__(self, "_task_model_keys", sorted_tm_keys)
        object.__setattr__(
            self, "_provenance_by_run_obj", MappingProxyType(prov_by_obj)
        )
        object.__setattr__(self, "_provenance_by_run_id", MappingProxyType(prov_by_id))
        object.__setattr__(self, "_run_by_id", MappingProxyType(run_by_id))
        object.__setattr__(
            self, "_sanitized_fields_by_run_obj", MappingProxyType(sanitized_by_obj)
        )
        object.__setattr__(
            self, "_source_kind_counts", MappingProxyType(source_kind_counts)
        )
        object.__setattr__(
            self, "_evidence_status_counts", MappingProxyType(evidence_status_counts)
        )
        object.__setattr__(self, "_frozen", True)

    def __setattr__(self, name: str, value: Any) -> None:
        if getattr(self, "_frozen", False):
            raise AttributeError("LedgerSnapshot is immutable")
        object.__setattr__(self, name, value)

    def __delattr__(self, name: str) -> None:
        raise AttributeError("LedgerSnapshot is immutable")

    @classmethod
    def from_connection(
        cls,
        conn: sqlite3.Connection,
        capture_policy: str = "approved",
        *,
        task_id: Optional[str] = None,
        model_filter: Optional[str] = None,
        extra_models: Iterable[str] = (),
    ) -> "LedgerSnapshot":
        """Load ``pricing`` and ``runs`` once from SQLite into an immutable snapshot."""
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM pricing")
        pricing_rows = [dict(r) for r in cursor.fetchall()]

        if task_id is not None and model_filter is not None:
            cursor.execute(
                "SELECT * FROM runs WHERE task_id = ? AND model = ? ORDER BY id ASC",
                (task_id, model_filter),
            )
        elif task_id is not None:
            cursor.execute(
                "SELECT * FROM runs WHERE task_id = ? ORDER BY id ASC",
                (task_id,),
            )
        else:
            cursor.execute("SELECT * FROM runs ORDER BY id ASC")
        raw_runs = [dict(r) for r in cursor.fetchall()]

        # Match get_pricing auto-seed semantics only when a needed declared model is absent
        present_models = {
            str(p["model"]) for p in pricing_rows if p.get("model") is not None
        }
        needed_models: Set[str] = {str(r["model"]) for r in raw_runs if r.get("model")}
        for em in extra_models:
            if em:
                needed_models.add(str(em))
        unresolved = {m for m in needed_models if m not in present_models}
        if unresolved:
            try:
                declared = _declared_pricing_models()
                missing_declared = declared - present_models
                if any(
                    m in missing_declared or base_model_id(m) in missing_declared
                    for m in unresolved
                ):
                    seed_pricing(conn=conn)
                    cursor.execute("SELECT * FROM pricing")
                    pricing_rows = [dict(r) for r in cursor.fetchall()]
            except Exception:
                pass

        return cls(
            runs=raw_runs, pricing_rows=pricing_rows, capture_policy=capture_policy
        )

    @classmethod
    def from_db(
        cls,
        db_path: Optional[Path] = None,
        conn: Optional[sqlite3.Connection] = None,
        capture_policy: str = "approved",
        *,
        task_id: Optional[str] = None,
        model_filter: Optional[str] = None,
        extra_models: Iterable[str] = (),
    ) -> "LedgerSnapshot":
        """Construct a snapshot from an existing connection or database path."""
        should_close = False
        if conn is None:
            conn = get_connection(db_path)
            should_close = True
        try:
            return cls.from_connection(
                conn,
                capture_policy=capture_policy,
                task_id=task_id,
                model_filter=model_filter,
                extra_models=extra_models,
            )
        finally:
            if should_close:
                conn.close()

    @property
    def capture_policy(self) -> str:
        return self._capture_policy

    @property
    def runs(self) -> Tuple[Mapping[str, Any], ...]:
        return self._runs

    @property
    def pricing_rows(self) -> Tuple[Mapping[str, Any], ...]:
        return self._pricing_rows

    @property
    def pricing_by_model(self) -> Mapping[str, Mapping[str, Any]]:
        return self._pricing_by_model

    @property
    def runs_by_task_model(
        self,
    ) -> Mapping[Tuple[Any, Any], Tuple[Mapping[str, Any], ...]]:
        return self._runs_by_task_model

    @property
    def runs_by_task(self) -> Mapping[Any, Tuple[Mapping[str, Any], ...]]:
        return self._runs_by_task

    @property
    def task_model_keys(self) -> Tuple[Tuple[Any, Any], ...]:
        return self._task_model_keys

    @property
    def source_kind_counts(self) -> Mapping[Any, int]:
        return self._source_kind_counts

    @property
    def evidence_status_counts(self) -> Mapping[Any, int]:
        return self._evidence_status_counts

    def get_pricing(self, model: str) -> Dict[str, Any]:
        """Resolve pricing rates in memory with base_model_id fallback."""
        rates = self._pricing_by_model.get(model)
        if rates is not None:
            return dict(rates)
        base = base_model_id(model)
        if base != model:
            rates = self._pricing_by_model.get(base)
            if rates is not None:
                return dict(rates)
        # Fallback for declared models if snapshot was created from an unseeded table
        try:
            declared = _load_declared_pricing_rows()
            if model in declared:
                return dict(declared[model])
            if base != model and base in declared:
                return dict(declared[base])
        except Exception:
            pass
        raise ValueError(
            f"Pricing not found for model '{model}'. "
            f"Add rates to config/PRICING.json and re-run seed."
        )

    def get_provenance(self, run: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
        """Return pre-validated provenance for a snapshot run proxy or run_id."""
        prov = self._provenance_by_run_obj.get(id(run))
        if prov is not None:
            return prov
        rid = run.get("id")
        if rid is not None:
            return self._provenance_by_run_id.get(rid)
        return None

    def get_provenance_by_run_id(self, run_id: int) -> Optional[Mapping[str, Any]]:
        """Return pre-validated provenance by database run id."""
        return self._provenance_by_run_id.get(run_id)

    def get_run_by_id(self, run_id: int) -> Optional[Mapping[str, Any]]:
        """Return the immutable raw run mapping by database run id."""
        return self._run_by_id.get(run_id)

    def get_sanitized_fields(
        self, run: Mapping[str, Any]
    ) -> Optional[Tuple[Optional[str], Optional[str]]]:
        """Return pre-sanitized (evidence_ref, notes) for a snapshot run proxy."""
        return self._sanitized_fields_by_run_obj.get(id(run))

    def get_runs_for_task(
        self,
        task_id: str,
        model_filter: Optional[str] = None,
    ) -> Tuple[Mapping[str, Any], ...]:
        """Return immutable run tuples sorted by (arm, run_index) for a task (and optional model)."""
        if model_filter is not None:
            return self._runs_by_task_model.get((task_id, model_filter), ())
        return self._runs_by_task.get(task_id, ())


def get_pricing(
    model: str,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    pricing_cache: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Retrieve pricing rates for a given model from DB (or pricing_cache), auto-seeding if needed."""
    if pricing_cache is not None:
        if model in pricing_cache:
            return dict(pricing_cache[model])
        base = base_model_id(model)
        if base != model and base in pricing_cache:
            return dict(pricing_cache[base])

        # Run auto-seed check only when a declared model is absent from the cache.
        try:
            declared = _declared_pricing_models()
            if model in declared or base in declared:
                should_close_seed = False
                seed_conn = conn
                if seed_conn is None:
                    seed_conn = get_connection(db_path)
                    should_close_seed = True
                try:
                    seed_pricing(conn=seed_conn)
                    seed_cursor = seed_conn.cursor()
                    seed_cursor.execute("SELECT * FROM pricing")
                    for r in seed_cursor.fetchall():
                        pricing_cache[r["model"]] = dict(r)
                finally:
                    if should_close_seed:
                        seed_conn.close()
                if model in pricing_cache:
                    return dict(pricing_cache[model])
                if base != model and base in pricing_cache:
                    return dict(pricing_cache[base])
        except Exception:
            pass

        raise ValueError(
            f"Pricing not found for model '{model}'. "
            f"Add rates to config/PRICING.json and re-run seed."
        )

    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    cursor = conn.cursor()
    cursor.execute("SELECT * FROM pricing WHERE model = ?", (model,))
    row = cursor.fetchone()

    if not row:
        # Seed only when a config-declared model that could satisfy this
        # lookup (the id itself or its effort-stripped base) is missing from
        # the table: a fresh table stays read-only and a table seeded from a
        # custom rate card is never overwritten by the bundled card.
        try:
            base = base_model_id(model)
            present = {r["model"] for r in cursor.execute("SELECT model FROM pricing")}
            missing = _declared_pricing_models() - present
            if model in missing or base in missing:
                seed_pricing(conn=conn)
                cursor.execute("SELECT * FROM pricing WHERE model = ?", (model,))
                row = cursor.fetchone()
        except Exception:
            pass

    if not row:
        # Effort-suffixed ids resolve to the base model's rate card.
        base = base_model_id(model)
        if base != model:
            cursor.execute("SELECT * FROM pricing WHERE model = ?", (base,))
            row = cursor.fetchone()

    if not row:
        if should_close:
            conn.close()
        raise ValueError(
            f"Pricing not found for model '{model}'. "
            f"Add rates to config/PRICING.json and re-run seed."
        )

    result = dict(row)
    if should_close:
        conn.close()
    return result


def calculate_cost_detailed(
    input_tokens: Optional[int],
    cache_read_tokens: Optional[int],
    output_tokens: Optional[int],
    model: str,
    thinking_tokens: Optional[int] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    is_simulation: bool = False,
    is_partial: bool = False,
    pricing_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    snapshot: Optional["LedgerSnapshot"] = None,
) -> Dict[str, Any]:
    """
    Compute cache-aware USD cost for token profile with provider semantics.
    Enforces ACC-01 to ACC-07 and TEL-02.
    """
    if input_tokens is None or output_tokens is None:
        return {
            "cost_usd": None,
            "cost_status": "unavailable",
            "reasons": ["missing_usage_telemetry"],
            "rates": None,
        }

    try:
        rates = (
            snapshot.get_pricing(model)
            if snapshot is not None
            else get_pricing(
                model, conn=conn, db_path=db_path, pricing_cache=pricing_cache
            )
        )
    except ValueError:
        return {
            "cost_usd": None,
            "cost_status": "unavailable",
            "reasons": ["model_rate_absent"],
            "rates": None,
        }

    thinking = thinking_tokens or 0
    thinking_cost = 0.0
    thinking_billed_as = rates.get("thinking_billed_as")
    # Some providers report reasoning as a subset of total output.
    if thinking > 0 and thinking_billed_as != "included_in_output":
        thinking_rate = rates.get("thinking_usd_per_mtok")
        if thinking_billed_as == "output":
            thinking_cost = thinking * rates["output_usd_per_mtok"]
        elif thinking_rate is not None:
            thinking_cost = thinking * float(thinking_rate)
        else:
            return {
                "cost_usd": None,
                "cost_status": "unavailable",
                "reasons": ["thinking_token_pricing_unspecified"],
                "rates": rates,
            }

    cache_read = cache_read_tokens or 0
    inp = input_tokens or 0
    cache_mode = rates.get("cache_accounting", "separate")

    if cache_mode == "subset":
        uncached_input = max(0, inp - cache_read)
        input_cost = uncached_input * rates["input_usd_per_mtok"]
        cache_cost = cache_read * rates["cache_read_usd_per_mtok"]
    elif cache_mode == "separate":
        input_cost = inp * rates["input_usd_per_mtok"]
        cache_cost = cache_read * rates["cache_read_usd_per_mtok"]
    else:
        return {
            "cost_usd": None,
            "cost_status": "unavailable",
            "reasons": [f"unknown_cache_accounting_{cache_mode}"],
            "rates": rates,
        }

    out = output_tokens or 0
    output_cost = out * rates["output_usd_per_mtok"]

    total_micro_usd = input_cost + cache_cost + output_cost + thinking_cost
    cost_usd = round(total_micro_usd / 1_000_000.0, 6)

    reasons: List[str] = []
    if is_simulation:
        cost_status = "simulation"
        reasons.append("simulation")
    elif is_partial:
        cost_status = "incomplete"
        reasons.append("partial_telemetry")
    else:
        cost_status = "usage_estimate"

    return {
        "cost_usd": cost_usd,
        "cost_status": cost_status,
        "reasons": reasons,
        "rates": rates,
    }


def calculate_cost(
    input_tokens: Optional[int],
    cache_read_tokens: Optional[int],
    output_tokens: Optional[int],
    model: str,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    thinking_tokens: Optional[int] = None,
    is_simulation: bool = False,
    is_partial: bool = False,
) -> Optional[float]:
    res = calculate_cost_detailed(
        input_tokens=input_tokens,
        cache_read_tokens=cache_read_tokens,
        output_tokens=output_tokens,
        model=model,
        thinking_tokens=thinking_tokens,
        conn=conn,
        db_path=db_path,
        is_simulation=is_simulation,
        is_partial=is_partial,
    )
    return res["cost_usd"]


def record_task(
    task_id: str,
    prompt_path: Optional[str] = None,
    notes: Optional[str] = None,
    created_at: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> None:
    """Record or update a task entry."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    timestamp = created_at or datetime.now(timezone.utc).isoformat()
    with conn:
        conn.execute(
            """
            INSERT INTO tasks (id, prompt_path, notes, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                prompt_path = COALESCE(excluded.prompt_path, tasks.prompt_path),
                notes = COALESCE(excluded.notes, tasks.notes)
            """,
            (task_id, prompt_path, notes, timestamp),
        )

    if should_close:
        conn.close()


def clear_task_runs(
    task_id: str,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    arm: Optional[str] = None,
) -> int:
    """Clear previous experimental runs for a task to allow clean idempotent re-runs."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    with conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='run_events'"
        )
        has_run_events = bool(cursor.fetchone())
        if arm:
            if has_run_events:
                conn.execute(
                    "DELETE FROM run_events WHERE run_id IN (SELECT id FROM runs WHERE task_id = ? AND arm = ?)",
                    (task_id, arm),
                )
            cursor = conn.execute(
                "DELETE FROM runs WHERE task_id = ? AND arm = ?", (task_id, arm)
            )
        else:
            if has_run_events:
                conn.execute(
                    "DELETE FROM run_events WHERE run_id IN (SELECT id FROM runs WHERE task_id = ?)",
                    (task_id,),
                )
            cursor = conn.execute("DELETE FROM runs WHERE task_id = ?", (task_id,))
        count = cursor.rowcount

    if should_close:
        conn.close()

    return count


def usage_accounting_state(
    usage: Mapping[str, Any], rates: Optional[Mapping[str, Any]]
) -> str:
    """Classify exact receipt counters under one applicable rate-card schema.

    A missing counter or unknown schema is incomplete, not zero. A subset
    counter cannot exceed its containing counter, and separate counters must
    contribute to the observed total. This check is additive only after each
    individual receipt has passed.
    """
    keys = (
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "thinking_tokens",
        "total_tokens",
    )
    values = [usage.get(key) for key in keys]
    if any(
        value is not None
        and (not isinstance(value, int) or isinstance(value, bool) or value < 0)
        for value in values
    ):
        return "conflict"
    inp, out, cache, think, total = values
    if rates is None or any(value is None for value in (inp, out, cache, total)):
        return "incomplete"
    cache_mode = rates.get("cache_accounting")
    thinking_subset = rates.get("thinking_billed_as") == "included_in_output"
    if cache_mode not in ("subset", "separate") or (
        think is None and not thinking_subset
    ):
        return "incomplete"
    expected = (
        inp
        + out
        + (cache if cache_mode == "separate" else 0)
        + (0 if thinking_subset else think)
    )
    if (
        total != expected
        or (cache_mode == "subset" and cache > inp)
        or (thinking_subset and think is not None and think > out)
    ):
        return "conflict"
    return "complete"


def record_run(
    task_id: str,
    arm: str,
    model: str,
    run_index: int,
    timestamp: str,
    input_tokens: Optional[int],
    output_tokens: Optional[int],
    thinking_tokens: Optional[int] = None,
    cache_read_tokens: Optional[int] = None,
    total_tokens: Optional[int] = None,
    num_turns: int = 1,
    duration_seconds: float = 0.0,
    source_kind: str = "unknown",
    evidence_status: str = "unverified",
    exclusion_reasons: Optional[List[str]] = None,
    evidence_ref: Optional[str] = None,
    evidence_hash: Optional[str] = None,
    import_id: Optional[str] = None,
    cost_status: Optional[str] = None,
    cost_usd: Optional[float] = None,
    acus_consumed: Optional[float] = None,
    is_simulation: bool = False,
    notes: Optional[str] = None,
    execution_status: str = "completed",
    verification_status: str = "not_run",
    manifest_id: Optional[str] = None,
    evaluator_hash: Optional[str] = None,
    tool_calls_count: Optional[int] = None,
    tool_errors_count: Optional[int] = None,
    max_consecutive_tool_streak: Optional[int] = None,
    loop_detected: Optional[Any] = None,
    llm_calls_count: Optional[int] = None,
    peak_context_tokens: Optional[int] = None,
    avg_fresh_input_per_call: Optional[float] = None,
    cache_bust_count: Optional[int] = None,
    tools_per_llm_call: Optional[float] = None,
    contract_version: Optional[str] = None,
    contract_hash: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    validate_live_total: bool = False,
    phase_usages: Optional[Sequence[Mapping[str, Any]]] = None,
) -> int:
    """Record a run into the SQLite ledger with full provenance and accounting metadata."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    record_task(task_id, conn=conn)

    # Do not reconstruct a missing total from telemetry already known incomplete.
    is_part = cost_status == "incomplete" or "partial_telemetry" in (
        exclusion_reasons or []
    )
    price_uncertain = any(
        reason in (exclusion_reasons or []) for reason in UNPRICEABLE_USAGE_REASONS
    )
    if validate_live_total and not is_part and not price_uncertain:
        # Recheck each staged receipt with the same rate card used at the
        # persistence boundary, even if the earlier runner check passed.
        # Contradictory phases may otherwise cancel in aggregate arithmetic.
        try:
            rates = get_pricing(model, conn=conn, db_path=db_path)
        except ValueError:
            rates = None
        aggregate_usage = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read_tokens,
            "thinking_tokens": thinking_tokens,
            "total_tokens": total_tokens,
        }
        states = [
            usage_accounting_state(receipt, rates)
            for receipt in [aggregate_usage, *(phase_usages or [])]
        ]
        if "conflict" in states or "incomplete" in states:
            is_part = True
            if exclusion_reasons is None:
                exclusion_reasons = []
            if "conflict" in states:
                total_tokens = None
                price_uncertain = True
                if "telemetry_conflict" not in exclusion_reasons:
                    exclusion_reasons.append("telemetry_conflict")
            if "partial_telemetry" not in exclusion_reasons:
                exclusion_reasons.append("partial_telemetry")
    if (
        total_tokens is None
        and input_tokens is not None
        and not is_part
        and not price_uncertain
    ):
        rates = None
        try:
            rates = get_pricing(model, conn=conn, db_path=db_path)
        except Exception:
            pass
        cache_mode = rates.get("cache_accounting") if rates else None
        total_tokens = reconstruct_total_tokens(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            thinking_tokens=thinking_tokens,
            cache_read_tokens=cache_read_tokens,
            adapter_name=cache_mode,
        )

    # Ensure non-null execution and verification statuses
    if not execution_status:
        execution_status = "completed"
    if not verification_status:
        verification_status = "not_run"

    # Lifecycle status implications
    if execution_status == "timed_out":
        if exclusion_reasons is None:
            exclusion_reasons = []
        if "timeout" not in exclusion_reasons:
            exclusion_reasons.append("timeout")
    elif execution_status == "interrupted":
        if exclusion_reasons is None:
            exclusion_reasons = []
        if "interrupted_attempt" not in exclusion_reasons:
            exclusion_reasons.append("interrupted_attempt")
    elif execution_status == "failed":
        if exclusion_reasons is None:
            exclusion_reasons = []
        if "execution_failed" not in exclusion_reasons:
            exclusion_reasons.append("execution_failed")

    if verification_status == "evaluator_error":
        if exclusion_reasons is None:
            exclusion_reasons = []
        if "evaluator_error" not in exclusion_reasons:
            exclusion_reasons.append("evaluator_error")

    # Calculate cost if not provided (Devin ACUs are metadata only; never converted to USD)
    validated_acus = validate_acus_consumed(acus_consumed)
    if price_uncertain:
        # The requested rate cannot price unknown/mixed actual usage, and
        # contradictory counters cannot support even a reliable partial estimate.
        cost_usd = None
        cost_status = "incomplete"
    elif cost_usd is None and input_tokens is not None:
        cost_calc = calculate_cost_detailed(
            input_tokens=input_tokens,
            cache_read_tokens=cache_read_tokens,
            output_tokens=output_tokens,
            model=model,
            thinking_tokens=thinking_tokens,
            conn=conn,
            db_path=db_path,
            is_simulation=is_simulation,
            is_partial=is_part,
        )
        cost_usd = cost_calc["cost_usd"]
        if not cost_status or is_part:
            cost_status = "incomplete" if is_part else cost_calc["cost_status"]
        if cost_calc["reasons"]:
            if exclusion_reasons is None:
                exclusion_reasons = []
            for r in cost_calc["reasons"]:
                if r not in exclusion_reasons:
                    exclusion_reasons.append(r)
    elif is_part:
        cost_status = "incomplete"
    elif cost_status is None:
        cost_status = "unavailable" if input_tokens is None else "usage_estimate"

    if input_tokens is None:
        if exclusion_reasons is None:
            exclusion_reasons = []
        if "missing_usage_telemetry" not in exclusion_reasons:
            exclusion_reasons.append("missing_usage_telemetry")

    reasons_json = json.dumps(exclusion_reasons) if exclusion_reasons else None

    # Determine if table has phase 1 or phase 2 columns
    cursor = conn.cursor()
    cursor.execute("PRAGMA table_info(runs)")
    cols = {row[1] for row in cursor.fetchall()}

    loop_val = (1 if loop_detected else 0) if loop_detected is not None else None

    with conn:
        if "source_kind" in cols:
            insert_fields: List[Tuple[str, Any]] = [
                ("task_id", task_id),
                ("arm", arm),
                ("model", model),
                ("run_index", run_index),
                ("timestamp", timestamp),
                ("input_tokens", input_tokens),
                ("output_tokens", output_tokens),
                ("thinking_tokens", thinking_tokens),
                ("cache_read_tokens", cache_read_tokens),
                ("total_tokens", total_tokens),
                ("num_turns", int(num_turns)),
                ("duration_seconds", float(duration_seconds)),
                ("source_kind", source_kind),
                ("evidence_status", evidence_status),
                ("exclusion_reasons", reasons_json),
                ("evidence_ref", evidence_ref),
                ("evidence_hash", evidence_hash),
                ("import_id", import_id),
                ("cost_status", cost_status),
                ("cost_usd", cost_usd),
                ("is_simulation", 1 if is_simulation else 0),
                ("notes", notes),
            ]
            optional_fields: List[Tuple[str, Any]] = [
                ("acus_consumed", validated_acus),
                ("execution_status", execution_status),
                ("verification_status", verification_status),
                ("manifest_id", manifest_id),
                ("evaluator_hash", evaluator_hash),
                ("tool_calls_count", tool_calls_count),
                ("tool_errors_count", tool_errors_count),
                ("max_consecutive_tool_streak", max_consecutive_tool_streak),
                ("loop_detected", loop_val),
                ("llm_calls_count", llm_calls_count),
                ("peak_context_tokens", peak_context_tokens),
                ("avg_fresh_input_per_call", avg_fresh_input_per_call),
                ("cache_bust_count", cache_bust_count),
                ("tools_per_llm_call", tools_per_llm_call),
                ("contract_version", contract_version),
                ("contract_hash", contract_hash),
            ]
            for col_name, col_val in optional_fields:
                if col_name in cols:
                    insert_fields.append((col_name, col_val))

            col_names = ", ".join(k for k, _ in insert_fields)
            placeholders = ", ".join("?" for _ in insert_fields)
            cursor = conn.execute(
                f"INSERT INTO runs ({col_names}) VALUES ({placeholders})",
                tuple(v for _, v in insert_fields),
            )
        else:
            # Legacy table fallback: insert into legacy schema
            cursor = conn.execute(
                """
                INSERT INTO runs (
                    task_id, arm, model, run_index, timestamp,
                    input_tokens, output_tokens, thinking_tokens, cache_read_tokens,
                    total_tokens, num_turns, duration_seconds
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    arm,
                    model,
                    run_index,
                    timestamp,
                    int(input_tokens or 0),
                    int(output_tokens or 0),
                    int(thinking_tokens or 0),
                    int(cache_read_tokens or 0),
                    int(total_tokens or 0),
                    int(num_turns),
                    float(duration_seconds),
                ),
            )
        run_id = cursor.lastrowid

    if should_close:
        conn.close()

    return run_id


def record_run_event(
    run_id: int,
    seq: int,
    phase: str,
    status: str,
    tool_name: Optional[str] = None,
    target_path: Optional[str] = None,
    diff_hash: Optional[str] = None,
    rollback_ref: Optional[str] = None,
    timestamp: Optional[str] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Persist a single provenance / state-transition event for a run in run_events."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    ts = timestamp or datetime.now(timezone.utc).isoformat()
    with conn:
        cursor = conn.execute(
            """
            INSERT INTO run_events (
                run_id, seq, phase, tool_name, target_path,
                status, diff_hash, rollback_ref, timestamp
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(run_id),
                int(seq),
                str(phase),
                tool_name,
                target_path,
                str(status),
                diff_hash,
                rollback_ref,
                ts,
            ),
        )
        event_id = int(cursor.lastrowid)

    if should_close:
        conn.close()

    return event_id


def record_run_events(
    events: Iterable[Mapping[str, Any]],
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> int:
    """Persist multiple provenance / state-transition events for a run in a single SQLite transaction."""
    event_list = list(events)
    if not event_list:
        return 0

    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    try:
        default_ts = datetime.now(timezone.utc).isoformat()
        rows = [
            (
                int(ev["run_id"]),
                int(ev["seq"]),
                str(ev["phase"]) if ev["phase"] is not None else None,
                ev.get("tool_name"),
                ev.get("target_path"),
                str(ev["status"]) if ev["status"] is not None else None,
                ev.get("diff_hash"),
                ev.get("rollback_ref"),
                ev.get("timestamp") or default_ts,
            )
            for ev in event_list
        ]
        # "with conn" commits a caller's pending work, and doesn't begin a
        # transaction in SQLite autocommit mode. Own only the batch here.
        nested = conn.in_transaction
        conn.execute("SAVEPOINT batch_run_events" if nested else "BEGIN")
        try:
            conn.executemany(
                """
                INSERT INTO run_events (
                    run_id, seq, phase, tool_name, target_path,
                    status, diff_hash, rollback_ref, timestamp
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.execute("RELEASE batch_run_events" if nested else "COMMIT")
        except BaseException:
            if nested:
                conn.execute("ROLLBACK TO batch_run_events")
                conn.execute("RELEASE batch_run_events")
            else:
                conn.execute("ROLLBACK")
            raise
        return len(rows)
    finally:
        if should_close:
            conn.close()


def get_run_events(
    run_id: int,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Retrieve ordered state-transition and tool events for a given run_id."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='run_events'"
        )
        if not cursor.fetchone():
            return []
        cursor.execute(
            "SELECT * FROM run_events WHERE run_id = ? ORDER BY seq ASC, id ASC",
            (int(run_id),),
        )
        return [dict(r) for r in cursor.fetchall()]
    finally:
        if should_close:
            conn.close()


def _resolve_evidence_path(
    ev_ref: str, workspace_root: Optional[Path] = None
) -> Optional[Path]:
    """Resolve an evidence_ref path directly or relative to workspace_root."""
    root = Path(workspace_root) if workspace_root is not None else WORKSPACE_ROOT
    p = Path(ev_ref)
    if not p.is_file() and not p.is_absolute():
        candidate = root / p
        if candidate.is_file():
            p = candidate
    return p if p.is_file() else None


def backfill_tool_metrics_from_evidence(
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> int:
    """
    Idempotently populate tool_calls_count, tool_errors_count,
    max_consecutive_tool_streak, and loop_detected for runs rows whose
    evidence_ref exists on disk and tool_calls_count IS NULL.
    """
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    updated = 0
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cursor.fetchall()}
        if "tool_calls_count" not in cols:
            if "source_kind" in cols:
                init_db(conn)
            else:
                return 0

        cursor.execute(
            """
            SELECT id, evidence_ref FROM runs
            WHERE tool_calls_count IS NULL
              AND evidence_ref IS NOT NULL
              AND evidence_ref != ''
            """
        )
        candidates = cursor.fetchall()

        with conn:
            for row in candidates:
                p = _resolve_evidence_path(row["evidence_ref"])
                if p is None:
                    continue
                try:
                    metrics = extract_ndjson_tool_metrics(p)
                except Exception:
                    continue
                conn.execute(
                    """
                    UPDATE runs
                    SET tool_calls_count = ?,
                        tool_errors_count = ?,
                        max_consecutive_tool_streak = ?,
                        loop_detected = ?
                    WHERE id = ? AND tool_calls_count IS NULL
                    """,
                    (
                        metrics["tool_calls_count"],
                        metrics["tool_errors_count"],
                        metrics["max_consecutive_tool_streak"],
                        1 if metrics["loop_detected"] else 0,
                        row["id"],
                    ),
                )
                updated += 1
        return updated
    finally:
        if should_close:
            conn.close()


def backfill_cache_diagnostics_from_evidence(
    conn: Optional[sqlite3.Connection] = None,
    workspace_root: Optional[Path] = WORKSPACE_ROOT,
    db_path: Optional[Path] = None,
) -> int:
    """
    Idempotently populate llm_calls_count, peak_context_tokens,
    avg_fresh_input_per_call, cache_bust_count, and tools_per_llm_call for runs
    rows whose evidence_ref exists on disk and llm_calls_count IS NULL.
    """
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    root = Path(workspace_root) if workspace_root is not None else WORKSPACE_ROOT
    updated = 0
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cursor.fetchall()}
        if "llm_calls_count" not in cols:
            if "source_kind" in cols:
                init_db(conn)
            else:
                return 0

        cursor.execute(
            """
            SELECT id, evidence_ref, tool_calls_count FROM runs
            WHERE llm_calls_count IS NULL
              AND evidence_ref IS NOT NULL
              AND evidence_ref != ''
            """
        )
        candidates = cursor.fetchall()

        with conn:
            for row in candidates:
                p = _resolve_evidence_path(row["evidence_ref"], workspace_root=root)
                if p is None:
                    continue
                try:
                    diag = extract_ndjson_cache_diagnostics(
                        p,
                        tool_calls_count=row["tool_calls_count"],
                    )
                except Exception:
                    continue
                if diag["llm_calls_count"] is None:
                    continue
                conn.execute(
                    """
                    UPDATE runs
                    SET llm_calls_count = ?,
                        peak_context_tokens = ?,
                        avg_fresh_input_per_call = ?,
                        cache_bust_count = ?,
                        tools_per_llm_call = ?
                    WHERE id = ? AND llm_calls_count IS NULL
                    """,
                    (
                        diag["llm_calls_count"],
                        diag["peak_context_tokens"],
                        diag["avg_fresh_input_per_call"],
                        diag["cache_bust_count"],
                        diag["tools_per_llm_call"],
                        row["id"],
                    ),
                )
                updated += 1
        return updated
    finally:
        if should_close:
            conn.close()


_ORPHAN_EVIDENCE_RE = re.compile(
    r"^live_(?P<task_id>[A-Za-z0-9-]+?)(?:_(?P<model_slug>[a-z0-9][a-z0-9._-]+))?_(?P<arm>baseline|icm|icm_lite|icm_v2|icm_v3|icm_staged|icm-subagents|delegation)(?:_(?P<phase>phase[12]))?_run(?P<run_idx>\d+)_(?P<epoch>\d+)\.ndjson$"
)


def import_orphan_evidence_runs(
    evidence_dir: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> int:
    """
    Idempotently import unreferenced live_*.ndjson evidence files into runs
    as source_kind='imported', evidence_status='verified', excluded from
    measured cost/savings totals. Returns count of newly imported rows.
    """
    ev_dir = (
        Path(evidence_dir)
        if evidence_dir is not None
        else DEFAULT_ROOT / "experiments" / "evidence"
    )
    if not ev_dir.is_dir():
        return 0

    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    imported = 0
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT evidence_ref, import_id FROM runs")
        existing_basenames = set()
        existing_imports = set()
        for row in cursor.fetchall():
            if row["evidence_ref"]:
                existing_basenames.add(
                    Path(str(row["evidence_ref"]).replace("\\", "/")).name
                )
            if row["import_id"]:
                existing_imports.add(str(row["import_id"]))

        for p in sorted(ev_dir.glob("live_*.ndjson")):
            import_id = f"orphan:{p.name}"
            if p.name in existing_basenames or import_id in existing_imports:
                continue

            m = _ORPHAN_EVIDENCE_RE.match(p.name)
            if not m or m.group("phase"):
                continue
            task_id = m.group("task_id")
            arm = m.group("arm")
            epoch = int(m.group("epoch"))

            raw_bytes = p.read_bytes()
            ev_hash = hashlib.sha256(raw_bytes).hexdigest()
            lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
            if not lines:
                continue

            events: List[Dict[str, Any]] = []
            parsed = validate_and_parse_telemetry(lines, events_out=events)
            tool_m = parsed["tool_metrics"]
            cache_diag = extract_ndjson_cache_diagnostics(
                events,
                tool_calls_count=tool_m["tool_calls_count"],
            )
            u = parsed["usage"]

            model = "gemini-3.8-flash-low"
            resp_text = ""
            for ev_obj in events:
                if ev_obj.get("event") == "init" and isinstance(
                    ev_obj.get("init"), dict
                ):
                    if ev_obj["init"].get("model"):
                        model = str(ev_obj["init"]["model"])
                elif ev_obj.get("event") == "result":
                    res = ev_obj.get("result")
                    if isinstance(res, str):
                        try:
                            res = ast.literal_eval(res)
                        except Exception:
                            res = {}
                    if isinstance(res, dict):
                        resp_text = str(res.get("response") or "")

            if arm == "baseline" and ("ICM" in resp_text or "TSK-" in resp_text):
                reasons = ["superseded_or_contaminated_baseline"]
            else:
                reasons = ["superseded_prior_attempt"]

            cursor.execute(
                "SELECT COALESCE(MAX(run_index), 0) FROM runs WHERE task_id = ? AND arm = ?",
                (task_id, arm),
            )
            next_run_idx = int(cursor.fetchone()[0]) + 1

            try:
                rel_ref = p.resolve().relative_to(DEFAULT_ROOT.resolve()).as_posix()
            except ValueError:
                rel_ref = str(p)

            ts = datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat()
            record_run(
                task_id=task_id,
                arm=arm,
                model=model,
                run_index=next_run_idx,
                timestamp=ts,
                input_tokens=u["input_tokens"],
                output_tokens=u["output_tokens"],
                thinking_tokens=u.get("thinking_tokens"),
                cache_read_tokens=u.get("cache_read_tokens"),
                total_tokens=u["total_tokens"],
                num_turns=parsed["num_turns"],
                duration_seconds=parsed["duration_seconds"],
                source_kind="imported",
                evidence_status="verified",
                exclusion_reasons=reasons,
                evidence_ref=rel_ref,
                evidence_hash=ev_hash,
                import_id=import_id,
                notes="Archived prior live NDJSON attempt imported for provenance completeness; excluded from measured cost aggregates.",
                execution_status="completed",
                verification_status="not_run",
                tool_calls_count=tool_m["tool_calls_count"],
                tool_errors_count=tool_m["tool_errors_count"],
                max_consecutive_tool_streak=tool_m["max_consecutive_tool_streak"],
                loop_detected=tool_m["loop_detected"],
                llm_calls_count=cache_diag["llm_calls_count"],
                peak_context_tokens=cache_diag["peak_context_tokens"],
                avg_fresh_input_per_call=cache_diag["avg_fresh_input_per_call"],
                cache_bust_count=cache_diag["cache_bust_count"],
                tools_per_llm_call=cache_diag["tools_per_llm_call"],
                conn=conn,
            )
            existing_basenames.add(p.name)
            existing_imports.add(import_id)
            imported += 1

        return imported
    finally:
        if should_close:
            conn.close()


def import_run(
    conn: sqlite3.Connection,
    run_dict: Dict[str, Any],
    db_path: Optional[Path] = None,
) -> int:
    """
    Import a run record with provenance and duplicate conflict handling.
    - IMP-01: Idempotent duplicate ingestion returns existing run ID without duplicating.
    - IMP-02: Same import_id with conflicting content raises DuplicateConflictError.
    - PROV-03: Telemetry without verified source evidence classified as unverified import.
    """
    task_id = run_dict["task_id"]
    arm = run_dict["arm"]
    model = run_dict["model"]
    run_index = int(run_dict["run_index"])
    timestamp = run_dict.get("timestamp") or datetime.now(timezone.utc).isoformat()

    import_id = run_dict.get("import_id")
    if not import_id:
        ts = run_dict.get("timestamp")
        if ts:
            import_id = f"{task_id}:{arm}:{run_index}:{ts}"
        else:
            import_id = f"{task_id}:{arm}:{run_index}"

    # Check for existing run by import_id
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM runs WHERE import_id = ?", (import_id,))
    existing = cursor.fetchone()

    if existing:
        ex = dict(existing)
        diffs = []
        for fld in ("task_id", "arm", "model"):
            if run_dict.get(fld) != ex.get(fld):
                diffs.append(
                    f"{fld} (existing: {ex.get(fld)} vs new: {run_dict.get(fld)})"
                )
        if int(run_dict.get("run_index", 0)) != int(ex.get("run_index", 0)):
            diffs.append(
                f"run_index (existing: {ex.get('run_index')} vs new: {run_dict.get('run_index')})"
            )
        for fld in ("input_tokens", "output_tokens"):
            if run_dict.get(fld) != ex.get(fld):
                diffs.append(
                    f"{fld} (existing: {ex.get(fld)} vs new: {run_dict.get(fld)})"
                )
        for fld in ("cache_read_tokens", "thinking_tokens"):
            v_new = run_dict.get(fld)
            v_ex = ex.get(fld)
            if (v_new or 0) != (v_ex or 0):
                diffs.append(f"{fld} (existing: {v_ex} vs new: {v_new})")
        new_acus = validate_acus_consumed(run_dict.get("acus_consumed"))
        ex_acus = validate_acus_consumed(ex.get("acus_consumed"))
        if (new_acus is None) != (ex_acus is None) or (
            new_acus is not None
            and ex_acus is not None
            and abs(new_acus - ex_acus) > 1e-6
        ):
            diffs.append(f"acus_consumed (existing: {ex_acus} vs new: {new_acus})")
        if "num_turns" in run_dict and int(run_dict["num_turns"]) != int(
            ex.get("num_turns", 1)
        ):
            diffs.append(
                f"num_turns (existing: {ex.get('num_turns')} vs new: {run_dict['num_turns']})"
            )
        if (
            "duration_seconds" in run_dict
            and abs(
                float(run_dict["duration_seconds"])
                - float(ex.get("duration_seconds", 0.0))
            )
            > 1e-4
        ):
            diffs.append(
                f"duration_seconds (existing: {ex.get('duration_seconds')} vs new: {run_dict['duration_seconds']})"
            )
        if diffs:
            raise DuplicateConflictError(
                f"Conflicting import for import_id '{import_id}': {', '.join(diffs)}"
            )
        # Idempotent match (IMP-01)
        return ex["id"]

    source_kind = run_dict.get("source_kind", "imported")
    evidence_ref = run_dict.get("evidence_ref")
    evidence_hash = run_dict.get("evidence_hash")
    exclusion_reasons = list(run_dict.get("exclusion_reasons") or [])

    # An imported record cannot claim live origin; imports are classified as imported (or fixture/unknown if so declared).
    if source_kind not in ("fixture", "unknown", "imported"):
        source_kind = "imported"

    if evidence_ref:
        val = validate_evidence_file(evidence_ref, evidence_hash)
        evidence_status = val["status"]
        if not val["is_valid"]:
            exclusion_reasons.append(val["exclusion_reason"])
    else:
        # PROV-03: Without evidence file, cannot be verified
        evidence_status = "unverified"
        if "unverified_import" not in exclusion_reasons and source_kind == "imported":
            exclusion_reasons.append("unverified_import")

    # Cost calculation
    cost_info = calculate_cost_detailed(
        input_tokens=run_dict.get("input_tokens"),
        cache_read_tokens=run_dict.get("cache_read_tokens"),
        output_tokens=run_dict.get("output_tokens"),
        model=model,
        thinking_tokens=run_dict.get("thinking_tokens"),
        conn=conn,
        db_path=db_path,
        is_simulation=bool(run_dict.get("is_simulation", 0)),
        is_partial=bool(run_dict.get("is_partial", False)),
    )
    cost_usd = (
        run_dict.get("cost_usd")
        if run_dict.get("cost_usd") is not None
        else cost_info["cost_usd"]
    )
    cost_status = run_dict.get("cost_status") or cost_info["cost_status"]
    if cost_info["reasons"]:
        for r in cost_info["reasons"]:
            if r not in exclusion_reasons:
                exclusion_reasons.append(r)

    total_tokens = run_dict.get("total_tokens")
    if total_tokens is None and run_dict.get("input_tokens") is not None:
        adapter = run_dict.get("adapter_name") or run_dict.get("cache_accounting")
        if not adapter:
            try:
                rates = get_pricing(model, conn=conn, db_path=db_path)
                adapter = rates.get("cache_accounting") if rates else None
            except Exception:
                pass
        total_tokens = reconstruct_total_tokens(
            input_tokens=run_dict.get("input_tokens"),
            output_tokens=run_dict.get("output_tokens"),
            thinking_tokens=run_dict.get("thinking_tokens"),
            cache_read_tokens=run_dict.get("cache_read_tokens"),
            adapter_name=adapter,
        )

    run_id = record_run(
        task_id=task_id,
        arm=arm,
        model=model,
        run_index=run_index,
        timestamp=timestamp,
        input_tokens=run_dict.get("input_tokens"),
        output_tokens=run_dict.get("output_tokens"),
        thinking_tokens=run_dict.get("thinking_tokens"),
        cache_read_tokens=run_dict.get("cache_read_tokens"),
        total_tokens=total_tokens,
        num_turns=run_dict.get("num_turns", 1),
        duration_seconds=run_dict.get("duration_seconds", 0.0),
        source_kind=source_kind,
        evidence_status=evidence_status,
        exclusion_reasons=exclusion_reasons,
        evidence_ref=evidence_ref,
        evidence_hash=evidence_hash,
        import_id=import_id,
        cost_status=cost_status,
        cost_usd=cost_usd,
        acus_consumed=run_dict.get("acus_consumed"),
        is_simulation=bool(run_dict.get("is_simulation", 0)),
        notes=run_dict.get("notes"),
        execution_status=run_dict.get("execution_status") or "completed",
        verification_status=run_dict.get("verification_status") or "not_run",
        manifest_id=run_dict.get("manifest_id"),
        evaluator_hash=run_dict.get("evaluator_hash"),
        tool_calls_count=run_dict.get("tool_calls_count"),
        tool_errors_count=run_dict.get("tool_errors_count"),
        max_consecutive_tool_streak=run_dict.get("max_consecutive_tool_streak"),
        loop_detected=run_dict.get("loop_detected"),
        llm_calls_count=run_dict.get("llm_calls_count"),
        peak_context_tokens=run_dict.get("peak_context_tokens"),
        avg_fresh_input_per_call=run_dict.get("avg_fresh_input_per_call"),
        cache_bust_count=run_dict.get("cache_bust_count"),
        tools_per_llm_call=run_dict.get("tools_per_llm_call"),
        contract_version=run_dict.get("contract_version"),
        contract_hash=run_dict.get("contract_hash"),
        conn=conn,
        db_path=db_path,
    )
    return run_id


def _compute_arm_efficiency_metrics(arm_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute pass-rate, cost/tokens per passing patch, and tool/loop/cache metrics over arm rows."""
    verified_count = len(
        [r for r in arm_rows if r.get("verification_status") == "passed"]
    )
    pass_rate = (verified_count / len(arm_rows)) if arm_rows else None
    # Compute per-pass metrics over telemetry-bearing rows only, so runs with
    # cost_status="unavailable" / null token counters don't null the aggregate.
    cost_rows = [r for r in arm_rows if r.get("cost_usd") is not None]
    cost_passes = len(
        [r for r in cost_rows if r.get("verification_status") == "passed"]
    )
    cost_per_passing_patch_usd = (
        sum(r["cost_usd"] for r in cost_rows) / cost_passes if cost_passes > 0 else None
    )
    token_rows = [r for r in arm_rows if r.get("total_tokens") is not None]
    token_passes = len(
        [r for r in token_rows if r.get("verification_status") == "passed"]
    )
    tokens_per_passing_patch = (
        sum(r["total_tokens"] for r in token_rows) / token_passes
        if token_passes > 0
        else None
    )
    total_tool_calls = sum(
        int(r["tool_calls_count"])
        for r in arm_rows
        if r.get("tool_calls_count") is not None
    )
    total_tool_errors = sum(
        int(r["tool_errors_count"])
        for r in arm_rows
        if r.get("tool_errors_count") is not None
    )
    loop_runs_count = sum(1 for r in arm_rows if bool(r.get("loop_detected")))

    llm_vals = [
        float(r["llm_calls_count"])
        for r in arm_rows
        if r.get("llm_calls_count") is not None
    ]
    tpl_vals = [
        float(r["tools_per_llm_call"])
        for r in arm_rows
        if r.get("tools_per_llm_call") is not None
    ]
    fresh_vals = [
        float(r["avg_fresh_input_per_call"])
        for r in arm_rows
        if r.get("avg_fresh_input_per_call") is not None
    ]
    peak_vals = [
        int(r["peak_context_tokens"])
        for r in arm_rows
        if r.get("peak_context_tokens") is not None
    ]
    bust_vals = [
        int(r["cache_bust_count"])
        for r in arm_rows
        if r.get("cache_bust_count") is not None
    ]

    return {
        "passed_count": verified_count,
        "pass_rate": pass_rate,
        "cost_per_passing_patch_usd": cost_per_passing_patch_usd,
        "tokens_per_passing_patch": tokens_per_passing_patch,
        "total_tool_calls": total_tool_calls,
        "total_tool_errors": total_tool_errors,
        "loop_runs_count": loop_runs_count,
        "mean_llm_calls": (sum(llm_vals) / len(llm_vals)) if llm_vals else None,
        "mean_tools_per_llm_call": (sum(tpl_vals) / len(tpl_vals))
        if tpl_vals
        else None,
        "mean_avg_fresh_input_per_call": (sum(fresh_vals) / len(fresh_vals))
        if fresh_vals
        else None,
        "peak_context_tokens": max(peak_vals) if peak_vals else None,
        "total_cache_busts": sum(bust_vals) if bust_vals else None,
    }


def _compute_task_summary_with_rows(
    task_id: str,
    conn: Optional[sqlite3.Connection] = None,
    model_override: Optional[str] = None,
    include_all: bool = False,
    capture_policy: str = "approved",
    model_filter: Optional[str] = None,
    preloaded_rows: Optional[List[Dict[str, Any]]] = None,
    pricing_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
    snapshot: Optional["LedgerSnapshot"] = None,
    include_task_details: bool = True,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Internal helper returning (task_summary_dict, enriched_rows)."""
    if snapshot is None and preloaded_rows is not None:
        snapshot = LedgerSnapshot(
            runs=preloaded_rows,
            pricing_rows=list(pricing_cache.values())
            if pricing_cache is not None
            else [dict(row) for row in conn.execute("SELECT * FROM pricing")]
            if conn is not None
            else [],
            capture_policy=capture_policy,
            evidence_cache=evidence_cache,
        )
    if snapshot is None:
        if conn is None:
            raise ValueError("Either conn or snapshot must be provided")
        snapshot = LedgerSnapshot.from_connection(
            conn,
            capture_policy=capture_policy,
            task_id=task_id,
            model_filter=model_filter,
            extra_models=(model_override,) if model_override else (),
        )

    raw_proxies = snapshot.get_runs_for_task(task_id, model_filter=model_filter)
    if not raw_proxies:
        return {
            "task_id": task_id,
            "model": model_filter,
            "series_id": f"{task_id}::{model_filter or ''}",
            "has_measured_data": False,
            "status": "empty",
            "total_runs": 0,
            "measured_runs_count": 0,
            "comparison_eligible_runs_count": 0,
            "passed_runs_count": 0,
            "failed_runs_count": 0,
            "cost_incomplete_runs_count": 0,
            "arms": {},
            "savings": None,
        }, []

    is_sim = model_override is not None
    policy_norm = (capture_policy or "approved").lower()
    use_snapshot_prov = snapshot.capture_policy == policy_norm
    fallback_evidence_cache: Optional[
        Dict[Tuple[str, Optional[str]], Dict[str, Any]]
    ] = None if use_snapshot_prov else {}

    rows: List[Dict[str, Any]] = []
    sanitized_by_row: Dict[int, Optional[Tuple[Optional[str], Optional[str]]]] = {}
    for raw_proxy in raw_proxies:
        r = dict(raw_proxy)
        sanitized_by_row[id(r)] = snapshot.get_sanitized_fields(raw_proxy)
        model_to_use = model_override or r["model"]
        is_row_partial = (r.get("cost_status") == "incomplete") or (
            isinstance(r.get("exclusion_reasons"), str)
            and "partial_telemetry" in r["exclusion_reasons"]
        )
        cost_info = calculate_cost_detailed(
            r["input_tokens"],
            r["cache_read_tokens"],
            r["output_tokens"],
            model_to_use,
            thinking_tokens=r.get("thinking_tokens"),
            snapshot=snapshot,
            is_simulation=is_sim or bool(r.get("is_simulation", 0)),
            is_partial=is_row_partial,
        )
        if not is_sim and r.get("cost_status") in ("unavailable", "incomplete"):
            pass
        else:
            r["cost_status"] = cost_info["cost_status"]

        if r.get("cost_usd") is None or is_sim:
            r["cost_usd"] = cost_info["cost_usd"]

        prov = snapshot.get_provenance(raw_proxy) if use_snapshot_prov else None
        elig = evaluate_run_eligibility(
            r,
            capture_policy=capture_policy,
            provenance=prov,
            evidence_cache=fallback_evidence_cache,
        )
        r["is_eligible"] = elig["is_eligible"]
        r["is_measurement_eligible"] = elig["is_measurement_eligible"]
        r["is_comparison_eligible"] = elig["is_comparison_eligible"]
        r["provenance_valid"] = elig["provenance_valid"]
        r["reporting_category"] = elig["category"]
        r["exclusion_reasons"] = elig["exclusion_reasons"]
        r["is_cost_complete"] = elig["is_cost_complete"]
        r["correctness_status"] = elig["correctness_status"]
        r["is_correct"] = elig["is_correct"]

        if is_sim:
            r["is_simulation"] = 1
        rows.append(r)

    # Partition runs
    measured_runs = [
        r
        for r in rows
        if r["reporting_category"] == "measured" and not r.get("is_simulation")
    ]
    sim_measured_runs = [
        r
        for r in rows
        if r["reporting_category"] == "measured"
        and r.get("input_tokens") is not None
        and r.get("cost_status") not in ("unavailable", "incomplete")
    ]
    fixture_runs = [r for r in rows if r["reporting_category"] == "fixture"]
    historical_runs = [r for r in rows if r["reporting_category"] == "historical"]
    imported_runs = [r for r in rows if r["reporting_category"] == "imported"]
    simulated_runs = [
        r
        for r in rows
        if r.get("is_simulation") or r["reporting_category"] == "simulation"
    ]

    if is_sim:
        active_runs = (
            [r for r in sim_measured_runs if r.get("is_comparison_eligible")]
            if not include_all
            else sim_measured_runs
        )
    else:
        active_runs = (
            [r for r in measured_runs if r.get("is_comparison_eligible")]
            if not include_all
            else rows
        )

    has_measured = len(active_runs) > 0

    arms_data: Dict[str, List[Dict[str, Any]]] = {}
    for r in active_runs:
        arm = r["arm"].lower()
        if arm not in arms_data:
            arms_data[arm] = []
        arms_data[arm].append(r)

    if not include_task_details:
        # Fast aggregate-only path for cascade simulations that only consume savings totals
        if not active_runs or len(arms_data) == 0:
            return {
                "task_id": task_id,
                "model": model_filter or (rows[0]["model"] if rows else None),
                "has_measured_data": False,
                "arms": {},
                "governed_arm": None,
            }, rows

        gov_arm = _select_governed_arm(arms_data)

        arms_lite: Dict[str, Any] = {}
        for arm_name, q_runs in arms_data.items():
            arms_lite[arm_name] = {
                "n": len(q_runs),
                "runs": q_runs,
            }
        has_valid_pair_costs = (
            "baseline" in arms_data
            and gov_arm is not None
            and any(r.get("cost_usd") is not None for r in arms_data["baseline"])
            and any(r.get("cost_usd") is not None for r in arms_data[gov_arm])
        )
        return {
            "task_id": task_id,
            "model": model_filter or (rows[0]["model"] if rows else None),
            "has_measured_data": has_measured,
            "arms": arms_lite,
            "governed_arm": gov_arm if has_valid_pair_costs else None,
        }, rows

    task_exc_reasons: List[str] = []
    for r in rows:
        reasons = r.get("exclusion_reasons") or []
        if isinstance(reasons, str):
            try:
                reasons = json.loads(reasons)
            except Exception:
                reasons = [reasons]
        for re_item in reasons:
            if re_item not in task_exc_reasons:
                task_exc_reasons.append(str(re_item))

    series_model = model_filter or (rows[0]["model"] if rows else None)
    summary: Dict[str, Any] = {
        "task_id": task_id,
        "model": series_model,
        "series_id": f"{task_id}::{series_model or ''}",
        "has_measured_data": has_measured,
        "is_simulation": is_sim,
        "total_runs": len(rows),
        "scheduled_count": len(rows),
        "completed_count": len(
            [r for r in rows if r.get("execution_status") == "completed"]
        ),
        "verified_count": len(
            [r for r in rows if r.get("verification_status") == "passed"]
        ),
        "failed_count": len(
            [
                r
                for r in rows
                if r.get("verification_status") in ("failed", "evaluator_error")
                or r.get("execution_status") == "failed"
            ]
        ),
        "excluded_count": len([r for r in rows if not r.get("is_comparison_eligible")]),
        "cost_eligible_count": len(
            [
                r
                for r in rows
                if r.get("is_measurement_eligible") and r.get("cost_usd") is not None
            ]
        ),
        "exclusion_reasons": task_exc_reasons,
        "source_kinds": sorted(
            list({str(r.get("source_kind") or "unknown") for r in rows})
        ),
        "evidence_statuses": sorted(
            list({str(r.get("evidence_status") or "unverified") for r in rows})
        ),
        "measured_runs_count": len(measured_runs)
        if not is_sim
        else len(sim_measured_runs),
        "comparison_eligible_runs_count": len(
            [r for r in rows if r.get("is_comparison_eligible")]
        ),
        "passed_runs_count": len(
            [r for r in rows if r.get("verification_status") == "passed"]
        ),
        "failed_runs_count": len(
            [
                r
                for r in rows
                if r.get("verification_status") in ("failed", "evaluator_error")
            ]
        ),
        "unverified_runs_count": len(
            [r for r in rows if r.get("verification_status") == "not_run"]
        ),
        "cost_incomplete_runs_count": len(
            [r for r in rows if not r.get("is_cost_complete")]
        ),
        "fixture_runs_count": len(fixture_runs),
        "historical_runs_count": len(historical_runs),
        "imported_runs_count": len(imported_runs),
        "simulated_runs_count": len(simulated_runs),
        "arms": {},
        "savings": None,
        "excluded_runs": [
            to_public_run(r, pre_sanitized=sanitized_by_row.get(id(r)))
            for r in rows
            if not r.get("is_comparison_eligible")
        ],
    }

    # Populate per-arm metrics for all arms present in rows
    distinct_arms = sorted(list({r["arm"].lower() for r in rows}))
    for arm_name in distinct_arms:
        all_arm_rows = [r for r in rows if r["arm"].lower() == arm_name]
        qualifying_runs = arms_data.get(arm_name, [])
        telemetry_runs = (
            qualifying_runs
            if qualifying_runs
            else [
                r
                for r in all_arm_rows
                if r.get("source_kind") == "live"
                and r.get("evidence_status") == "verified"
                and r.get("execution_status") == "completed"
            ]
        )
        valid_costs = [
            r["cost_usd"] for r in qualifying_runs if r["cost_usd"] is not None
        ]
        inputs = [
            r["input_tokens"] for r in telemetry_runs if r["input_tokens"] is not None
        ]
        caches = [
            r["cache_read_tokens"]
            for r in telemetry_runs
            if r["cache_read_tokens"] is not None
        ]
        outputs = [
            r["output_tokens"] for r in telemetry_runs if r["output_tokens"] is not None
        ]
        totals = [
            r["total_tokens"] for r in telemetry_runs if r["total_tokens"] is not None
        ]
        thinkings = [
            r["thinking_tokens"]
            for r in telemetry_runs
            if r.get("thinking_tokens") is not None
        ]
        turns = [r["num_turns"] for r in telemetry_runs]
        durations = [r["duration_seconds"] for r in telemetry_runs]

        mean_cost = sum(valid_costs) / len(valid_costs) if valid_costs else None
        min_cost = min(valid_costs) if valid_costs else None
        max_cost = max(valid_costs) if valid_costs else None

        mean_input = (sum(inputs) / len(inputs)) if inputs else None
        mean_cache = (sum(caches) / len(caches)) if caches else None
        total_prompt = (mean_input or 0) + (mean_cache or 0)
        cache_hit_ratio = (
            (mean_cache / total_prompt)
            if (total_prompt > 0 and mean_cache is not None)
            else 0.0
        )

        arm_exc_reasons: List[str] = []
        for r in all_arm_rows:
            reasons = r.get("exclusion_reasons") or []
            if isinstance(reasons, str):
                try:
                    reasons = json.loads(reasons)
                except Exception:
                    reasons = [reasons]
            for re_item in reasons:
                if re_item not in arm_exc_reasons:
                    arm_exc_reasons.append(str(re_item))

        source_kinds = sorted(
            list({str(r.get("source_kind") or "unknown") for r in all_arm_rows})
        )
        evidence_statuses = sorted(
            list({str(r.get("evidence_status") or "unverified") for r in all_arm_rows})
        )
        active_eff_rows = [
            r for r in all_arm_rows if r.get("source_kind") != "imported"
        ] or all_arm_rows
        eff = _compute_arm_efficiency_metrics(active_eff_rows)

        summary["arms"][arm_name] = {
            "n": len(qualifying_runs),
            "cost_complete_n": len(valid_costs),
            "scheduled_count": len(all_arm_rows),
            "evaluated_count": len(active_eff_rows),
            "completed_count": len(
                [r for r in all_arm_rows if r.get("execution_status") == "completed"]
            ),
            "verified_count": eff["passed_count"],
            "passed_count": eff["passed_count"],
            "pass_rate": eff["pass_rate"],
            "cost_per_passing_patch_usd": eff["cost_per_passing_patch_usd"],
            "tokens_per_passing_patch": eff["tokens_per_passing_patch"],
            "total_tool_calls": eff["total_tool_calls"],
            "total_tool_errors": eff["total_tool_errors"],
            "loop_runs_count": eff["loop_runs_count"],
            "mean_llm_calls": eff["mean_llm_calls"],
            "mean_tools_per_llm_call": eff["mean_tools_per_llm_call"],
            "mean_avg_fresh_input_per_call": eff["mean_avg_fresh_input_per_call"],
            "peak_context_tokens": eff["peak_context_tokens"],
            "total_cache_busts": eff["total_cache_busts"],
            "failed_count": len(
                [
                    r
                    for r in all_arm_rows
                    if r.get("verification_status") in ("failed", "evaluator_error")
                    or r.get("execution_status") == "failed"
                ]
            ),
            "excluded_count": len(
                [r for r in all_arm_rows if not r.get("is_comparison_eligible")]
            ),
            "cost_eligible_count": len(
                [
                    r
                    for r in all_arm_rows
                    if r.get("is_measurement_eligible")
                    and r.get("cost_usd") is not None
                ]
            ),
            "exclusion_reasons": arm_exc_reasons,
            "source_kinds": source_kinds,
            "evidence_statuses": evidence_statuses,
            "model": model_override or all_arm_rows[0]["model"],
            "mean_cost_usd": mean_cost,
            "min_cost_usd": min_cost,
            "max_cost_usd": max_cost,
            "mean_input_tokens": mean_input,
            "mean_cache_read_tokens": mean_cache,
            "mean_output_tokens": (sum(outputs) / len(outputs)) if outputs else None,
            "mean_thinking_tokens": (sum(thinkings) / len(thinkings))
            if thinkings
            else None,
            "mean_total_tokens": (sum(totals) / len(totals)) if totals else None,
            "mean_num_turns": (sum(turns) / len(turns)) if turns else 0,
            "mean_duration_seconds": (sum(durations) / len(durations))
            if durations
            else 0.0,
            "cache_hit_ratio": cache_hit_ratio,
            "runs": [
                to_public_run(r, pre_sanitized=sanitized_by_row.get(id(r)))
                for r in qualifying_runs
            ],
        }

    is_task_demo = bool(not has_measured and len(rows) > 0)
    summary["is_demo_report"] = is_task_demo

    if not active_runs or len(arms_data) == 0:
        summary["status"] = "no_eligible_measured_runs"
        return summary, rows

    # Compare baseline vs governed arm
    gov_arm = None
    for candidate in _GOVERNED_ARM_PRIORITY:
        if candidate in summary["arms"] and summary["arms"][candidate]["n"] > 0:
            gov_arm = candidate
            break
    if gov_arm is None:
        for k in summary["arms"]:
            if k != "baseline" and summary["arms"][k]["n"] > 0:
                gov_arm = k
                break

    if "baseline" in summary["arms"] and gov_arm:
        b = summary["arms"]["baseline"]
        i = summary["arms"][gov_arm]

        if b["mean_cost_usd"] is not None and i["mean_cost_usd"] is not None:
            cost_diff = b["mean_cost_usd"] - i["mean_cost_usd"]
            cost_pct = (
                (cost_diff / b["mean_cost_usd"] * 100.0)
                if b["mean_cost_usd"] > 0
                else None
            )
            tokens_diff = (
                (b["mean_total_tokens"] - i["mean_total_tokens"])
                if (
                    b["mean_total_tokens"] is not None
                    and i["mean_total_tokens"] is not None
                )
                else None
            )
            thinking_diff = (b["mean_thinking_tokens"] or 0) - (
                i["mean_thinking_tokens"] or 0
            )
            turns_diff = b["mean_num_turns"] - i["mean_num_turns"]
            duration_diff = b["mean_duration_seconds"] - i["mean_duration_seconds"]

            base_tokens = b["mean_total_tokens"] or 0
            icm_tokens = i["mean_total_tokens"] or 0
            cost_per_mtok_base = (
                (b["mean_cost_usd"] / base_tokens * 1_000_000)
                if base_tokens > 0
                else None
            )
            cost_per_mtok_icm = (
                (i["mean_cost_usd"] / icm_tokens * 1_000_000)
                if icm_tokens > 0
                else None
            )
            savings_per_mtok = (
                (cost_per_mtok_base - cost_per_mtok_icm)
                if (cost_per_mtok_base is not None and cost_per_mtok_icm is not None)
                else None
            )

            summary["governed_arm"] = gov_arm
            summary["savings"] = {
                "mean_savings_usd": cost_diff,
                "mean_savings_percent": cost_pct,
                "mean_total_tokens_saved": tokens_diff,
                "mean_thinking_tokens_saved": thinking_diff,
                "mean_turns_saved": turns_diff,
                "mean_duration_seconds_saved": duration_diff,
                "cache_hit_ratio_baseline": b["cache_hit_ratio"],
                "cache_hit_ratio_icm": i["cache_hit_ratio"],
                "cost_per_mtok_baseline": cost_per_mtok_base,
                "cost_per_mtok_icm": cost_per_mtok_icm,
                "savings_usd_per_mtok": savings_per_mtok,
                "projected_savings_10m": (savings_per_mtok * 10)
                if savings_per_mtok is not None
                else None,
                "projected_savings_100m": (savings_per_mtok * 100)
                if savings_per_mtok is not None
                else None,
            }

    return summary, rows


def task_summary(
    task_id: str,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    model_override: Optional[str] = None,
    include_all: bool = False,
    capture_policy: str = "approved",
    model_filter: Optional[str] = None,
    snapshot: Optional["LedgerSnapshot"] = None,
) -> Dict[str, Any]:
    """Calculate per-arm means, error bands, and savings metrics for a task."""
    should_close = False
    if snapshot is None and conn is None:
        conn = get_connection(db_path)
        should_close = True

    try:
        summary, _ = _compute_task_summary_with_rows(
            task_id=task_id,
            conn=conn,
            model_override=model_override,
            include_all=include_all,
            capture_policy=capture_policy,
            model_filter=model_filter,
            snapshot=snapshot,
        )
        return summary
    finally:
        if should_close and conn is not None:
            conn.close()


def cumulative_savings(
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    model_override: Optional[str] = None,
    include_mock: bool = False,
    capture_policy: str = "approved",
    preloaded_runs: Optional[List[Dict[str, Any]]] = None,
    pricing_cache: Optional[Dict[str, Dict[str, Any]]] = None,
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
    snapshot: Optional["LedgerSnapshot"] = None,
    include_task_details: bool = True,
) -> Dict[str, Any]:
    """Compute total measured savings across all tasks using shared eligibility."""
    should_close = False
    if snapshot is None and preloaded_runs is not None:
        snapshot = LedgerSnapshot(
            runs=preloaded_runs,
            pricing_rows=list(pricing_cache.values())
            if pricing_cache is not None
            else [dict(row) for row in conn.execute("SELECT * FROM pricing")]
            if conn is not None
            else [],
            capture_policy=capture_policy,
            evidence_cache=evidence_cache,
        )
    if snapshot is None:
        if conn is None:
            conn = get_connection(db_path)
            should_close = True
        try:
            snapshot = LedgerSnapshot.from_connection(
                conn,
                capture_policy=capture_policy,
                extra_models=(model_override,) if model_override else (),
            )
        finally:
            if should_close and conn is not None:
                conn.close()
                should_close = False

    all_task_models = snapshot.task_model_keys

    is_sim = model_override is not None

    total_baseline_cost = 0.0
    total_icm_cost = 0.0
    total_baseline_tokens = 0
    total_icm_tokens = 0
    total_baseline_cache_read = 0
    total_baseline_input = 0
    total_icm_cache_read = 0
    total_icm_input = 0
    total_measured_runs = 0
    task_summaries = []
    all_enriched_rows: List[Dict[str, Any]] = []

    total_fixture_count = 0
    total_historical_count = 0
    total_imported_count = 0
    total_simulated_count = 0
    total_passed_count = 0
    total_failed_count = 0
    total_cost_incomplete_count = 0
    total_comparison_eligible_count = 0

    has_measured_pairs = False

    for tid, model_name in all_task_models:
        s, enriched_rows = _compute_task_summary_with_rows(
            tid,
            model_override=model_override,
            capture_policy=capture_policy,
            model_filter=model_name,
            snapshot=snapshot,
            include_task_details=include_task_details,
        )
        if include_task_details:
            task_summaries.append(s)
            all_enriched_rows.extend(enriched_rows)

            total_fixture_count += s.get("fixture_runs_count", 0)
            total_historical_count += s.get("historical_runs_count", 0)
            total_imported_count += s.get("imported_runs_count", 0)
            total_simulated_count += s.get("simulated_runs_count", 0)
            total_passed_count += s.get("passed_runs_count", 0)
            total_failed_count += s.get("failed_runs_count", 0)
            total_cost_incomplete_count += s.get("cost_incomplete_runs_count", 0)
            total_comparison_eligible_count += s.get(
                "comparison_eligible_runs_count", 0
            )

        gov_arm = s.get("governed_arm")
        if (
            s.get("has_measured_data")
            and "baseline" in s.get("arms", {})
            and gov_arm
            and gov_arm in s.get("arms", {})
        ):
            b_n = s["arms"]["baseline"]["n"]
            g_n = s["arms"][gov_arm]["n"]
            total_measured_runs += b_n + g_n

            b_runs = {r["run_index"]: r for r in s["arms"]["baseline"]["runs"]}
            g_runs = {r["run_index"]: r for r in s["arms"][gov_arm]["runs"]}
            common_indexes = sorted(set(b_runs.keys()) & set(g_runs.keys()))
            for ridx in common_indexes:
                b_r = b_runs[ridx]
                g_r = g_runs[ridx]
                if b_r.get("cost_usd") is not None and g_r.get("cost_usd") is not None:
                    total_baseline_cost += b_r["cost_usd"]
                    total_icm_cost += g_r["cost_usd"]
                    total_baseline_tokens += b_r.get("total_tokens") or 0
                    total_icm_tokens += g_r.get("total_tokens") or 0
                    total_baseline_cache_read += b_r.get("cache_read_tokens") or 0
                    total_baseline_input += b_r.get("input_tokens") or 0
                    total_icm_cache_read += g_r.get("cache_read_tokens") or 0
                    total_icm_input += g_r.get("input_tokens") or 0
                    has_measured_pairs = True

    if has_measured_pairs:
        measured_savings_usd = total_baseline_cost - total_icm_cost
        savings_pct = (
            (measured_savings_usd / total_baseline_cost * 100.0)
            if total_baseline_cost > 0
            else None
        )
        cost_per_mtok_base = (
            (total_baseline_cost / total_baseline_tokens * 1_000_000)
            if total_baseline_tokens > 0
            else None
        )
        cost_per_mtok_icm = (
            (total_icm_cost / total_icm_tokens * 1_000_000)
            if total_icm_tokens > 0
            else None
        )
        savings_usd_per_mtok = (
            (cost_per_mtok_base - cost_per_mtok_icm)
            if (cost_per_mtok_base is not None and cost_per_mtok_icm is not None)
            else None
        )
        total_icm_all_in = total_icm_input + total_icm_cache_read
        total_base_all_in = total_baseline_input + total_baseline_cache_read
        icm_cache_hit_pct = (
            round(total_icm_cache_read / total_icm_all_in * 100.0, 1)
            if total_icm_all_in > 0
            else None
        )
        baseline_cache_hit_pct = (
            round(total_baseline_cache_read / total_base_all_in * 100.0, 1)
            if total_base_all_in > 0
            else None
        )
    else:
        measured_savings_usd = None
        savings_pct = None
        cost_per_mtok_base = None
        cost_per_mtok_icm = None
        savings_usd_per_mtok = None
        icm_cache_hit_pct = None
        baseline_cache_hit_pct = None

    if not include_task_details:
        if should_close and conn is not None:
            conn.close()
        return {
            "has_measured_data": has_measured_pairs,
            "is_simulation": is_sim,
            "counter_semantics_qualification": (
                "Token counts represent source model tokenizer outputs; cross-model repricing is an indicative rate-card simulation that does not adjust for target model tokenization ratios, cache threshold semantics, or thinking token billing differences."
                if is_sim
                else None
            ),
            "total_runs": total_measured_runs,
            "total_baseline_cost_usd": total_baseline_cost
            if has_measured_pairs
            else None,
            "total_icm_cost_usd": total_icm_cost if has_measured_pairs else None,
            "total_baseline_tokens": total_baseline_tokens
            if has_measured_pairs
            else None,
            "total_icm_tokens": total_icm_tokens if has_measured_pairs else None,
            "cumulative_savings_usd": measured_savings_usd,
            "cumulative_savings_percent": savings_pct,
            "pct_saved_usd": savings_pct,
            "baseline_cache_hit_pct": baseline_cache_hit_pct,
            "icm_cache_hit_pct": icm_cache_hit_pct,
            "cost_per_mtok_baseline": cost_per_mtok_base,
            "cost_per_mtok_icm": cost_per_mtok_icm,
            "savings_usd_per_mtok": savings_usd_per_mtok,
            "projected_savings_10m": (savings_usd_per_mtok * 10)
            if savings_usd_per_mtok is not None
            else None,
            "projected_savings_100m": (savings_usd_per_mtok * 100)
            if savings_usd_per_mtok is not None
            else None,
        }

    # Compute per-arm counts across all task summaries
    per_arm_counts: Dict[str, Dict[str, Any]] = {}
    for s in task_summaries:
        for arm_name, arm_stat in s.get("arms", {}).items():
            if arm_name not in per_arm_counts:
                per_arm_counts[arm_name] = {
                    "scheduled": 0,
                    "completed": 0,
                    "verified": 0,
                    "failed": 0,
                    "excluded": 0,
                    "cost_eligible": 0,
                    "exclusion_reasons": set(),
                }
            per_arm_counts[arm_name]["scheduled"] += arm_stat.get("scheduled_count", 0)
            per_arm_counts[arm_name]["completed"] += arm_stat.get("completed_count", 0)
            per_arm_counts[arm_name]["verified"] += arm_stat.get("verified_count", 0)
            per_arm_counts[arm_name]["failed"] += arm_stat.get("failed_count", 0)
            per_arm_counts[arm_name]["excluded"] += arm_stat.get("excluded_count", 0)
            per_arm_counts[arm_name]["cost_eligible"] += arm_stat.get(
                "cost_eligible_count", 0
            )
            for re_item in arm_stat.get("exclusion_reasons", []):
                per_arm_counts[arm_name]["exclusion_reasons"].add(re_item)

    cumulative_arms: Dict[str, Dict[str, Any]] = {}
    for arm_name in per_arm_counts:
        per_arm_counts[arm_name]["exclusion_reasons"] = sorted(
            list(per_arm_counts[arm_name]["exclusion_reasons"])
        )
        arm_rows = [r for r in all_enriched_rows if r["arm"].lower() == arm_name]
        active_arm_rows = [
            r for r in arm_rows if r.get("source_kind") != "imported"
        ] or arm_rows
        eff = _compute_arm_efficiency_metrics(active_arm_rows)
        per_arm_counts[arm_name].update(eff)
        cumulative_arms[arm_name] = dict(eff)

    for required_arm in ("baseline", "icm"):
        if required_arm not in cumulative_arms:
            cumulative_arms[required_arm] = _compute_arm_efficiency_metrics([])

    failed_rows = [
        r
        for r in all_enriched_rows
        if r.get("verification_status") in ("failed", "evaluator_error")
        or r.get("execution_status") == "failed"
    ]
    failed_inputs = [
        r["input_tokens"] for r in failed_rows if r.get("input_tokens") is not None
    ]
    failed_outputs = [
        r["output_tokens"] for r in failed_rows if r.get("output_tokens") is not None
    ]
    failed_costs = [r["cost_usd"] for r in failed_rows if r.get("cost_usd") is not None]

    failed_avg_input_tokens = (
        (sum(failed_inputs) / len(failed_inputs)) if failed_inputs else None
    )
    failed_avg_output_tokens = (
        (sum(failed_outputs) / len(failed_outputs)) if failed_outputs else None
    )
    failed_avg_cost_usd = (
        (sum(failed_costs) / len(failed_costs)) if failed_costs else None
    )

    total_scheduled = sum(a["scheduled"] for a in per_arm_counts.values())
    total_completed = sum(a["completed"] for a in per_arm_counts.values())
    total_verified = sum(a["verified"] for a in per_arm_counts.values())
    total_failed = sum(a["failed"] for a in per_arm_counts.values())
    total_excluded = sum(a["excluded"] for a in per_arm_counts.values())

    is_demo = bool(
        not has_measured_pairs
        and (
            total_fixture_count > 0
            or total_historical_count > 0
            or total_imported_count > 0
            or total_simulated_count > 0
            or total_scheduled > 0
        )
    )

    source_kind_counts = dict(snapshot.source_kind_counts)
    evidence_status_counts = dict(snapshot.evidence_status_counts)

    result = {
        "has_measured_data": has_measured_pairs,
        "is_simulation": is_sim,
        "counter_semantics_qualification": (
            "Token counts represent source model tokenizer outputs; cross-model repricing is an indicative rate-card simulation that does not adjust for target model tokenization ratios, cache threshold semantics, or thinking token billing differences."
            if is_sim
            else None
        ),
        "is_demo_report": is_demo,
        "tasks_evaluated": len(
            [t for t in task_summaries if t.get("has_measured_data")]
        ),
        "total_tasks": len(task_summaries),
        "total_runs": total_measured_runs,
        "scheduled_count": total_scheduled,
        "completed_count": total_completed,
        "verified_count": total_verified,
        "failed_count": total_failed,
        "excluded_count": total_excluded,
        "per_arm_counts": per_arm_counts,
        "arms": cumulative_arms,
        "failed_avg_input_tokens": failed_avg_input_tokens,
        "failed_avg_output_tokens": failed_avg_output_tokens,
        "failed_avg_cost_usd": failed_avg_cost_usd,
        "source_kind_counts": source_kind_counts,
        "evidence_status_counts": evidence_status_counts,
        "fixture_runs_count": total_fixture_count,
        "historical_runs_count": total_historical_count,
        "imported_runs_count": total_imported_count,
        "simulated_runs_count": total_simulated_count,
        "passed_runs_count": total_passed_count,
        "failed_runs_count": total_failed_count,
        "cost_incomplete_runs_count": total_cost_incomplete_count,
        "comparison_eligible_runs_count": total_comparison_eligible_count,
        "total_baseline_cost_usd": total_baseline_cost if has_measured_pairs else None,
        "total_icm_cost_usd": total_icm_cost if has_measured_pairs else None,
        "total_baseline_tokens": total_baseline_tokens if has_measured_pairs else None,
        "total_icm_tokens": total_icm_tokens if has_measured_pairs else None,
        "cumulative_savings_usd": measured_savings_usd,
        "cumulative_savings_percent": savings_pct,
        "pct_saved_usd": savings_pct,
        "baseline_cache_hit_pct": baseline_cache_hit_pct,
        "icm_cache_hit_pct": icm_cache_hit_pct,
        "cost_per_mtok_baseline": cost_per_mtok_base,
        "cost_per_mtok_icm": cost_per_mtok_icm,
        "savings_usd_per_mtok": savings_usd_per_mtok,
        "projected_savings_10m": (savings_usd_per_mtok * 10)
        if savings_usd_per_mtok is not None
        else None,
        "projected_savings_100m": (savings_usd_per_mtok * 100)
        if savings_usd_per_mtok is not None
        else None,
        "tasks": task_summaries,
    }

    if should_close and conn is not None:
        conn.close()

    return result


_GOVERNED_ARM_PRIORITY: Tuple[str, ...] = (
    "icm-subagents",
    "icm",
    "delegation",
    "icm_v3",
    "icm_staged",
    "icm_v2",
    "icm_lite",
)

_SIMULATION_COUNTER_SEMANTICS_QUALIFICATION = (
    "Token counts represent source model tokenizer outputs; cross-model repricing is an "
    "indicative rate-card simulation that does not adjust for target model tokenization "
    "ratios, cache threshold semantics, or thinking token billing differences."
)


@dataclass(frozen=True, slots=True)
class _ArmTokenProfile:
    """Pre-aggregated paired token totals for one arm (baseline or governed)."""

    input_tokens: int = 0
    subset_uncached_input_tokens: int = 0
    cache_read_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    total_tokens: int = 0


@dataclass(frozen=True, slots=True)
class _CascadeTokenProfile:
    """Model-invariant paired token profile computed in one pass over a LedgerSnapshot."""

    baseline: _ArmTokenProfile
    governed: _ArmTokenProfile
    total_runs: int
    pair_count: int
    has_measured_pairs: bool
    has_thinking_tokens: bool
    baseline_cache_hit_pct: Optional[float]
    icm_cache_hit_pct: Optional[float]


def _select_governed_arm(arms_data: Mapping[str, Sequence[Any]]) -> Optional[str]:
    """Select the canonical governed arm using the shared priority order."""
    for candidate in _GOVERNED_ARM_PRIORITY:
        if candidate in arms_data and len(arms_data[candidate]) > 0:
            return candidate
    for arm_name in sorted(arms_data):
        if arm_name != "baseline" and len(arms_data[arm_name]) > 0:
            return arm_name
    return None


def _aggregate_cascade_token_profile(
    snapshot: "LedgerSnapshot",
    capture_policy: str = "approved",
) -> _CascadeTokenProfile:
    """
    Compute model-invariant simulation eligibility, governed arm selection, and
    paired `(baseline, governed)` token totals in a single pass over `snapshot`.

    Reuses `evaluate_run_eligibility` once per run without mutating `snapshot`
    or its underlying run mappings.
    """
    policy_norm = (capture_policy or "approved").lower()
    use_snapshot_prov = snapshot.capture_policy == policy_norm
    fallback_evidence_cache: Optional[
        Dict[Tuple[str, Optional[str]], Dict[str, Any]]
    ] = None if use_snapshot_prov else {}

    b_input = 0
    b_subset_uncached = 0
    b_cache_read = 0
    b_output = 0
    b_thinking = 0
    b_total = 0

    g_input = 0
    g_subset_uncached = 0
    g_cache_read = 0
    g_output = 0
    g_thinking = 0
    g_total = 0

    total_runs = 0
    pair_count = 0
    has_thinking_tokens = False

    for tid, model_name in snapshot.task_model_keys:
        raw_proxies = snapshot.get_runs_for_task(tid, model_filter=model_name)
        if not raw_proxies:
            continue

        arms_data: Dict[str, List[Mapping[str, Any]]] = {}
        for raw_proxy in raw_proxies:
            has_tokens = (
                raw_proxy.get("input_tokens") is not None
                and raw_proxy.get("output_tokens") is not None
            )
            sim_run = dict(raw_proxy)
            sim_run["cost_status"] = "simulation" if has_tokens else "unavailable"
            prov = snapshot.get_provenance(raw_proxy) if use_snapshot_prov else None
            elig = evaluate_run_eligibility(
                sim_run,
                capture_policy=capture_policy,
                provenance=prov,
                evidence_cache=fallback_evidence_cache,
            )
            if not (
                has_tokens
                and elig["category"] == "measured"
                and elig["is_comparison_eligible"]
            ):
                continue

            if (raw_proxy.get("thinking_tokens") or 0) > 0:
                has_thinking_tokens = True

            arm = str(raw_proxy["arm"]).lower()
            arms_data.setdefault(arm, []).append(raw_proxy)

        if "baseline" not in arms_data:
            continue

        gov_arm = _select_governed_arm(arms_data)
        if gov_arm is None or gov_arm not in arms_data:
            continue

        b_arm_runs = arms_data["baseline"]
        g_arm_runs = arms_data[gov_arm]
        total_runs += len(b_arm_runs) + len(g_arm_runs)

        b_runs = {r["run_index"]: r for r in b_arm_runs}
        g_runs = {r["run_index"]: r for r in g_arm_runs}
        common_indexes = sorted(set(b_runs.keys()) & set(g_runs.keys()))
        for ridx in common_indexes:
            b_r = b_runs[ridx]
            g_r = g_runs[ridx]

            bi = b_r.get("input_tokens") or 0
            bc = b_r.get("cache_read_tokens") or 0
            b_input += bi
            b_subset_uncached += max(0, bi - bc)
            b_cache_read += bc
            b_output += b_r.get("output_tokens") or 0
            b_thinking += b_r.get("thinking_tokens") or 0
            b_total += b_r.get("total_tokens") or 0

            gi = g_r.get("input_tokens") or 0
            gc = g_r.get("cache_read_tokens") or 0
            g_input += gi
            g_subset_uncached += max(0, gi - gc)
            g_cache_read += gc
            g_output += g_r.get("output_tokens") or 0
            g_thinking += g_r.get("thinking_tokens") or 0
            g_total += g_r.get("total_tokens") or 0

            pair_count += 1

    has_measured_pairs = pair_count > 0
    if has_measured_pairs:
        total_base_all_in = b_input + b_cache_read
        total_icm_all_in = g_input + g_cache_read
        baseline_cache_hit_pct = (
            round(b_cache_read / total_base_all_in * 100.0, 1)
            if total_base_all_in > 0
            else None
        )
        icm_cache_hit_pct = (
            round(g_cache_read / total_icm_all_in * 100.0, 1)
            if total_icm_all_in > 0
            else None
        )
    else:
        baseline_cache_hit_pct = None
        icm_cache_hit_pct = None

    return _CascadeTokenProfile(
        baseline=_ArmTokenProfile(
            input_tokens=b_input,
            subset_uncached_input_tokens=b_subset_uncached,
            cache_read_tokens=b_cache_read,
            output_tokens=b_output,
            thinking_tokens=b_thinking,
            total_tokens=b_total,
        ),
        governed=_ArmTokenProfile(
            input_tokens=g_input,
            subset_uncached_input_tokens=g_subset_uncached,
            cache_read_tokens=g_cache_read,
            output_tokens=g_output,
            thinking_tokens=g_thinking,
            total_tokens=g_total,
        ),
        total_runs=total_runs,
        pair_count=pair_count,
        has_measured_pairs=has_measured_pairs,
        has_thinking_tokens=has_thinking_tokens,
        baseline_cache_hit_pct=baseline_cache_hit_pct,
        icm_cache_hit_pct=icm_cache_hit_pct,
    )


def _price_cascade_profile(
    profile: _CascadeTokenProfile,
    rates: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    """
    Price a pre-aggregated `_CascadeTokenProfile` under one model rate card in O(1) time.

    Returns `None` when the rate card has an unknown `cache_accounting` mode or
    unspecified thinking pricing while thinking runs exist, signaling the caller
    to fall back to exact per-run `cumulative_savings`.

    Rounding note: aggregating tokens before 6-decimal rounding avoids per-run
    iteration per model. Across `P` pairs, each arm's total cost can differ from
    summing individually 6-decimal-rounded runs by at most `0.5e-6 * P` USD.
    """
    cache_mode = rates.get("cache_accounting", "separate")
    if cache_mode not in ("separate", "subset"):
        return None

    thinking_billed_as = rates.get("thinking_billed_as")
    thinking_rate_raw = rates.get("thinking_usd_per_mtok")
    if thinking_billed_as == "included_in_output":
        thinking_rate = 0.0
    elif thinking_billed_as == "output":
        thinking_rate = float(rates["output_usd_per_mtok"])
    elif thinking_rate_raw is not None:
        thinking_rate = float(thinking_rate_raw)
    elif not profile.has_thinking_tokens:
        thinking_rate = 0.0
    else:
        return None

    has_measured_pairs = profile.has_measured_pairs
    if has_measured_pairs:
        input_rate = float(rates["input_usd_per_mtok"])
        cache_rate = float(rates["cache_read_usd_per_mtok"])
        output_rate = float(rates["output_usd_per_mtok"])

        b = profile.baseline
        g = profile.governed
        b_inp = (
            b.subset_uncached_input_tokens if cache_mode == "subset" else b.input_tokens
        )
        g_inp = (
            g.subset_uncached_input_tokens if cache_mode == "subset" else g.input_tokens
        )

        b_micro_usd = (
            b_inp * input_rate
            + b.cache_read_tokens * cache_rate
            + b.output_tokens * output_rate
            + b.thinking_tokens * thinking_rate
        )
        g_micro_usd = (
            g_inp * input_rate
            + g.cache_read_tokens * cache_rate
            + g.output_tokens * output_rate
            + g.thinking_tokens * thinking_rate
        )

        total_baseline_cost: Optional[float] = round(b_micro_usd / 1_000_000.0, 6)
        total_icm_cost: Optional[float] = round(g_micro_usd / 1_000_000.0, 6)
        measured_savings_usd: Optional[float] = total_baseline_cost - total_icm_cost
        savings_pct: Optional[float] = (
            (measured_savings_usd / total_baseline_cost * 100.0)
            if total_baseline_cost > 0
            else None
        )
        cost_per_mtok_base: Optional[float] = (
            (total_baseline_cost / b.total_tokens * 1_000_000)
            if b.total_tokens > 0
            else None
        )
        cost_per_mtok_icm: Optional[float] = (
            (total_icm_cost / g.total_tokens * 1_000_000)
            if g.total_tokens > 0
            else None
        )
        savings_usd_per_mtok: Optional[float] = (
            (cost_per_mtok_base - cost_per_mtok_icm)
            if (cost_per_mtok_base is not None and cost_per_mtok_icm is not None)
            else None
        )
        total_baseline_tokens: Optional[int] = b.total_tokens
        total_icm_tokens: Optional[int] = g.total_tokens
    else:
        total_baseline_cost = None
        total_icm_cost = None
        total_baseline_tokens = None
        total_icm_tokens = None
        measured_savings_usd = None
        savings_pct = None
        cost_per_mtok_base = None
        cost_per_mtok_icm = None
        savings_usd_per_mtok = None

    return {
        "has_measured_data": has_measured_pairs,
        "is_simulation": True,
        "counter_semantics_qualification": _SIMULATION_COUNTER_SEMANTICS_QUALIFICATION,
        "total_runs": profile.total_runs,
        "total_baseline_cost_usd": total_baseline_cost,
        "total_icm_cost_usd": total_icm_cost,
        "total_baseline_tokens": total_baseline_tokens,
        "total_icm_tokens": total_icm_tokens,
        "cumulative_savings_usd": measured_savings_usd,
        "cumulative_savings_percent": savings_pct,
        "pct_saved_usd": savings_pct,
        "baseline_cache_hit_pct": profile.baseline_cache_hit_pct,
        "icm_cache_hit_pct": profile.icm_cache_hit_pct,
        "cost_per_mtok_baseline": cost_per_mtok_base,
        "cost_per_mtok_icm": cost_per_mtok_icm,
        "savings_usd_per_mtok": savings_usd_per_mtok,
        "projected_savings_10m": (savings_usd_per_mtok * 10)
        if savings_usd_per_mtok is not None
        else None,
        "projected_savings_100m": (savings_usd_per_mtok * 100)
        if savings_usd_per_mtok is not None
        else None,
    }


def batch_cascade_savings(
    snapshot: "LedgerSnapshot",
    model_ids: Sequence[str],
    capture_policy: str = "approved",
) -> Dict[str, Dict[str, Any]]:
    """
    Compute simulated spend cascade savings across an ordered sequence of models
    in one aggregation pass over `snapshot` plus O(1) pricing per model.

    Models with missing pricing (`model_rate_absent`), unknown `cache_accounting`,
    or unspecified thinking pricing when thinking runs exist fall back to exact
    per-run `cumulative_savings` semantics.

    Note on rounding: for fast-path models, tokens are summed across `P` paired
    runs before 6-decimal rounding, so total arm cost can differ from summing
    individually rounded per-run costs by at most `0.5e-6 * P` USD.
    """
    if not model_ids:
        return {}

    profile = _aggregate_cascade_token_profile(snapshot, capture_policy=capture_policy)
    results: Dict[str, Dict[str, Any]] = {}

    for model_id in model_ids:
        if model_id in results:
            continue
        try:
            rates = snapshot.get_pricing(model_id)
        except ValueError:
            rates = None

        priced = _price_cascade_profile(profile, rates) if rates is not None else None
        if priced is None:
            priced = cumulative_savings(
                snapshot=snapshot,
                model_override=model_id,
                capture_policy=capture_policy,
                include_task_details=False,
            )
        results[model_id] = priced

    return results


def print_cascade(
    conn: Optional[sqlite3.Connection] = None, db_path: Optional[Path] = None
) -> None:
    """Print multi-model spend cascade demonstrating how savings scale across model price tiers."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    try:
        snapshot = LedgerSnapshot.from_connection(conn)
        pricing_rows = sorted(
            (dict(r) for r in snapshot.pricing_rows),
            key=lambda r: r.get("input_usd_per_mtok", 0.0),
        )

        if not pricing_rows:
            print("No pricing models found in ledger.")
            return

        cascade_by_model = batch_cascade_savings(
            snapshot=snapshot,
            model_ids=[p["model"] for p in pricing_rows],
        )

        print("=" * 86)
        print("  SPEND CASCADE ACROSS FOUNDATION MODELS (Measured Token Profile)")
        print("=" * 86)
        header = f"{'Model':<20} | {'In/M':<7} | {'Out/M':<7} | {'Cache/M':<7} | {'Baseline':<9} | {'ICM':<9} | {'Saved ($)':<9} | {'Save %':<6} | {'100M Scale'}"
        print(header)
        print("-" * 86)

        for p in pricing_rows:
            m = p["model"]
            cum = cascade_by_model[m]
            b_cost = cum["total_baseline_cost_usd"]
            i_cost = cum["total_icm_cost_usd"]
            saved = cum["cumulative_savings_usd"]
            pct = cum["cumulative_savings_percent"]
            proj_100m = cum["projected_savings_100m"]

            b_str = f"${b_cost:<8.4f}" if b_cost is not None else "N/A     "
            i_str = f"${i_cost:<8.4f}" if i_cost is not None else "N/A     "
            s_str = f"${saved:<8.4f}" if saved is not None else "N/A     "
            p_str = f"{pct:>5.1f}%" if pct is not None else " N/A "
            pr_str = f"+${proj_100m:,.2f}" if proj_100m is not None else "N/A"

            row = (
                f"{m:<20} | "
                f"${p['input_usd_per_mtok']:<6.3f} | "
                f"${p['output_usd_per_mtok']:<6.2f} | "
                f"${p['cache_read_usd_per_mtok']:<6.4f} | "
                f"{b_str} | "
                f"{i_str} | "
                f"{s_str} | "
                f"{p_str} | "
                f"{pr_str}"
            )
            print(row)

        print("=" * 86)
        print("[ENTERPRISE PROJECTIONS @ 1 BILLION TOKENS]")
        for p in pricing_rows:
            m = p["model"]
            cum = cascade_by_model[m]
            saved_1b = (
                (cum["savings_usd_per_mtok"] * 1000.0)
                if cum["savings_usd_per_mtok"] is not None
                else None
            )
            base_1b = (
                (cum["cost_per_mtok_baseline"] * 1000.0)
                if cum["cost_per_mtok_baseline"] is not None
                else None
            )
            icm_1b = (
                (cum["cost_per_mtok_icm"] * 1000.0)
                if cum["cost_per_mtok_icm"] is not None
                else None
            )
            if saved_1b is not None and base_1b is not None and icm_1b is not None:
                print(
                    f"  • {m:<20}: Base ${base_1b:>10,.2f}  ->  ICM ${icm_1b:>10,.2f}  |  Net Savings: +${saved_1b:>10,.2f}"
                )
            else:
                print(
                    f"  • {m:<20}: Pricing simulation unavailable (no qualifying tokens)"
                )
        print("=" * 86)
    finally:
        if should_close:
            conn.close()


def print_summary(
    task_id: Optional[str] = None,
    model_override: Optional[str] = None,
    db_path: Optional[Path] = None,
) -> None:
    """Pretty-print summary to terminal."""
    conn = get_connection(db_path)
    try:
        if model_override:
            try:
                rates = get_pricing(model_override, conn=conn)
                print("~" * 72)
                print(f"  [SIMULATED MODEL PRICING: {model_override.upper()}]")
                print(
                    f"  Rates: Input ${rates['input_usd_per_mtok']:.3f}/M, Cache ${rates['cache_read_usd_per_mtok']:.4f}/M, Output ${rates['output_usd_per_mtok']:.2f}/M"
                )
                print("~" * 72)
            except Exception as e:
                print(
                    f"~ Warning: could not load simulated rates for {model_override}: {e} ~"
                )

        if task_id:
            s = task_summary(task_id, conn=conn, model_override=model_override)
            if s.get("total_runs", 0) == 0:
                print(f"No runs found for task: {task_id}")
                return

            print("=" * 72)
            print(f"  USAGE LEDGER SUMMARY: Task {task_id}")
            print(
                f"  Total Runs: {s['total_runs']} (Measured: {s['measured_runs_count']}, Fixtures: {s['fixture_runs_count']}, Historical: {s['historical_runs_count']}, Imported: {s['imported_runs_count']})"
            )
            if not s["has_measured_data"] and not s["is_simulation"]:
                print(
                    "  [STATUS: NO ELIGIBLE MEASURED DATA — Excluded from empirical totals]"
                )
            print("=" * 72)
            arm_names = sorted(
                s.get("arms", {}).keys(), key=lambda x: (0 if x == "baseline" else 1, x)
            )
            for arm_name in arm_names:
                a = s["arms"][arm_name]
                print(f"\n[{arm_name.upper()} ARM] (n={a['n']}, Model: {a['model']})")
                cost_str = (
                    f"${a['mean_cost_usd']:.5f}"
                    if a["mean_cost_usd"] is not None
                    else "unavailable"
                )
                print(f"  Mean Cost:           {cost_str}")
                in_str = (
                    f"{a['mean_input_tokens']:,.0f}"
                    if a["mean_input_tokens"] is not None
                    else "unknown"
                )
                cache_str = (
                    f"{a['mean_cache_read_tokens']:,.0f}"
                    if a["mean_cache_read_tokens"] is not None
                    else "unknown"
                )
                out_str = (
                    f"{a['mean_output_tokens']:,.0f}"
                    if a["mean_output_tokens"] is not None
                    else "unknown"
                )
                tot_str = (
                    f"{a['mean_total_tokens']:,.0f}"
                    if a["mean_total_tokens"] is not None
                    else "unknown"
                )
                print(f"  Mean Input Tokens:   {in_str}")
                print(f"  Mean Cache Read:     {cache_str}")
                print(f"  Mean Output Tokens:  {out_str}")
                print(f"  Mean Total Tokens:   {tot_str}")
                print(f"  Cache Hit Ratio:     {a['cache_hit_ratio'] * 100:.2f}%")
                print(f"  Mean Turns:          {a['mean_num_turns']:.1f}")
                print(f"  Mean Duration:       {a['mean_duration_seconds']:.2f}s")

            if s.get("savings"):
                sv = s["savings"]
                gov_label = s.get("governed_arm", "ICM").upper()
                print("-" * 72)
                print(f"[MEASURED SAVINGS: BASELINE vs. {gov_label}]")
                print(
                    f"  Cost Reduction:      ${sv['mean_savings_usd']:.5f} ({sv['mean_savings_percent']:.2f}%)"
                )
                if sv["mean_total_tokens_saved"] is not None:
                    print(
                        f"  Total Tokens Saved:  {sv['mean_total_tokens_saved']:,.0f}"
                    )
                print(f"  Turns Saved:         {sv['mean_turns_saved']:.1f}")
                print(
                    f"  Duration Saved:      {sv['mean_duration_seconds_saved']:.2f}s"
                )
                print(
                    f"  Cache Hit Ratio:     Baseline {sv['cache_hit_ratio_baseline'] * 100:.1f}% -> {gov_label} {sv['cache_hit_ratio_icm'] * 100:.1f}%"
                )
            print("=" * 72)

        else:
            cum = cumulative_savings(conn=conn, model_override=model_override)
            print("=" * 72)
            print("  USAGE LEDGER CUMULATIVE SUMMARY (ALL TASKS)")
            print("=" * 72)
            print(
                f"Tasks Evaluated (Measured): {cum['tasks_evaluated']} of {cum['total_tasks']}"
            )
            print(f"Measured Runs Recorded:     {cum['total_runs']}")
            print(
                f"Excluded / Historical Runs: Fixture: {cum['fixture_runs_count']} | Historical: {cum['historical_runs_count']} | Imported: {cum['imported_runs_count']}"
            )
            if cum["has_measured_data"]:
                print(
                    f"Total Baseline Cost:        ${cum['total_baseline_cost_usd']:.5f}"
                )
                print(f"Total ICM Cost:             ${cum['total_icm_cost_usd']:.5f}")
                print(
                    f"Cumulative Savings:         ${cum['cumulative_savings_usd']:.5f} ({cum['cumulative_savings_percent']:.2f}%)"
                )
            else:
                print("Status:                     No qualifying measured runs exist.")
            print("=" * 72)
    finally:
        conn.close()


def _parse_exclusion_reasons(raw_reasons: Any) -> List[str]:
    """Parse stored exclusion_reasons JSON string or list into a string list."""
    if not raw_reasons:
        return []
    if isinstance(raw_reasons, list):
        return [str(r) for r in raw_reasons]
    if isinstance(raw_reasons, str):
        try:
            parsed = json.loads(raw_reasons)
            if isinstance(parsed, list):
                return [str(r) for r in parsed]
        except Exception:
            return [raw_reasons]
    return [str(raw_reasons)]


def compute_cache_diagnostics_report(
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    task_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute per-arm LLM turn, cache-health, pass-rate, and cost-per-pass diagnostics."""
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    try:
        cursor = conn.cursor()
        if task_id:
            cursor.execute(
                "SELECT * FROM runs WHERE task_id = ? ORDER BY arm, run_index, id",
                (task_id,),
            )
        else:
            cursor.execute("SELECT * FROM runs ORDER BY task_id, arm, run_index, id")
        all_rows = [dict(r) for r in cursor.fetchall()]

        rows = [
            r
            for r in all_rows
            if r.get("source_kind") not in ("fixture", "imported")
            and not bool(r.get("is_simulation", 0))
        ]

        arms: Dict[str, Dict[str, Any]] = {}
        distinct_arms = sorted(
            {str(r["arm"]).lower() for r in rows},
            key=lambda x: (0 if x == "baseline" else 1, x),
        )
        for arm_name in distinct_arms:
            arm_rows = [r for r in rows if str(r["arm"]).lower() == arm_name]
            llm_vals = [
                float(r["llm_calls_count"])
                for r in arm_rows
                if r.get("llm_calls_count") is not None
            ]
            tpl_vals = [
                float(r["tools_per_llm_call"])
                for r in arm_rows
                if r.get("tools_per_llm_call") is not None
            ]
            bust_vals = [
                int(r["cache_bust_count"])
                for r in arm_rows
                if r.get("cache_bust_count") is not None
            ]
            fresh_vals = [
                float(r["avg_fresh_input_per_call"])
                for r in arm_rows
                if r.get("avg_fresh_input_per_call") is not None
            ]
            peak_vals = [
                int(r["peak_context_tokens"])
                for r in arm_rows
                if r.get("peak_context_tokens") is not None
            ]

            inputs = [
                float(r["input_tokens"])
                for r in arm_rows
                if r.get("input_tokens") is not None
            ]
            caches = [
                float(r["cache_read_tokens"])
                for r in arm_rows
                if r.get("cache_read_tokens") is not None
            ]
            mean_input = (sum(inputs) / len(inputs)) if inputs else None
            mean_cache = (sum(caches) / len(caches)) if caches else None
            total_prompt = (mean_input or 0.0) + (mean_cache or 0.0)
            cache_hit_ratio = (
                (mean_cache / total_prompt)
                if (total_prompt > 0 and mean_cache is not None)
                else None
            )

            eff = _compute_arm_efficiency_metrics(arm_rows)
            arms[arm_name] = {
                "n": len(arm_rows),
                "mean_llm_calls": (sum(llm_vals) / len(llm_vals)) if llm_vals else None,
                "mean_tools_per_llm_call": (sum(tpl_vals) / len(tpl_vals))
                if tpl_vals
                else None,
                "cache_hit_ratio": cache_hit_ratio,
                "total_cache_bust_count": sum(bust_vals) if bust_vals else None,
                "mean_avg_fresh_input_per_call": (
                    (sum(fresh_vals) / len(fresh_vals)) if fresh_vals else None
                ),
                "peak_context_tokens": max(peak_vals) if peak_vals else None,
                "passed_count": eff["passed_count"],
                "pass_rate": eff["pass_rate"],
                "cost_per_verified_pass_usd": eff["cost_per_passing_patch_usd"],
            }

        return {
            "task_id": task_id,
            "total_rows": len(rows),
            "arms": arms,
        }
    finally:
        if should_close:
            conn.close()


def print_diagnose(
    task_id: Optional[str] = None,
    db_path: Optional[Path] = None,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    """Pretty-print per-arm cache and turn diagnostics to terminal."""
    report = compute_cache_diagnostics_report(
        conn=conn, db_path=db_path, task_id=task_id
    )
    scope = f"Task {task_id}" if task_id else "ALL TASKS"
    if not report["arms"]:
        print(f"No qualifying runs found for diagnostics ({scope}).")
        return

    print("=" * 72)
    print(f"  CACHE & EFFICIENCY DIAGNOSTICS ({scope})")
    print("=" * 72)
    for arm_name, a in report["arms"].items():
        llm_str = (
            f"{a['mean_llm_calls']:.2f}" if a["mean_llm_calls"] is not None else "N/A"
        )
        tpl_str = (
            f"{a['mean_tools_per_llm_call']:.2f}"
            if a["mean_tools_per_llm_call"] is not None
            else "N/A"
        )
        hit_str = (
            f"{a['cache_hit_ratio'] * 100:.2f}%"
            if a["cache_hit_ratio"] is not None
            else "N/A"
        )
        bust_str = (
            str(a["total_cache_bust_count"])
            if a["total_cache_bust_count"] is not None
            else "N/A"
        )
        fresh_str = (
            f"{a['mean_avg_fresh_input_per_call']:,.0f}"
            if a["mean_avg_fresh_input_per_call"] is not None
            else "N/A"
        )
        peak_str = (
            f"{a['peak_context_tokens']:,}"
            if a["peak_context_tokens"] is not None
            else "N/A"
        )
        pass_str = (
            f"{a['pass_rate'] * 100:.1f}% ({a['passed_count']}/{a['n']})"
            if a["pass_rate"] is not None
            else "N/A"
        )
        cpp_str = (
            f"${a['cost_per_verified_pass_usd']:.5f}"
            if a["cost_per_verified_pass_usd"] is not None
            else "N/A"
        )

        print(f"\n[{arm_name.upper()} ARM] (n={a['n']})")
        print(f"  Mean LLM Calls:          {llm_str}")
        print(f"  Mean Tools / LLM Call:   {tpl_str}")
        print(f"  Cache Hit Ratio:         {hit_str}")
        print(f"  Total Cache Busts:       {bust_str}")
        print(f"  Mean Fresh Input / Call: {fresh_str}")
        print(f"  Peak Context Tokens:     {peak_str}")
        print(f"  Pass Rate:               {pass_str}")
        print(f"  Cost / Verified Pass:    {cpp_str}")
    print("=" * 72)


def reprice_runs(
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    apply: bool = False,
) -> Dict[str, Any]:
    """
    Backfill cost_usd and cost_status='usage_estimate' for complete live runs
    missing pricing whose model resolves via get_pricing() / base_model_id().
    Never mutates fixture, simulated, or incomplete rows.
    """
    should_close = False
    if conn is None:
        conn = get_connection(db_path)
        should_close = True

    try:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT * FROM runs
            WHERE source_kind = 'live'
              AND is_simulation = 0
              AND execution_status = 'completed'
              AND input_tokens IS NOT NULL
              AND output_tokens IS NOT NULL
              AND (cost_status IS NULL OR cost_status != 'incomplete')
              AND (cost_usd IS NULL OR cost_status IN ('unavailable', 'unknown'))
            ORDER BY id ASC
            """
        )
        candidates = [dict(r) for r in cursor.fetchall()]

        updates: List[Dict[str, Any]] = []
        skipped_unpriced = 0
        updated_count = 0

        for row in candidates:
            reasons = _parse_exclusion_reasons(row.get("exclusion_reasons"))
            if "partial_telemetry" in reasons:
                continue

            cost_info = calculate_cost_detailed(
                input_tokens=row["input_tokens"],
                cache_read_tokens=row.get("cache_read_tokens"),
                output_tokens=row["output_tokens"],
                model=row["model"],
                thinking_tokens=row.get("thinking_tokens"),
                conn=conn,
                is_simulation=False,
                is_partial=False,
            )
            if (
                cost_info["cost_status"] != "usage_estimate"
                or cost_info["cost_usd"] is None
            ):
                skipped_unpriced += 1
                continue

            cleaned_reasons = [r for r in reasons if r != "model_rate_absent"]
            reasons_json = json.dumps(cleaned_reasons) if cleaned_reasons else None

            updates.append(
                {
                    "id": row["id"],
                    "task_id": row["task_id"],
                    "arm": row["arm"],
                    "model": row["model"],
                    "old_cost_status": row.get("cost_status"),
                    "old_cost_usd": row.get("cost_usd"),
                    "new_cost_status": "usage_estimate",
                    "new_cost_usd": cost_info["cost_usd"],
                    "reasons_json": reasons_json,
                }
            )

        if apply and updates:
            with conn:
                for u in updates:
                    conn.execute(
                        """
                        UPDATE runs
                        SET cost_usd = ?,
                            cost_status = 'usage_estimate',
                            exclusion_reasons = ?
                        WHERE id = ?
                        """,
                        (u["new_cost_usd"], u["reasons_json"], u["id"]),
                    )
                    updated_count += 1

        return {
            "apply": apply,
            "candidates_count": len(updates),
            "updated_count": updated_count,
            "skipped_unpriced_count": skipped_unpriced,
            "updates": updates,
        }
    finally:
        if should_close:
            conn.close()


def print_reprice(
    db_path: Optional[Path] = None,
    apply: bool = False,
    conn: Optional[sqlite3.Connection] = None,
) -> None:
    """Execute reprice dry-run or apply and print summary to terminal."""
    res = reprice_runs(conn=conn, db_path=db_path, apply=apply)
    mode = "APPLY" if apply else "DRY-RUN"
    print(
        f"[{mode}] Eligible live complete runs to reprice: {res['candidates_count']} (unpriced skipped: {res['skipped_unpriced_count']})"
    )
    for u in res["updates"]:
        print(
            f"  run_id={u['id']} task={u['task_id']} arm={u['arm']} model={u['model']} "
            f"{u['old_cost_status']} ({u['old_cost_usd']}) -> {u['new_cost_status']} (${u['new_cost_usd']:.6f})"
        )
    if apply:
        print(f"✓ Updated {res['updated_count']} run(s).")
    else:
        print("Dry-run only; re-run with --apply to persist changes.")


def main():
    import argparse

    parser = argparse.ArgumentParser(description="A/B Usage Ledger SQLite Engine")
    subparsers = parser.add_subparsers(dest="command")

    # init
    init_p = subparsers.add_parser("init", help="Initialize the database schema")
    init_p.add_argument("--db", default=None, help="Custom path to SQLite database")

    # migrate
    mig_p = subparsers.add_parser(
        "migrate", help="Migrate database to Phase 1 provenance schema"
    )
    mig_p.add_argument("--db", default=None, help="Custom path to SQLite database")

    # seed-pricing
    seed_p = subparsers.add_parser(
        "seed-pricing", help="Seed pricing table from config/PRICING.json"
    )
    seed_p.add_argument("--config", help="Custom path to PRICING.json")
    seed_p.add_argument("--db", default=None, help="Custom path to SQLite database")
    seed_p.add_argument(
        "--prune",
        action="store_true",
        help="Remove stale pricing rows absent from config",
    )

    # summary
    sum_p = subparsers.add_parser("summary", help="Print summary of tasks and savings")
    sum_p.add_argument("task_id", nargs="?", default=None, help="Task ID to summarize")
    sum_p.add_argument(
        "--model",
        "-m",
        default=None,
        help="Simulate spend under a specific model pricing rate card",
    )
    sum_p.add_argument("--db", default=None, help="Custom path to SQLite database")

    # cumulative
    cum_p = subparsers.add_parser(
        "cumulative", help="Print cumulative measured savings across all tasks"
    )
    cum_p.add_argument(
        "--model",
        "-m",
        default=None,
        help="Simulate spend under a specific model pricing rate card",
    )
    cum_p.add_argument("--db", default=None, help="Custom path to SQLite database")

    # cascade
    casc_p = subparsers.add_parser(
        "cascade",
        help="Print multi-model spend cascade demonstrating how savings scale",
    )
    casc_p.add_argument("--db", default=None, help="Custom path to SQLite database")

    # diagnose
    diag_p = subparsers.add_parser(
        "diagnose", help="Print per-arm LLM turn and cache-health diagnostics"
    )
    diag_p.add_argument("--db", default=None, help="Custom path to SQLite database")
    diag_p.add_argument("--task", default=None, help="Optional task ID filter")

    # reprice
    rep_p = subparsers.add_parser(
        "reprice", help="Backfill cost_usd and cost_status for complete live runs"
    )
    rep_p.add_argument("--db", default=None, help="Custom path to SQLite database")
    rep_mode = rep_p.add_mutually_exclusive_group()
    rep_mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview repricing without modifying DB (default)",
    )
    rep_mode.add_argument(
        "--apply",
        action="store_true",
        help="Persist repriced cost_usd and cost_status to DB",
    )

    args = parser.parse_args()
    custom_db = Path(args.db) if hasattr(args, "db") and args.db else None

    if args.command == "init":
        conn = get_connection(custom_db)
        conn.close()
        print("✓ Ledger database initialized.")
    elif args.command == "migrate":
        conn = get_connection(custom_db)
        applied = migrate_db(conn)
        conn.close()
        if applied:
            print("✓ Database successfully migrated to Phase 1 schema.")
        else:
            print("✓ Database was already migrated (no changes needed).")
    elif args.command == "seed-pricing":
        p = Path(args.config) if args.config else None
        count = seed_pricing(pricing_path=p, db_path=custom_db, prune=args.prune)
        print(f"✓ Seeded pricing for {count} model(s) from config/PRICING.json.")
    elif args.command == "cascade":
        print_cascade(db_path=custom_db)
    elif args.command == "cumulative":
        print_summary(None, model_override=args.model, db_path=custom_db)
    elif args.command == "summary":
        print_summary(args.task_id, model_override=args.model, db_path=custom_db)
    elif args.command == "diagnose":
        print_diagnose(task_id=args.task, db_path=custom_db)
    elif args.command == "reprice":
        print_reprice(db_path=custom_db, apply=bool(args.apply))
    else:
        if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
            print_summary(sys.argv[1], db_path=custom_db)
        else:
            print_summary(None, db_path=custom_db)


if __name__ == "__main__":
    main()
