"""Unit coverage for Google Gemini CLI invocation, telemetry, and tool metrics."""

import json
from pathlib import Path
from types import SimpleNamespace

from scripts import ledger, runner


def test_gemini_command_uses_stream_json_and_expected_flags():
    command = runner._build_cli_command(
        "gemini", "fix the bug\nwith newline", Path.cwd(), "gemini-4-neon", 120
    )

    assert command == [
        "gemini",
        "--output-format",
        "stream-json",
        "--model",
        "gemini-4-neon",
        "--yolo",
        "--skip-trust",
        "-p",
        "",
    ]
    assert "--print-timeout" not in command
    assert "--dangerously-skip-permissions" not in command


def test_gemini_resolve_node_argv_bypasses_cmd_wrapper_on_windows(
    tmp_path: Path, monkeypatch
):
    cmd_path = tmp_path / "gemini.cmd"
    cmd_path.write_text("@echo off\n", encoding="utf-8")
    bundle_js = (
        tmp_path / "node_modules" / "@google" / "gemini-cli" / "bundle" / "gemini.js"
    )
    bundle_js.parent.mkdir(parents=True)
    bundle_js.write_text("// bundle\n", encoding="utf-8")

    # Leave pathlib and pytest on the host OS while exercising the Windows branch.
    monkeypatch.setattr(runner, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(
        runner.shutil,
        "which",
        lambda name: r"C:\Program Files\nodejs\node.exe" if name == "node" else None,
    )

    assert runner._resolve_gemini_node_argv(str(cmd_path)) == [
        r"C:\Program Files\nodejs\node.exe",
        str(bundle_js),
    ]
    assert runner._resolve_gemini_node_argv("gemini") == ["gemini"]


def test_gemini_resolve_cli_binary_prefers_cmd_on_windows(monkeypatch):
    windows = SimpleNamespace(name="nt", path=SimpleNamespace(exists=lambda _: False))
    monkeypatch.setattr(runner, "os", windows)

    def fake_which(name: str):
        if name == "gemini.cmd":
            return r"C:\npm\gemini.cmd"
        return r"C:\npm\gemini.ps1"

    monkeypatch.setattr(runner.shutil, "which", fake_which)
    assert runner._resolve_cli_binary("gemini") == r"C:\npm\gemini.cmd"


def test_gemini_result_stats_map_to_separate_schema_without_double_counting(
    tmp_path: Path,
):
    events = [
        json.dumps({"type": "init", "session_id": "s1", "model": "gemini-4-neon"}),
        json.dumps(
            {
                "type": "tool_use",
                "tool_name": "read_file",
                "tool_id": "t1",
                "parameters": {"path": "app.py"},
            }
        ),
        json.dumps({"type": "tool_result", "tool_id": "t1", "status": "success"}),
        json.dumps(
            {
                "type": "result",
                "status": "success",
                "stats": {
                    "input_tokens": 1_000_000,  # total prompt = cached + uncached
                    "cached": 800_000,
                    "input": 200_000,  # fresh uncached input
                    "output_tokens": 100_000,
                    "total_tokens": 1_100_000,
                    "duration_ms": 4250,
                },
            }
        ),
    ]

    normalized = runner._normalize_gemini_events(events)
    parsed = ledger.validate_and_parse_telemetry(normalized, adapter_name="separate")

    assert parsed["has_usage"] is True
    assert parsed["usage"]["input_tokens"] == 200_000
    assert parsed["usage"]["cache_read_tokens"] == 800_000
    assert parsed["usage"]["output_tokens"] == 100_000
    assert parsed["usage"]["thinking_tokens"] is None
    assert parsed["usage"]["total_tokens"] == 1_100_000
    assert parsed["num_turns"] == 2
    assert parsed["duration_seconds"] == 4.25

    db_file = tmp_path / "gemini_cost.db"
    conn = ledger.get_connection(db_file)
    ledger.seed_pricing(conn=conn)
    cost = ledger.calculate_cost_detailed(
        input_tokens=parsed["usage"]["input_tokens"],
        cache_read_tokens=parsed["usage"]["cache_read_tokens"],
        output_tokens=parsed["usage"]["output_tokens"],
        thinking_tokens=parsed["usage"]["thinking_tokens"],
        model="gemini-4-neon",
        conn=conn,
    )
    conn.close()

    # gemini-4-neon: $3.00/M input, $0.15/M cache_read, $15.00/M output
    # 0.2M * 3.00 + 0.8M * 0.15 + 0.1M * 15.00 = 0.60 + 0.12 + 1.50 = 2.22
    assert cost["cost_status"] == "usage_estimate"
    assert cost["cost_usd"] == 2.22


def test_gemini_fallback_uncached_input_when_input_field_absent():
    events = [
        json.dumps(
            {"type": "message", "role": "assistant", "content": "Done.", "delta": False}
        ),
        json.dumps(
            {
                "type": "result",
                "status": "success",
                "stats": {
                    "input_tokens": 5000,
                    "cached": 3200,
                    "output_tokens": 400,
                    "total_tokens": 5400,
                    "duration_ms": 1500,
                },
            }
        ),
    ]

    parsed = ledger.validate_and_parse_telemetry(
        runner._normalize_gemini_events(events), adapter_name="separate"
    )
    assert parsed["usage"]["input_tokens"] == 1800
    assert parsed["usage"]["cache_read_tokens"] == 3200
    assert parsed["usage"]["output_tokens"] == 400
    assert parsed["usage"]["thinking_tokens"] is None
    assert parsed["num_turns"] == 1
    assert parsed["duration_seconds"] == 1.5


def test_gemini_residual_thinking_tokens_computed_only_when_positive():
    events_with_thoughts = [
        json.dumps(
            {
                "type": "result",
                "stats": {
                    "input_tokens": 1000,
                    "cached": 200,
                    "input": 800,
                    "output_tokens": 300,
                    "total_tokens": 1550,
                },
            }
        ),
    ]
    parsed = ledger.validate_and_parse_telemetry(
        runner._normalize_gemini_events(events_with_thoughts), adapter_name="separate"
    )
    assert parsed["usage"]["thinking_tokens"] == 250

    events_no_thoughts = [
        json.dumps(
            {
                "type": "result",
                "stats": {
                    "input_tokens": 1000,
                    "cached": 200,
                    "input": 800,
                    "output_tokens": 300,
                    "total_tokens": 1300,
                },
            }
        ),
    ]
    parsed_none = ledger.validate_and_parse_telemetry(
        runner._normalize_gemini_events(events_no_thoughts), adapter_name="separate"
    )
    assert parsed_none["usage"]["thinking_tokens"] is None


def test_gemini_missing_stats_or_token_fields_do_not_invent_zeros():
    assert (
        runner._normalize_gemini_events(
            [
                json.dumps({"type": "result", "status": "error"}),
                json.dumps(
                    {"type": "result", "status": "error", "stats": {"duration_ms": 500}}
                ),
            ]
        )
        == []
    )

    parsed = ledger.validate_and_parse_telemetry(
        runner._normalize_gemini_events([json.dumps({"type": "result", "stats": {}})]),
        adapter_name="separate",
    )
    assert parsed["has_usage"] is False
    assert parsed["usage"]["input_tokens"] is None
    assert parsed["usage"]["output_tokens"] is None


def test_gemini_malformed_and_non_dict_lines_are_ignored():
    assert (
        runner._normalize_gemini_events(
            [
                "not json",
                json.dumps(["list", "not", "dict"]),
                json.dumps(42),
                json.dumps({"type": "message", "role": "user", "content": "hi"}),
            ]
        )
        == []
    )


def test_gemini_phase1_plan_text_extracts_delta_and_nondelta_messages():
    delta_lines = [
        json.dumps(
            {
                "type": "message",
                "role": "assistant",
                "content": "Target: ",
                "delta": True,
            }
        ),
        json.dumps(
            {
                "type": "message",
                "role": "assistant",
                "content": "runner.py",
                "delta": True,
            }
        ),
        json.dumps(
            {"type": "message", "role": "user", "content": "ignored", "delta": False}
        ),
    ]
    assert runner._extract_phase1_plan_text(delta_lines) == ("Target: runner.py", False)

    nondelta_lines = [
        json.dumps(
            {
                "type": "message",
                "role": "assistant",
                "content": "Interim note",
                "delta": False,
            }
        ),
        json.dumps(
            {
                "type": "message",
                "role": "assistant",
                "content": "Final Plan: update ledger.py",
                "delta": False,
            }
        ),
    ]
    assert runner._extract_phase1_plan_text(nondelta_lines) == (
        "Final Plan: update ledger.py",
        False,
    )
    assert runner._extract_phase1_plan_text(nondelta_lines, max_chars=10) == (
        "Final Plan",
        True,
    )


def test_gemini_tool_metrics_count_tool_use_and_errors():
    events = [
        json.dumps(
            {
                "type": "tool_use",
                "tool_name": "read_file",
                "tool_id": "c1",
                "parameters": {"path": "a.py"},
            }
        ),
        json.dumps({"type": "tool_result", "tool_id": "c1", "status": "success"}),
        json.dumps(
            {
                "type": "tool_use",
                "tool_name": "run_command",
                "tool_id": "c2",
                "parameters": {"path": "b.py"},
            }
        ),
        json.dumps(
            {
                "type": "tool_result",
                "tool_id": "c2",
                "status": "error",
                "error": {"type": "ExitError"},
            }
        ),
        json.dumps(
            {
                "type": "tool_use",
                "tool_name": "run_command",
                "tool_id": "c3",
                "parameters": {},
            }
        ),
        json.dumps({"type": "tool_result", "tool_id": "c3", "status": "success"}),
    ]

    metrics = ledger.extract_ndjson_tool_metrics(events)

    assert metrics["tool_calls_count"] == 3
    assert metrics["tool_errors_count"] == 1
    assert metrics["max_consecutive_tool_streak"] == 2
    assert metrics["loop_detected"] is False
    assert metrics["events"][0]["target_path"] == "a.py"
    assert metrics["events"][0]["status"] == "SUCCESS"
    assert metrics["events"][1]["status"] == "ERROR"
    assert metrics["events"][2]["status"] == "SUCCESS"
