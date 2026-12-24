"""Unit coverage for Codex CLI invocation and usage event normalization."""

import json
from pathlib import Path

from scripts import ledger, runner


def test_codex_command_uses_exec_json_and_workspace_write():
    command = runner._build_cli_command(
        "codex", "fix the issue", Path.cwd(), "gpt-6-luna", 90
    )

    assert command[:2] == ["codex", "exec"]
    assert "--json" in command
    assert "--skip-git-repo-check" in command
    assert "--sandbox" in command
    assert "workspace-write" in command
    assert "--add-dir" in command
    assert str(Path.cwd()) in command
    assert "--model" in command
    assert command[-1] == "fix the issue"


def test_codex_turn_usage_maps_to_ledger_subset_schema():
    events = [
        json.dumps({"type": "turn.started", "turn_id": "t1"}),
        json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 1200,
            "cached_input_tokens": 800,
            "output_tokens": 240,
            "reasoning_output_tokens": 40,
        }}),
    ]

    parsed = ledger.validate_and_parse_telemetry(
        runner._normalize_codex_events(events), adapter_name="subset"
    )

    assert parsed["has_usage"] is True
    assert parsed["usage"]["input_tokens"] == 1200
    assert parsed["usage"]["cache_read_tokens"] == 800
    assert parsed["usage"]["output_tokens"] == 240
    assert parsed["usage"]["thinking_tokens"] == 40
    assert parsed["usage"]["total_tokens"] == 1440
    assert parsed["num_turns"] == 1


def test_codex_multiple_turns_use_final_cumulative_usage_once():
    events = [
        json.dumps({"type": "turn.started"}),
        json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 10, "cached_input_tokens": 2, "output_tokens": 3,
        }}),
        json.dumps({"type": "turn.started"}),
        json.dumps({"type": "turn.completed", "usage": {
            "input_tokens": 35, "cached_input_tokens": 8, "output_tokens": 9,
        }}),
    ]

    parsed = ledger.validate_and_parse_telemetry(
        runner._normalize_codex_events(events), adapter_name="subset"
    )

    assert parsed["num_turns"] == 2
    assert parsed["usage"]["input_tokens"] == 35
    assert parsed["usage"]["cache_read_tokens"] == 8
    assert parsed["usage"]["output_tokens"] == 9


def test_codex_events_without_usage_do_not_invent_zero_counts():
    normalized = runner._normalize_codex_events([
        json.dumps({"type": "turn.started"}),
        json.dumps({"type": "turn.completed"}),
    ])

    parsed = ledger.validate_and_parse_telemetry(normalized)

    assert parsed["has_usage"] is False
    assert parsed["usage"]["input_tokens"] is None
    assert parsed["usage"]["output_tokens"] is None


def test_codex_malformed_and_non_event_lines_are_ignored():
    assert runner._normalize_codex_events([
        "not json",
        json.dumps(["not", "an", "event"]),
        json.dumps({"type": "item.completed", "item": {"type": "agent_message"}}),
    ]) == []


def test_codex_low_reasoning_is_passed_as_cli_config(monkeypatch):
    monkeypatch.setenv("AI_LAB_CODEX_REASONING_EFFORT", "low")
    command = runner._build_cli_command("codex", "plan", Path.cwd(), "gpt-6.2-sol", 90)
    assert command[-3:] == ["-c", 'model_reasoning_effort="low"', "plan"]


def test_codex_phase1_hands_off_final_completed_agent_message():
    events = [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Reading files"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "Target Files: graph.py"}},
        {"type": "item.completed", "item": {"type": "command_execution", "text": "command"}},
        {"type": "turn.completed"},
    ]
    lines = [json.dumps(event) for event in events]
    assert runner._extract_phase1_plan_text(lines) == ("Target Files: graph.py", False)
    assert runner._extract_phase1_plan_text(lines, max_chars=6) == ("Target", True)
