#!/usr/bin/env python3
"""
scripts/campaign.py - Controlled Repeated Comparisons: Campaign Matrix Planner & Report Generator

Implements Phase 4 specifications:
- REP-01: Controlled evaluation matrices: Tasks × Arms × Repetitions with predeclared, randomized arm order.
- REP-02: Retention of all scheduled attempts (completed, failed, timed-out, unexecuted) with execution coverage.
- REP-03: Exact per-arm sample counts without masquerading as balanced.
- REP-04: Honest empty state when no eligible measured runs exist.
- REP-05: Undefined savings percentage when baseline estimated cost is zero, with absolute numbers reported.
- REP-06: Undefined cost-per-success when all verified outcomes fail (never fake $0.00).
- REP-07: Decoupled correctness and telemetry (correct run lacking telemetry counted in correctness, excluded from cost with reason).
- REP-08: Paired cost difference excludes pairs where either member lacks complete cost; reports missing-pair count.
- REP-09: Cold and warm cache conditions stratified separately rather than blended silently.
- REP-10: Task-level results retained alongside pooled summaries, with explicit pooling methodology.
"""

import argparse
import ast
from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
import copy
import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fractions import Fraction
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import random
import re
import sqlite3
import subprocess
import sys
import uuid
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

# Ensure UTF-8 output encoding
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

# Path setup
SCRIPTS_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ledger  # noqa: E402
import runner  # noqa: E402

# ---------------------------------------------------------------------------
# Constants & Arm Configurations
# ---------------------------------------------------------------------------

SUPPORTED_ARMS = (
    "baseline",
    "icm",
    "delegation",
    "icm_lite",
    "icm_v2",
    "icm_v3",
    "icm_staged",
)

DEFAULT_ARM_CONFIGS: Dict[str, Dict[str, Any]] = {
    "baseline": {
        "arm": "baseline",
        "model": "gemini-2.5-pro",
        "description": "Arm A: Unconstrained single-session baseline",
        "governance_instructions": None,
        "skills": [],
        "subagents": [],
    },
    "icm": {
        "arm": "icm",
        "model": "gemini-2.5-pro",
        "description": "Arm B: Interpretable Context Methodology (staged governance)",
        "governance_instructions": "Enforce ICM 5-stage pipeline: 01_intake -> 02_plan -> 03_exec -> 04_verify -> 05_retro.",
        "skills": ["ai-lab"],
        "subagents": [],
    },
    "delegation": {
        "arm": "delegation",
        "model": "gemini-2.5-pro",
        "description": "Arm C: Subagent delegation / multi-agent orchestration",
        "governance_instructions": "ICM staged governance with specialized worker delegation.",
        "skills": ["ai-lab", "build-agents"],
        "subagents": ["planner", "coder", "evaluator"],
    },
    "icm_lite": {
        "arm": "icm_lite",
        "model": "gemini-2.5-pro",
        "description": "Arm D: ICM-Lite (lightweight staged contract for scoped tasks)",
        "governance_instructions": "Enforce ICM-Lite contract: scoped intake -> plan -> diff-only exec -> verify.",
        "skills": ["ai-lab"],
        "subagents": [],
    },
    "icm_v2": {
        "arm": "icm_v2",
        "model": "gemini-2.5-pro",
        "description": "Arm E: ICM v2 (AST symbol-map governed contract)",
        "governance_instructions": "Enforce ICM v2 contract with pre-injected compact AST repo map.",
        "skills": ["ai-lab"],
        "subagents": [],
    },
    "icm_v3": {
        "arm": "icm_v3",
        "model": "gemini-2.5-pro",
        "description": "Arm F: ICM v3 (next-generation staged governance)",
        "governance_instructions": "Enforce ICM v3 staged governance contract.",
        "skills": ["ai-lab"],
        "subagents": [],
    },
    "icm_staged": {
        "arm": "icm_staged",
        "model": "gemini-2.5-pro",
        "description": "Arm G: ICM staged pipeline with explicit stage checkpoints",
        "governance_instructions": "Enforce ICM staged pipeline with explicit per-stage checkpoints.",
        "skills": ["ai-lab"],
        "subagents": [],
    },
}

CACHE_CONDITIONS = ("cold", "warm")

# Arms with a dedicated runner routing contract (runner.run_benchmark_live `mode`).
# Arms absent here keep the runner's default prompt semantics for their arm name.
ARM_ROUTING_MODES: Dict[str, str] = {
    "icm_lite": "icm-lite",
    "icm_v2": "icm-v2",
    "icm_v3": "icm-v3",
    "icm_staged": "icm-staged",
}


# ---------------------------------------------------------------------------
# Campaign Data Models (REP-01, REP-02)
# ---------------------------------------------------------------------------


@dataclass
class CampaignSlot:
    """Represents a single scheduled evaluation attempt in the campaign matrix."""

    slot_id: str
    campaign_id: str
    task_id: str
    task_version: str
    repetition_index: int
    arm: str
    planned_order: int
    cache_condition: str = "cold"
    intended_cache_condition: str = "cold"
    observed_cache_condition: str = "unknown"
    model: str = "gemini-2.5-pro"
    model_settings: Dict[str, Any] = field(
        default_factory=lambda: {"temperature": 0.0, "top_p": 1.0}
    )
    resource_budget: Dict[str, Any] = field(
        default_factory=lambda: {
            "timeout_seconds": 600.0,
            "max_cost_usd": 10.0,
            "max_turns": 10,
        }
    )
    status: str = (
        "scheduled"  # scheduled, completed, failed, timed_out, unexecuted, interrupted
    )
    execution_status: Optional[str] = None
    verification_status: Optional[str] = None
    run_id: Optional[int] = None
    cost_usd: Optional[float] = None
    cost_status: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    thinking_tokens: Optional[int] = None
    cache_read_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    duration_seconds: Optional[float] = None
    num_turns: Optional[int] = None
    exclusion_reasons: List[str] = field(default_factory=list)
    source_kind: str = "fixture"
    evidence_status: str = "unverified"
    is_simulation: int = 0
    evidence_ref: Optional[str] = None
    evidence_hash: Optional[str] = None
    error_message: Optional[str] = None
    notes: Optional[str] = None
    quality_scores: Optional[Dict[str, Any]] = None

    def __post_init__(self):
        if self.cache_condition and (
            not self.intended_cache_condition or self.intended_cache_condition == "cold"
        ):
            self.intended_cache_condition = self.cache_condition
        elif self.intended_cache_condition:
            self.cache_condition = self.intended_cache_condition

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CampaignSlot":
        allowed = {f.name for f in dataclasses.fields(cls)}
        filtered = {k: v for k, v in data.items() if k in allowed}
        return cls(**filtered)

    def to_ledger_run(self, timestamp: Optional[str] = None) -> Dict[str, Any]:
        """Convert slot outcome to ledger run dictionary."""
        notes_dict: Dict[str, Any] = {
            "slot_id": self.slot_id,
            "campaign_id": self.campaign_id,
            "task_version": self.task_version,
            "planned_order": self.planned_order,
            "cache_condition": self.cache_condition,
            "intended_cache_condition": self.intended_cache_condition,
            "observed_cache_condition": self.observed_cache_condition,
        }
        if self.notes:
            notes_dict["user_notes"] = self.notes
        if self.quality_scores is not None:
            notes_dict["quality_scores"] = self.quality_scores

        return {
            "task_id": self.task_id,
            "arm": self.arm,
            "model": self.model,
            "run_index": self.repetition_index,
            "timestamp": timestamp or datetime.now(timezone.utc).isoformat(),
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "thinking_tokens": self.thinking_tokens or 0,
            "cache_read_tokens": self.cache_read_tokens or 0,
            "total_tokens": self.total_tokens,
            "num_turns": self.num_turns or 1,
            "duration_seconds": self.duration_seconds or 0.0,
            "source_kind": self.source_kind or "fixture",
            "evidence_status": self.evidence_status
            or ("verified" if self.status == "completed" else "unverified"),
            "exclusion_reasons": self.exclusion_reasons,
            "cost_status": self.cost_status
            or ("usage_estimate" if self.cost_usd is not None else "unknown"),
            "cost_usd": self.cost_usd,
            "is_simulation": self.is_simulation,
            "evidence_ref": self.evidence_ref,
            "evidence_hash": self.evidence_hash,
            "notes": json.dumps(notes_dict),
            "execution_status": self.execution_status or self.status,
            "verification_status": self.verification_status or "not_run",
            "manifest_id": self.campaign_id,
        }


@dataclass
class CampaignManifest:
    """Immutable campaign manifest defining tasks, arms, repetitions, randomized order, and execution slots."""

    campaign_id: str
    created_at: str
    tasks: List[Dict[str, Any]]
    arms: List[str]
    arm_configs: Dict[str, Dict[str, Any]]
    repetitions: int
    random_seed: Optional[int]
    cache_conditions: List[str]
    slots: List[CampaignSlot]
    manifest_hash: str = ""

    def __post_init__(self):
        # Finding 4: Do NOT auto-compute a hash if missing when loading a manifest
        pass

    def compute_manifest_hash(self) -> str:
        """Compute SHA-256 integrity hash of the scheduled matrix plan."""
        canonical_plan = {
            "campaign_id": self.campaign_id,
            "tasks": self.tasks,
            "arms": self.arms,
            "arm_configs": self.arm_configs,
            "repetitions": self.repetitions,
            "random_seed": self.random_seed,
            "cache_conditions": self.cache_conditions,
            "slots": [
                {
                    "slot_id": s.slot_id,
                    "task_id": s.task_id,
                    "task_version": s.task_version,
                    "repetition_index": s.repetition_index,
                    "arm": s.arm,
                    "planned_order": s.planned_order,
                    "cache_condition": s.cache_condition,
                    "model": s.model,
                    "model_settings": s.model_settings,
                    "resource_budget": s.resource_budget,
                }
                for s in self.slots
            ],
        }
        raw = json.dumps(canonical_plan, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def verify_integrity(self) -> bool:
        """Verify that the manifest plan has not been tampered with."""
        if not self.manifest_hash:
            return False
        return self.compute_manifest_hash() == self.manifest_hash

    def to_dict(self) -> Dict[str, Any]:
        return {
            "campaign_id": self.campaign_id,
            "created_at": self.created_at,
            "tasks": self.tasks,
            "arms": self.arms,
            "arm_configs": self.arm_configs,
            "repetitions": self.repetitions,
            "random_seed": self.random_seed,
            "cache_conditions": self.cache_conditions,
            "manifest_hash": self.manifest_hash,
            "slots": [s.to_dict() for s in self.slots],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CampaignManifest":
        slots = [CampaignSlot.from_dict(s) for s in data.get("slots", [])]
        return cls(
            campaign_id=data["campaign_id"],
            created_at=data.get("created_at", datetime.now(timezone.utc).isoformat()),
            tasks=data.get("tasks", []),
            arms=data.get("arms", []),
            arm_configs=data.get("arm_configs", {}),
            repetitions=data.get("repetitions", 1),
            random_seed=data.get("random_seed"),
            cache_conditions=data.get("cache_conditions", ["cold"]),
            slots=slots,
            manifest_hash=data.get("manifest_hash", ""),
        )

    @classmethod
    def from_json(cls, json_str: str) -> "CampaignManifest":
        return cls.from_dict(json.loads(json_str))

    def save(self, path: Path) -> Path:
        """Save manifest to a JSON file."""
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.to_json(), encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: Path) -> "CampaignManifest":
        """Load manifest from a JSON file."""
        p = Path(path)
        return cls.from_json(p.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# Campaign Matrix Planner (REP-01)
# ---------------------------------------------------------------------------


def plan_campaign(
    tasks: List[Union[str, Dict[str, Any]]],
    arms: Optional[List[str]] = None,
    repetitions: int = 1,
    random_seed: Optional[int] = None,
    cache_conditions: Optional[List[str]] = None,
    model: str = "gemini-2.5-pro",
    model_settings: Optional[Dict[str, Any]] = None,
    resource_budget: Optional[Dict[str, Any]] = None,
    arm_configs: Optional[Dict[str, Dict[str, Any]]] = None,
    campaign_id: Optional[str] = None,
    start_repetition: int = 1,
) -> CampaignManifest:
    """
    Schedule controlled evaluation matrices: Tasks × Arms × Repetitions with predeclared, randomized arm order (REP-01).

    Args:
        tasks: List of task IDs or task specification dictionaries.
        arms: List of arms to evaluate (e.g., ["baseline", "icm"] or ["baseline", "icm", "delegation"]).
        repetitions: Number of repetitions per task × arm combination.
        random_seed: Seed for reproducible arm order randomization. If None, a deterministic seed is generated and recorded.
        cache_conditions: List of cache conditions to stratify (default ["cold"], or ["cold", "warm"]).
        model: Target model identifier.
        model_settings: Model sampling parameters (temperature, top_p, etc.).
        resource_budget: Resource budgets (timeout_seconds, max_cost_usd, max_turns).
        arm_configs: Custom arm configurations mapping arm name to settings.
        campaign_id: Unique campaign identifier.
        start_repetition: Starting 1-based repetition index (default 1).
    """
    if not tasks:
        raise ValueError("Campaign must include at least one task.")
    if repetitions < 1:
        raise ValueError("Campaign repetitions must be >= 1.")
    if start_repetition < 1:
        raise ValueError("Campaign start_repetition must be >= 1.")

    selected_arms = list(arms or ["baseline", "icm"])
    for a in selected_arms:
        if a not in SUPPORTED_ARMS and (arm_configs is None or a not in arm_configs):
            raise ValueError(f"Unsupported arm '{a}'. Supported arms: {SUPPORTED_ARMS}")

    normalized_tasks: List[Dict[str, Any]] = []
    for t in tasks:
        if isinstance(t, str):
            normalized_tasks.append(
                {"task_id": t, "task_version": runner.benchmark_version(t)}
            )
        elif isinstance(t, dict):
            if "task_id" not in t:
                raise ValueError("Task dict must contain 'task_id'.")
            normalized_tasks.append(
                {
                    "task_id": t["task_id"],
                    "task_version": t["task_version"]
                    if "task_version" in t
                    else runner.benchmark_version(t["task_id"]),
                    "description": t.get("description", ""),
                }
            )

    active_cache_conds = list(cache_conditions or ["cold"])
    for c in active_cache_conds:
        if c not in CACHE_CONDITIONS:
            raise ValueError(
                f"Unsupported cache condition '{c}'. Supported: {CACHE_CONDITIONS}"
            )

    final_arm_configs: Dict[str, Dict[str, Any]] = {}
    for a in selected_arms:
        cfg = dict(DEFAULT_ARM_CONFIGS.get(a, {"arm": a, "model": model}))
        if arm_configs and a in arm_configs:
            cfg.update(arm_configs[a])
        final_arm_configs[a] = cfg

    effective_seed = random_seed if random_seed is not None else 42
    rng = random.Random(effective_seed)

    cid = (
        campaign_id
        or f"cmp_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{effective_seed}"
    )

    slots: List[CampaignSlot] = []
    planned_order_seq = 1

    default_settings = model_settings or {"temperature": 0.0, "top_p": 1.0}
    default_budget = resource_budget or {
        "timeout_seconds": 600.0,
        "max_cost_usd": 10.0,
        "max_turns": 10,
    }

    # Generate matrix: Tasks × Repetitions × Cache Conditions × Randomized Arms
    for task_info in normalized_tasks:
        tid = task_info["task_id"]
        tver = task_info["task_version"]

        for rep_idx in range(start_repetition, start_repetition + repetitions):
            for cond in active_cache_conds:
                # Predeclared randomized arm order within this block (REP-01)
                shuffled_arms = list(selected_arms)
                rng.shuffle(shuffled_arms)

                for arm_name in shuffled_arms:
                    slot_id = f"{cid}_{tid}_rep{rep_idx}_{arm_name}_{cond}"
                    slot = CampaignSlot(
                        slot_id=slot_id,
                        campaign_id=cid,
                        task_id=tid,
                        task_version=tver,
                        repetition_index=rep_idx,
                        arm=arm_name,
                        planned_order=planned_order_seq,
                        cache_condition=cond,
                        intended_cache_condition=cond,
                        observed_cache_condition="unknown",
                        model=model,
                        model_settings=copy.deepcopy(default_settings),
                        resource_budget=copy.deepcopy(default_budget),
                        status="scheduled",
                    )
                    slots.append(slot)
                    planned_order_seq += 1

    manifest = CampaignManifest(
        campaign_id=cid,
        created_at=datetime.now(timezone.utc).isoformat(),
        tasks=normalized_tasks,
        arms=selected_arms,
        arm_configs=final_arm_configs,
        repetitions=repetitions,
        random_seed=effective_seed,
        cache_conditions=active_cache_conds,
        slots=slots,
    )
    manifest.manifest_hash = manifest.compute_manifest_hash()
    return manifest


# ---------------------------------------------------------------------------
# Offline & Fixture Campaign Execution (REP-01, REP-02)
# ---------------------------------------------------------------------------


def simulate_slot_execution(
    slot: CampaignSlot,
    outcome: str = "completed",
    passed: bool = True,
    input_tokens: Optional[int] = 25000,
    output_tokens: Optional[int] = 1200,
    cache_read_tokens: Optional[int] = 5000,
    thinking_tokens: Optional[int] = 100,
    cost_usd: Optional[float] = None,
    cost_status: Optional[str] = None,
    duration_seconds: float = 12.0,
    num_turns: int = 3,
    error_message: Optional[str] = None,
    exclusion_reasons: Optional[List[str]] = None,
    observed_cache_condition: Optional[str] = None,
) -> CampaignSlot:
    """
    Update a slot with simulated execution outcome without live network calls (REP-02).
    Retains all scheduled attempts (completed, failed, timed-out, unexecuted, interrupted).
    """
    slot.status = outcome
    slot.execution_status = outcome
    slot.duration_seconds = duration_seconds
    slot.num_turns = num_turns
    slot.error_message = error_message
    slot.exclusion_reasons = list(exclusion_reasons or [])
    if observed_cache_condition is not None:
        slot.observed_cache_condition = observed_cache_condition

    if outcome == "unexecuted":
        slot.verification_status = "not_run"
        slot.cost_status = "unknown"
        slot.cost_usd = None
        slot.input_tokens = None
        slot.output_tokens = None
        slot.total_tokens = None
        return slot

    if outcome == "completed":
        slot.verification_status = "passed" if passed else "failed"
    elif outcome in ("timed_out", "failed", "interrupted"):
        slot.verification_status = "failed"
    else:
        slot.verification_status = "not_run"

    slot.input_tokens = input_tokens
    slot.output_tokens = output_tokens
    slot.cache_read_tokens = cache_read_tokens
    slot.thinking_tokens = thinking_tokens

    if input_tokens is not None and output_tokens is not None:
        slot.total_tokens = input_tokens + output_tokens + (thinking_tokens or 0)
    else:
        slot.total_tokens = None

    slot.cost_usd = cost_usd
    slot.cost_status = cost_status or (
        "usage_estimate" if cost_usd is not None else "unknown"
    )

    return slot


def execute_campaign_mock(
    manifest: CampaignManifest,
    slot_outcomes: Optional[Dict[str, Dict[str, Any]]] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
) -> CampaignManifest:
    """
    Execute campaign offline by updating all slots and optionally recording them into a ledger.
    Every scheduled attempt is retained (REP-02).
    """
    manifest_copy = copy.deepcopy(manifest)
    outcomes = slot_outcomes or {}

    db_conn = None
    should_close = False
    if conn is not None:
        db_conn = conn
    elif db_path is not None:
        db_conn = ledger.get_connection(db_path)
        should_close = True

    try:
        for slot in manifest_copy.slots:
            if slot.slot_id in outcomes:
                cfg = outcomes[slot.slot_id]
                simulate_slot_execution(slot, **cfg)
            else:
                # Default completed passing execution
                simulate_slot_execution(
                    slot,
                    outcome="completed",
                    passed=True,
                    input_tokens=25000 if slot.arm == "baseline" else 15000,
                    output_tokens=1200 if slot.arm == "baseline" else 800,
                    cache_read_tokens=5000 if slot.arm == "baseline" else 8000,
                    cost_usd=0.08 if slot.arm == "baseline" else 0.04,
                )

            if db_conn is not None:
                run_dict = slot.to_ledger_run()
                run_id = ledger.record_run(
                    task_id=run_dict["task_id"],
                    arm=run_dict["arm"],
                    model=run_dict["model"],
                    run_index=run_dict["run_index"],
                    timestamp=run_dict["timestamp"],
                    input_tokens=run_dict["input_tokens"],
                    output_tokens=run_dict["output_tokens"],
                    thinking_tokens=run_dict["thinking_tokens"],
                    cache_read_tokens=run_dict["cache_read_tokens"],
                    total_tokens=run_dict["total_tokens"],
                    num_turns=run_dict["num_turns"],
                    duration_seconds=run_dict["duration_seconds"],
                    source_kind=run_dict["source_kind"],
                    evidence_status=run_dict["evidence_status"],
                    exclusion_reasons=run_dict["exclusion_reasons"],
                    cost_status=run_dict["cost_status"],
                    cost_usd=run_dict["cost_usd"],
                    is_simulation=run_dict["is_simulation"],
                    notes=run_dict["notes"],
                    execution_status=run_dict["execution_status"],
                    verification_status=run_dict["verification_status"],
                    manifest_id=run_dict["manifest_id"],
                    conn=db_conn,
                )
                slot.run_id = run_id
    finally:
        if should_close and db_conn is not None:
            db_conn.close()

    return manifest_copy


# ---------------------------------------------------------------------------
# Live Campaign Batch Execution (REP-01, REP-02, REP-09)
# ---------------------------------------------------------------------------


class CampaignLockError(RuntimeError):
    """Raised when another live coordinator already holds the campaign lock."""

    pass


def acquire_campaign_lock(
    conn: sqlite3.Connection,
    campaign_id: str,
    pid: Optional[int] = None,
    plan_hash: Optional[str] = None,
) -> int:
    """Acquire an exclusive SQLite lock; validate the plan before quarantining slots."""
    current_pid = int(pid if pid is not None else os.getpid())
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if (
            plan_hash is not None
            and conn.execute(
                "SELECT 1 FROM campaign_slots WHERE campaign_id=? AND plan_hash<>? LIMIT 1",
                (campaign_id, plan_hash),
            ).fetchone()
            is not None
        ):
            conn.rollback()
            raise ValueError(
                f"Plan hash mismatch for existing campaign_id '{campaign_id}'"
            )
        row = conn.execute(
            "SELECT pid, started_at FROM campaign_locks WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchone()
        if row is not None:
            existing_pid = int(row["pid"])
            if existing_pid == current_pid or runner._pid_alive(existing_pid):
                conn.rollback()
                raise CampaignLockError(
                    f"Campaign '{campaign_id}' is already locked by live PID {existing_pid}"
                )
        conn.execute(
            """
            UPDATE campaign_slots
            SET status = 'ambiguous',
                cost_complete = 0,
                error_message = COALESCE(error_message, 'coordinator_crashed_in_flight'),
                updated_at = ?
            WHERE campaign_id = ? AND status IN ('claimed', 'running')
            """,
            (now_iso, campaign_id),
        )
        conn.execute(
            """
            INSERT OR REPLACE INTO campaign_locks (campaign_id, pid, started_at)
            VALUES (?, ?, ?)
            """,
            (campaign_id, current_pid, now_iso),
        )
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    return current_pid


def release_campaign_lock(
    conn: sqlite3.Connection,
    campaign_id: str,
    pid: Optional[int] = None,
) -> None:
    """Release ``campaign_id`` lock if still owned by ``pid``."""
    current_pid = int(pid if pid is not None else os.getpid())
    try:
        with conn:
            conn.execute(
                "DELETE FROM campaign_locks WHERE campaign_id = ? AND pid = ?",
                (campaign_id, current_pid),
            )
    except sqlite3.Error:
        pass


_IN_FLIGHT_SLOT_STATUSES = {"claimed", "running"}
_TERMINAL_SLOT_STATUSES = {
    "completed",
    "failed",
    "timed_out",
    "interrupted",
    "ambiguous",
}


def _finite_nonnegative_usd(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        amount = float(value)
    except OverflowError:
        return None
    return amount if math.isfinite(amount) and amount >= 0 else None


def _validate_spend_limits(budget_usd: Optional[float], slot_cap_usd: float) -> None:
    if budget_usd is not None and _finite_nonnegative_usd(budget_usd) is None:
        raise ValueError("budget_usd must be finite and nonnegative")
    cap = _finite_nonnegative_usd(slot_cap_usd)
    if cap is None or cap <= 0:
        raise ValueError("slot_cap_usd must be finite and positive")


def _has_complete_cost(
    result: Dict[str, Any], status: str, gemini_cli: bool = False
) -> bool:
    """Require explicit cost evidence, not only a numeric amount."""
    if status not in _TERMINAL_SLOT_STATUSES - {"ambiguous"}:
        return False
    if (
        _finite_nonnegative_usd(result.get("cost_usd")) is None
        or result.get("cost_status") != "usage_estimate"
    ):
        return False
    reasons = result.get("exclusion_reasons") or []
    if not isinstance(reasons, (tuple, list)) or any(
        not isinstance(reason, str) or reason in ledger.COST_EXCLUSION_REASONS
        for reason in reasons
    ):
        return False
    requested, resolved = result.get("requested_model"), result.get("resolved_model")
    if requested and resolved and requested != resolved:
        return False
    if gemini_cli or "usage" in result:
        usage = result.get("usage")
        keys = (
            ("input_tokens", "output_tokens", "cache_read_tokens", "thinking_tokens")
            if gemini_cli
            else (
                "input_tokens",
                "output_tokens",
            )
        )
        if not isinstance(usage, dict) or any(
            not isinstance(usage.get(key), int)
            or isinstance(usage[key], bool)
            or usage[key] < 0
            for key in keys
        ):
            return False
    retries = result.get("infra_retry_attempts") or []
    # A retry after an ambiguous provider failure may have incurred additional
    # spend. A final priced attempt alone cannot settle the whole slot.
    return isinstance(retries, list) and all(
        isinstance(attempt, dict) and attempt.get("retry_basis") == "local_exec_failure"
        for attempt in retries
    )


def sync_campaign_slots(
    conn: sqlite3.Connection,
    manifest: CampaignManifest,
    slot_cap_usd: Optional[float] = None,
) -> Dict[str, Dict[str, Any]]:
    """Validate immutable ``plan_hash`` and seed missing manifest slots as ``pending``."""
    if slot_cap_usd is not None:
        _validate_spend_limits(None, slot_cap_usd)
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute("BEGIN IMMEDIATE")
    try:
        existing_rows = conn.execute(
            "SELECT * FROM campaign_slots WHERE campaign_id = ?",
            (manifest.campaign_id,),
        ).fetchall()
        for row in existing_rows:
            if row["plan_hash"] != manifest.manifest_hash:
                conn.rollback()
                raise ValueError(
                    f"Plan hash mismatch for existing campaign_id '{manifest.campaign_id}'; "
                    "refusing to mutate locked campaign plan."
                )

        # For legacy attempts, the original dispatch cap is unknown. Use the
        # current configured reservation as a conservative fallback and persist
        # it. Never lower any unresolved previously recorded reservation.
        if slot_cap_usd is not None:
            conn.execute(
                "UPDATE campaign_slots SET reserved_cost_usd = MAX(COALESCE(reserved_cost_usd, 0), ?) "
                "WHERE campaign_id = ? AND status <> 'pending' AND cost_complete IS NOT 1",
                (float(slot_cap_usd), manifest.campaign_id),
            )

        existing_ids = {row["slot_id"] for row in existing_rows}
        for slot in manifest.slots:
            if slot.slot_id not in existing_ids:
                conn.execute(
                    """
                    INSERT INTO campaign_slots (
                        campaign_id, slot_id, plan_hash, planned_order, task_id,
                        arm, model, repetition_index, status, attempt_id, run_id,
                        estimated_cost_usd, error_message, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, NULL, NULL, NULL, ?)
                    """,
                    (
                        manifest.campaign_id,
                        slot.slot_id,
                        manifest.manifest_hash,
                        slot.planned_order,
                        slot.task_id,
                        slot.arm,
                        slot.model,
                        slot.repetition_index,
                        now_iso,
                    ),
                )
        conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise

    rows = conn.execute(
        "SELECT * FROM campaign_slots WHERE campaign_id = ?",
        (manifest.campaign_id,),
    ).fetchall()
    return {row["slot_id"]: dict(row) for row in rows}


def _campaign_spend_state(
    conn: sqlite3.Connection,
    campaign_id: str,
    slot_cap_usd: float,
) -> Tuple[Fraction, bool]:
    """Sum decimal USD inputs exactly, without an epsilon allowing over-dispatch."""
    charges = []
    unknown_terminal = False
    for row in conn.execute(
        "SELECT status, estimated_cost_usd, cost_complete, reserved_cost_usd "
        "FROM campaign_slots WHERE campaign_id = ? AND status <> 'pending'",
        (campaign_id,),
    ):
        amount = _finite_nonnegative_usd(row["estimated_cost_usd"])
        if (
            row["status"] in _TERMINAL_SLOT_STATUSES - {"ambiguous"}
            and row["cost_complete"] == 1
            and amount is not None
        ):
            charges.append(Fraction(str(amount)))
        else:
            reservation = _finite_nonnegative_usd(row["reserved_cost_usd"])
            charges.append(
                Fraction(
                    str(max(float(slot_cap_usd), reservation or 0.0, amount or 0.0))
                )
            )
            if row["status"] not in _IN_FLIGHT_SLOT_STATUSES:
                unknown_terminal = True
    return sum(charges, Fraction(0)), unknown_terminal


def claim_campaign_slot(
    conn: sqlite3.Connection,
    campaign_id: str,
    slot_id: str,
    attempt_id: str,
    budget_usd: Optional[float] = None,
    slot_cap_usd: float = 0.50,
    suspend_on_missing_telemetry: bool = False,
) -> Tuple[bool, str]:
    """Transactionally claim a ``pending`` slot if within the spend circuit breaker."""
    _validate_spend_limits(budget_usd, slot_cap_usd)
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT status FROM campaign_slots WHERE campaign_id = ? AND slot_id = ?",
            (campaign_id, slot_id),
        ).fetchone()
        if row is None:
            conn.rollback()
            return False, "skip_missing"
        status = str(row["status"])
        if status != "pending":
            conn.rollback()
            return False, f"skip_{status}"

        # A known bookkeeping contradiction is not merely missing telemetry.
        # Increasing/disabling a budget or restarting must not bypass review.
        if (
            conn.execute(
                "SELECT 1 FROM campaign_slots WHERE campaign_id=? AND error_message IN "
                "('result_cost_conflict','result_link_conflict','duplicate_finalization_conflict') LIMIT 1",
                (campaign_id,),
            ).fetchone()
            is not None
        ):
            conn.rollback()
            return False, "bookkeeping_conflict"

        if budget_usd is not None or suspend_on_missing_telemetry:
            committed, unknown_terminal = _campaign_spend_state(
                conn, campaign_id, slot_cap_usd
            )
            if suspend_on_missing_telemetry and unknown_terminal:
                conn.rollback()
                return False, "missing_telemetry"
            if budget_usd is not None and committed + Fraction(
                str(float(slot_cap_usd))
            ) > Fraction(str(float(budget_usd))):
                conn.rollback()
                return False, "budget_ceiling_reached"

        cur = conn.execute(
            """
            UPDATE campaign_slots
            SET status = 'claimed', attempt_id = ?, reserved_cost_usd = ?, cost_complete = 0, updated_at = ?
            WHERE campaign_id = ? AND slot_id = ? AND status = 'pending'
            """,
            (attempt_id, float(slot_cap_usd), now_iso, campaign_id, slot_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            return False, "skip_contended"
        conn.commit()
        return True, "claimed"
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


def finalize_campaign_slot(
    conn: sqlite3.Connection,
    campaign_id: str,
    slot_id: str,
    attempt_id: str,
    status: str,
    run_id: Optional[int] = None,
    cost_usd: Optional[float] = None,
    error_message: Optional[str] = None,
    cost_complete: bool = False,
) -> bool:
    """Fence finalization so stale workers cannot overwrite or re-settle terminal state."""
    if status not in _TERMINAL_SLOT_STATUSES:
        raise ValueError("cannot finalize a slot to a non-terminal status")
    cost_usd = _finite_nonnegative_usd(cost_usd)
    complete = int(cost_complete and cost_usd is not None and status != "ambiguous")
    now_iso = datetime.now(timezone.utc).isoformat()
    with conn:
        cur = conn.execute(
            """
            UPDATE campaign_slots
            SET status = ?, run_id = ?, estimated_cost_usd = ?, cost_complete = ?, error_message = ?, updated_at = ?
            WHERE campaign_id = ? AND slot_id = ? AND attempt_id = ? AND status IN ('claimed', 'running')
            """,
            (
                status,
                run_id,
                cost_usd,
                complete,
                error_message,
                now_iso,
                campaign_id,
                slot_id,
                attempt_id,
            ),
        )
        if cur.rowcount != 1:
            conn.execute(
                "UPDATE campaign_slots SET cost_complete=0, error_message=? "
                "WHERE campaign_id=? AND slot_id=? AND attempt_id=? AND status NOT IN ('pending','claimed','running')",
                ("duplicate_finalization_conflict", campaign_id, slot_id, attempt_id),
            )
    return cur.rowcount == 1


def _same_task_version(recorded: str, planned: str) -> bool:
    """Legacy manifests used both spellings of the original task revision."""
    return recorded == planned or (
        recorded in ("1", "1.0.0") and planned in ("1", "1.0.0")
    )


def _finalize_linked_attempt(
    conn: sqlite3.Connection,
    slot: CampaignSlot,
    attempt_id: str,
    status: str,
    run_id: Any,
    cost_usd: Optional[float],
    cost_complete: bool,
    result: Dict[str, Any],
    observed_cache: str,
    require_run: bool,
) -> Tuple[bool, bool, Optional[float]]:
    """Atomically finalize only the claimed attempt and its positively owned run.

    Missing/mismatched ownership or a duplicate terminal result cannot re-link
    another run. Leave the durable reservation uncertain and stop scheduling.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        owner = conn.execute(
            "SELECT status, attempt_id FROM campaign_slots WHERE campaign_id=? AND slot_id=?",
            (slot.campaign_id, slot.slot_id),
        ).fetchone()
        if owner is None or owner["attempt_id"] != attempt_id:
            conn.rollback()
            return False, False, None
        if owner["status"] not in _IN_FLIGHT_SLOT_STATUSES:
            conn.execute(
                "UPDATE campaign_slots SET cost_complete=0, error_message=? "
                "WHERE campaign_id=? AND slot_id=? AND attempt_id=?",
                (
                    "duplicate_finalization_conflict",
                    slot.campaign_id,
                    slot.slot_id,
                    attempt_id,
                ),
            )
            conn.commit()
            return False, False, None

        notes = None
        if isinstance(run_id, int) and not isinstance(run_id, bool) and run_id > 0:
            row = conn.execute(
                "SELECT * FROM runs WHERE id=? AND manifest_id=? AND task_id=? AND arm=? AND model=? "
                "AND run_index=? AND execution_status=?",
                (
                    run_id,
                    slot.campaign_id,
                    slot.task_id,
                    slot.arm,
                    slot.model,
                    slot.repetition_index,
                    status,
                ),
            ).fetchone()
            if row is not None:
                try:
                    candidate_notes = json.loads(row["notes"] or "{}")
                except (TypeError, ValueError):
                    candidate_notes = None
                if (
                    isinstance(candidate_notes, dict)
                    and candidate_notes.get("slot_id") == slot.slot_id
                    and _same_task_version(
                        candidate_notes.get("task_version", "1.0.0"), slot.task_version
                    )
                    and candidate_notes.get("attempt_id") == attempt_id
                    and candidate_notes.get("campaign_id", slot.campaign_id)
                    == slot.campaign_id
                    and row["source_kind"] == "live"
                    and not row["is_simulation"]
                    and all(
                        result.get(k) is None or row[k] == result[k]
                        for k in (
                            "evidence_ref",
                            "evidence_hash",
                            "verification_status",
                        )
                    )
                    and conn.execute(
                        "SELECT 1 FROM campaign_slots WHERE run_id=? AND NOT (campaign_id=? AND slot_id=?)",
                        (run_id, slot.campaign_id, slot.slot_id),
                    ).fetchone()
                    is None
                ):
                    notes = candidate_notes
                    ledger_price = _finite_nonnegative_usd(row["cost_usd"])
                    prices = [
                        amount
                        for amount in (cost_usd, ledger_price)
                        if amount is not None
                    ]
                    known_price = max(prices) if prices else None
                    # An owned run and its returned outcome must agree on
                    # reported spend. Keep the larger observed estimate even
                    # when the conflict prevents settling either value.
                    price_conflict = (
                        cost_usd is not None
                        and ledger_price is not None
                        and cost_usd != ledger_price
                    )
                    status_conflict = (
                        result.get("cost_status") is not None
                        and result["cost_status"] != row["cost_status"]
                    )
                    if price_conflict or status_conflict:
                        conn.execute(
                            "UPDATE campaign_slots SET status='ambiguous',run_id=?,estimated_cost_usd=?,"
                            "cost_complete=0,error_message=?,updated_at=? WHERE campaign_id=? AND slot_id=? "
                            "AND attempt_id=? AND status IN ('claimed','running')",
                            (
                                run_id,
                                known_price,
                                "result_cost_conflict",
                                datetime.now(timezone.utc).isoformat(),
                                slot.campaign_id,
                                slot.slot_id,
                                attempt_id,
                            ),
                        )
                        conn.commit()
                        return False, False, known_price
                    cost_complete = bool(
                        cost_complete
                        and row["cost_status"] == "usage_estimate"
                        and ledger_price == cost_usd
                    )
                    cost_usd = known_price

        if (run_id is not None and notes is None) or (require_run and run_id is None):
            conn.execute(
                "UPDATE campaign_slots SET status='ambiguous', cost_complete=0, error_message=?, updated_at=? "
                "WHERE campaign_id=? AND slot_id=? AND attempt_id=? AND status IN ('claimed','running')",
                (
                    "result_link_conflict",
                    datetime.now(timezone.utc).isoformat(),
                    slot.campaign_id,
                    slot.slot_id,
                    attempt_id,
                ),
            )
            conn.commit()
            return False, False, None

        if notes is not None:
            notes.update(
                {
                    "slot_id": slot.slot_id,
                    "campaign_id": slot.campaign_id,
                    "attempt_id": attempt_id,
                    "planned_order": slot.planned_order,
                    "cache_condition": slot.cache_condition,
                    "intended_cache_condition": slot.intended_cache_condition,
                    "observed_cache_condition": observed_cache,
                }
            )
            conn.execute(
                "UPDATE runs SET notes=? WHERE id=? AND manifest_id=?",
                (json.dumps(notes), run_id, slot.campaign_id),
            )
        cur = conn.execute(
            "UPDATE campaign_slots SET status=?,run_id=?,estimated_cost_usd=?,cost_complete=?,updated_at=? "
            "WHERE campaign_id=? AND slot_id=? AND attempt_id=? AND status IN ('claimed','running')",
            (
                status,
                run_id,
                cost_usd,
                int(cost_complete),
                datetime.now(timezone.utc).isoformat(),
                slot.campaign_id,
                slot.slot_id,
                attempt_id,
            ),
        )
        if cur.rowcount != 1:
            conn.rollback()
            return False, False, None
        conn.commit()
        return True, cost_complete, cost_usd
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise


def _reset_slot_outcome(target: CampaignSlot) -> None:
    """Clear mutable outcome fields; they are not part of the signed plan hash."""
    target.status = "scheduled"
    target.execution_status = None
    target.cost_usd = target.cost_status = target.error_message = None
    target.run_id = None
    for attr in (
        "verification_status",
        "input_tokens",
        "output_tokens",
        "thinking_tokens",
        "cache_read_tokens",
        "total_tokens",
        "duration_seconds",
        "num_turns",
        "evidence_ref",
        "evidence_hash",
        "notes",
        "quality_scores",
    ):
        setattr(target, attr, None)
    target.source_kind = "fixture"
    target.evidence_status = "unverified"
    target.is_simulation = 0
    target.observed_cache_condition = "unknown"
    target.exclusion_reasons = []


def _recovered_usage_is_coherent(target: CampaignSlot) -> bool:
    """Reject impossible recorded counters without re-pricing historical usage.

    Historical rows need not have every optional counter. Where all counters
    are known, at least one supported subset/separate accounting schema must
    explain the total. Do not infer a historical rate card from a model name.
    """
    inp, out, cache, think, total = (
        target.input_tokens,
        target.output_tokens,
        target.cache_read_tokens,
        target.thinking_tokens,
        target.total_tokens,
    )
    if any(type(value) is not int or value < 0 for value in (inp, out)):
        return False
    if any(
        value is not None and (type(value) is not int or value < 0)
        for value in (cache, think, total)
    ):
        return False
    if total is None:
        return True
    # Known extras are disjoint or subsets of their containing counters.
    # Unknown optional telemetry might contribute extra to the total.
    possibilities = {0, cache} if cache is not None and cache <= inp else {cache or 0}
    thinking = {0, think} if think is not None and think <= out else {think or 0}
    possible_totals = {inp + out + c + t for c in possibilities for t in thinking}
    if cache is None or think is None:
        return total >= min(possible_totals)
    return total in possible_totals


def _restore_terminal_slot(
    conn: sqlite3.Connection, target: CampaignSlot, row: Dict[str, Any]
) -> None:
    """Restore outcome provenance from a positively owned terminal ledger row only.

    Mutable manifest values are not evidence of an executed live attempt. Never
    reattribute a foreign run, upgrade legacy spend, or change the signed plan.
    """
    _reset_slot_outcome(target)
    status = str(row["status"])
    target.status = target.execution_status = status
    target.cost_usd = _finite_nonnegative_usd(row.get("estimated_cost_usd"))
    target.cost_status = "incomplete" if target.cost_usd is not None else "unavailable"
    target.error_message = row.get("error_message")
    target.source_kind = "unknown"

    run_id = row.get("run_id")
    attempt = row.get("attempt_id")
    plan_values = {
        "campaign_id": target.campaign_id,
        "slot_id": target.slot_id,
        "task_id": target.task_id,
        "arm": target.arm,
        "model": target.model,
        "repetition_index": target.repetition_index,
        "planned_order": target.planned_order,
    }
    run = None
    notes = None
    if (
        status != "ambiguous"
        and isinstance(run_id, int)
        and not isinstance(run_id, bool)
        and run_id > 0
        and isinstance(attempt, str)
        and attempt
        and all(row.get(key) == value for key, value in plan_values.items())
    ):
        linked = conn.execute(
            "SELECT * FROM runs WHERE id=? AND manifest_id=? AND task_id=? AND arm=? "
            "AND model=? AND run_index=? AND execution_status=? AND source_kind='live' AND is_simulation=0 "
            "AND NOT EXISTS (SELECT 1 FROM campaign_slots WHERE run_id=? "
            "AND NOT (campaign_id=? AND slot_id=?))",
            (
                run_id,
                target.campaign_id,
                target.task_id,
                target.arm,
                target.model,
                target.repetition_index,
                status,
                run_id,
                target.campaign_id,
                target.slot_id,
            ),
        ).fetchone()
        if linked is not None:
            try:
                candidate = json.loads(linked["notes"] or "{}")
            except (TypeError, ValueError):
                candidate = None
            expected = {
                "slot_id": target.slot_id,
                "attempt_id": attempt,
                "campaign_id": target.campaign_id,
                "planned_order": target.planned_order,
                "cache_condition": target.cache_condition,
            }
            if (
                isinstance(candidate, dict)
                and _same_task_version(
                    candidate.get("task_version", "1.0.0"), target.task_version
                )
                and all(candidate.get(k) == v for k, v in expected.items())
            ):
                run, notes = linked, candidate

    if run is None or notes is None:
        target.exclusion_reasons.append("campaign_linked_run_missing_or_mismatched")
    else:
        target.run_id = run_id
        target.source_kind = "live"
        target.evidence_status = str(run["evidence_status"] or "unverified")
        for attr in (
            "verification_status",
            "input_tokens",
            "output_tokens",
            "thinking_tokens",
            "cache_read_tokens",
            "total_tokens",
            "duration_seconds",
            "num_turns",
            "evidence_ref",
            "evidence_hash",
            "notes",
        ):
            setattr(target, attr, run[attr])
        target.quality_scores = (
            notes.get("quality_scores")
            if isinstance(notes.get("quality_scores"), dict)
            else None
        )
        observed = notes.get("observed_cache_condition")
        target.observed_cache_condition = (
            observed if isinstance(observed, str) and observed else "unknown"
        )
        try:
            reasons = (
                json.loads(run["exclusion_reasons"])
                if run["exclusion_reasons"] is not None
                else []
            )
        except (TypeError, ValueError):
            reasons = None
        if isinstance(reasons, list) and all(
            isinstance(reason, str) for reason in reasons
        ):
            target.exclusion_reasons = list(reasons)
        else:
            target.exclusion_reasons.append("campaign_linked_run_metadata_invalid")
            target.evidence_status = "unverified"
        if target.evidence_status == "verified" and not (
            isinstance(target.evidence_ref, str)
            and target.evidence_ref
            and isinstance(target.evidence_hash, str)
            and len(target.evidence_hash) == 64
            and all(c in "0123456789abcdefABCDEF" for c in target.evidence_hash)
        ):
            target.evidence_status = "unverified"
            target.exclusion_reasons.append("campaign_linked_run_evidence_missing")
        if target.evidence_status != "verified":
            # Keep the durable ledger untouched, but do not export an
            # unverified evidence pointer as if it could qualify as measured.
            target.evidence_ref = target.evidence_hash = None
            target.exclusion_reasons.append("campaign_linked_run_evidence_unverified")
        if status != "completed" and target.verification_status == "passed":
            target.verification_status = None
            target.exclusion_reasons.append("campaign_linked_run_verification_conflict")
        usage_valid = _recovered_usage_is_coherent(target)
        if not usage_valid and row.get("cost_complete") == 1:
            target.exclusion_reasons.append("campaign_linked_run_usage_invalid")
        # This does not change the durable spend ledger. An inconsistent linked
        # estimate must not become eligible cost telemetry in the manifest.
        if (
            row.get("cost_complete") == 1
            and target.cost_usd is not None
            and run["cost_status"] == "usage_estimate"
            and _finite_nonnegative_usd(run["cost_usd"]) == target.cost_usd
            and usage_valid
            and "campaign_linked_run_metadata_invalid" not in target.exclusion_reasons
            and _has_complete_cost(
                {
                    "cost_usd": target.cost_usd,
                    "cost_status": run["cost_status"],
                    "exclusion_reasons": target.exclusion_reasons,
                    "usage": {
                        "input_tokens": target.input_tokens,
                        "output_tokens": target.output_tokens,
                    },
                },
                status,
            )
        ):
            target.cost_status = "usage_estimate"
    if target.cost_status != "usage_estimate":
        reason = (
            "cost_incomplete" if target.cost_usd is not None else "cost_unavailable"
        )
        if reason not in target.exclusion_reasons:
            target.exclusion_reasons.append(reason)


def _accepts_kwarg(fn: Callable, name: str) -> bool:
    """Return True if ``fn`` accepts keyword argument ``name`` or ``**kwargs``."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD or param.name == name:
            return True
    return False


def execute_campaign_batch(
    manifest: CampaignManifest,
    db_path: Optional[Path] = None,
    dry_run: bool = False,
    cli_cmd: str = "agy",
    timeout_seconds: int = 180,
    run_callable: Optional[Callable] = None,
    max_workers: int = 1,
    budget_usd: Optional[float] = None,
    slot_cap_usd: float = 0.50,
    suspend_on_missing_telemetry: bool = False,
    workers: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Execute a campaign and return outcomes in stable planned order.

    - Verifies ``manifest.verify_integrity()`` before any slot is touched; raises
      ``ValueError`` on a tampered or unsigned manifest (Finding 4).
    - Iterates slots in ascending ``slot.planned_order`` when ``max_workers == 1``.
      When ``max_workers > 1``, groups slots into ordered chains by
      ``(model, task_id)`` so slots in the same chain execute strictly in
      ascending ``planned_order`` (preserving REP-01 randomized arm ordering and
      REP-09 ``cache_condition`` stratification) while disjoint chains execute
      concurrently up to ``max_workers``.
    - ``dry_run=True`` makes zero provider/subprocess calls and returns the exact
      ordered execution plan.
    - ``dry_run=False`` invokes ``run_callable`` (default
      ``runner.run_benchmark_live``) per slot with ``task_id``, ``arm``,
      ``run_index=slot.repetition_index``, ``model=slot.model``, ``db_path``,
      ``cli_cmd`` and ``timeout_seconds``. ``manifest_id`` and ``planned_order``
      are recorded into every slot outcome, and failed/timed-out attempts are
      never dropped (REP-02).
    - Opens a single persistent SQLite connection via ``ledger.get_connection``
      for bookkeeping on the coordinator thread and closes it in a ``finally``
      block.
    - Spend guards limit coordinator scheduling using estimates and reservations;
      they do not guarantee a provider-side billing cap. Already dispatched
      work may finish after a missing-telemetry stop. Legacy terminal slots
      without recorded completeness remain uncertain until reviewed.

    Returns a dict with the execution plan, per-slot outcomes, aggregate status
    counts, and (for live runs) the updated manifest copy.
    """
    if workers is not None:
        max_workers = workers
    if max_workers < 1:
        raise ValueError("max_workers must be >= 1")
    _validate_spend_limits(budget_usd, slot_cap_usd)
    if (
        not dry_run
        and run_callable is not None
        and db_path is None
        and (budget_usd is not None or suspend_on_missing_telemetry)
    ):
        raise ValueError("db_path is required for spend guards with an injected runner")

    if not manifest.manifest_hash or not manifest.verify_integrity():
        raise ValueError(
            "Campaign manifest integrity verification failed: manifest_hash is missing "
            "or does not match the computed plan hash. Refusing to execute a tampered manifest."
        )

    ordered_slots = sorted(manifest.slots, key=lambda s: s.planned_order)
    execution_plan: List[Dict[str, Any]] = [
        {
            "slot_id": s.slot_id,
            "planned_order": s.planned_order,
            "task_id": s.task_id,
            "task_version": s.task_version,
            "arm": s.arm,
            "model": s.model,
            "cache_condition": s.cache_condition,
        }
        for s in ordered_slots
    ]

    if dry_run:
        return {
            "manifest_id": manifest.campaign_id,
            "manifest_hash": manifest.manifest_hash,
            "dry_run": True,
            "total_slots": len(ordered_slots),
            "execution_plan": execution_plan,
        }

    # Validate before opening a ledger, reserving spend or calling a provider.
    for task_id, planned in sorted(
        {(s.task_id, s.task_version) for s in ordered_slots}
    ):
        installed = runner.benchmark_version(task_id)
        if not _same_task_version(planned, installed):
            raise ValueError(
                f"{task_id} task version mismatch: planned {planned}, installed {installed}. "
                "Replan with the installed revision or use the original checkout."
            )

    runner_fn = run_callable if run_callable is not None else runner.run_benchmark_live
    executed_manifest = copy.deepcopy(manifest)
    slots_by_id = {s.slot_id: s for s in executed_manifest.slots}

    def _invoke_slot(
        slot: CampaignSlot,
        attempt_id: Optional[str] = None,
    ) -> Tuple[str, Optional[Dict[str, Any]], Optional[str]]:
        """Run one slot. The coordinator owns manifest and bookkeeping updates."""
        call_kwargs: Dict[str, Any] = {
            "task_id": slot.task_id,
            "arm": slot.arm,
            "run_index": slot.repetition_index,
            "model": slot.model,
            "db_path": db_path,
            "cli_cmd": cli_cmd,
            "timeout_seconds": timeout_seconds,
        }
        # Arms with a dedicated routing contract dispatch through `mode` so the
        # runner builds that arm's prompt instead of the generic ICM contract.
        routing_mode = ARM_ROUTING_MODES.get(slot.arm)
        if routing_mode is not None:
            call_kwargs["mode"] = routing_mode
        if attempt_id is not None:
            if run_callable is None or _accepts_kwarg(runner_fn, "manifest_id"):
                call_kwargs["manifest_id"] = manifest.campaign_id
            if run_callable is None or _accepts_kwarg(runner_fn, "slot_id"):
                call_kwargs["slot_id"] = slot.slot_id
            if run_callable is None or _accepts_kwarg(runner_fn, "attempt_id"):
                call_kwargs["attempt_id"] = attempt_id
        try:
            res = runner_fn(**call_kwargs)
            return ("ok", res, None)
        except subprocess.TimeoutExpired as exc:
            return ("timed_out", None, f"Timed out after {timeout_seconds}s: {exc}")
        except Exception as exc:  # REP-02: failed attempts are retained, never dropped.
            return ("failed", None, f"{type(exc).__name__}: {exc}")

    def _record_slot_outcome(
        slot: CampaignSlot,
        kind: str,
        res: Optional[Dict[str, Any]],
        err_msg: Optional[str],
        link_conn: Optional[sqlite3.Connection],
        attempt_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Apply a completed slot result to the manifest and link it on the coordinator thread."""
        outcome: Dict[str, Any] = {
            "slot_id": slot.slot_id,
            "planned_order": slot.planned_order,
            "manifest_id": manifest.campaign_id,
            "task_id": slot.task_id,
            "arm": slot.arm,
            "model": slot.model,
            "cache_condition": slot.cache_condition,
            "repetition_index": slot.repetition_index,
            "attempt_id": attempt_id,
        }
        target_slot = slots_by_id[slot.slot_id]

        def _bookkeeping_conflict() -> Dict[str, Any]:
            outcome.update(
                {
                    "execution_status": "ambiguous",
                    "verification_status": None,
                    "run_id": None,
                    "cost_usd": None,
                    "cost_status": "unavailable",
                    "cost_complete": False,
                    "error_message": "campaign_bookkeeping_conflict",
                    "result": None,
                    "bookkeeping_conflict": True,
                }
            )
            target_slot.status = target_slot.execution_status = "ambiguous"
            target_slot.verification_status = None
            target_slot.run_id = target_slot.cost_usd = None
            target_slot.cost_status = "unavailable"
            target_slot.source_kind = "unknown"
            target_slot.error_message = "campaign_bookkeeping_conflict"
            return outcome

        if kind == "ok" and res is not None:
            exec_status = str(res.get("execution_status") or "completed")
            if exec_status not in _TERMINAL_SLOT_STATUSES:
                exec_status = "ambiguous"
            price = _finite_nonnegative_usd(res.get("cost_usd"))
            complete = _has_complete_cost(
                res, exec_status, gemini_cli=runner._is_gemini_cli(cli_cmd)
            )
            if link_conn is not None and attempt_id is not None:
                try:
                    finalized, complete, price = _finalize_linked_attempt(
                        link_conn,
                        slot,
                        attempt_id,
                        exec_status,
                        res.get("run_id"),
                        price,
                        complete,
                        res,
                        str(res.get("observed_cache_condition") or "unknown"),
                        require_run=run_callable is None,
                    )
                except sqlite3.Error:
                    finalized = False
                if not finalized:
                    return _bookkeeping_conflict()
            cost_status = (
                "usage_estimate"
                if complete
                else "incomplete"
                if price is not None or res.get("cost_status") == "incomplete"
                else "unavailable"
            )
            outcome.update(
                {
                    "execution_status": exec_status,
                    "verification_status": res.get("verification_status"),
                    "run_id": res.get("run_id"),
                    "cost_usd": price,
                    "cost_status": cost_status,
                    "cost_complete": complete,
                    "evidence_ref": res.get("evidence_ref"),
                    "evidence_hash": res.get("evidence_hash"),
                    "error_message": None,
                    "result": res,
                }
            )
            target_slot.status = exec_status
            target_slot.execution_status = exec_status
            target_slot.verification_status = res.get("verification_status")
            target_slot.run_id = res.get("run_id")
            target_slot.cost_usd = price
            target_slot.cost_status = cost_status
            target_slot.source_kind = "live"
            if res.get("observed_cache_condition"):
                target_slot.observed_cache_condition = str(
                    res["observed_cache_condition"]
                )
            target_slot.evidence_ref = res.get("evidence_ref")
            target_slot.evidence_hash = res.get("evidence_hash")
            usage = res.get("usage")
            if isinstance(usage, dict):
                target_slot.input_tokens = usage.get("input_tokens")
                target_slot.output_tokens = usage.get("output_tokens")
                target_slot.thinking_tokens = usage.get("thinking_tokens")
                target_slot.cache_read_tokens = usage.get("cache_read_tokens")
                target_slot.total_tokens = usage.get("total_tokens")

        elif kind == "timed_out":
            outcome.update(
                {
                    "execution_status": "timed_out",
                    "verification_status": None,
                    "run_id": None,
                    "cost_usd": None,
                    "cost_status": None,
                    "cost_complete": False,
                    "error_message": err_msg,
                    "result": None,
                }
            )
            target_slot.status = "timed_out"
            target_slot.execution_status = "timed_out"
            target_slot.error_message = err_msg
            if link_conn is not None and attempt_id is not None:
                try:
                    finalized = finalize_campaign_slot(
                        link_conn,
                        manifest.campaign_id,
                        slot.slot_id,
                        attempt_id,
                        status="timed_out",
                        error_message=err_msg,
                    )
                except sqlite3.Error:
                    finalized = False
                if not finalized:
                    return _bookkeeping_conflict()
        else:
            outcome.update(
                {
                    "execution_status": "failed",
                    "verification_status": None,
                    "run_id": None,
                    "cost_usd": None,
                    "cost_status": None,
                    "cost_complete": False,
                    "error_message": err_msg,
                    "result": None,
                }
            )
            target_slot.status = "failed"
            target_slot.execution_status = "failed"
            target_slot.error_message = err_msg
            if link_conn is not None and attempt_id is not None:
                try:
                    finalized = finalize_campaign_slot(
                        link_conn,
                        manifest.campaign_id,
                        slot.slot_id,
                        attempt_id,
                        status="failed",
                        error_message=err_msg,
                    )
                except sqlite3.Error:
                    finalized = False
                if not finalized:
                    return _bookkeeping_conflict()

        return outcome

    skipped_count = 0
    halted_reason: Optional[str] = None
    link_db = (
        db_path
        if db_path is not None
        else (ledger.DEFAULT_DB_PATH if run_callable is None else None)
    )
    link_conn: Optional[sqlite3.Connection] = None
    lock_pid: Optional[int] = None
    slot_rows: Dict[str, Dict[str, Any]] = {}

    if link_db is not None and ordered_slots:
        try:
            link_conn = ledger.get_connection(link_db)
        except sqlite3.Error:
            if budget_usd is not None or suspend_on_missing_telemetry:
                raise
            link_conn = None
        if link_conn is not None:
            try:
                lock_pid = acquire_campaign_lock(
                    link_conn, manifest.campaign_id, plan_hash=manifest.manifest_hash
                )
                slot_rows = sync_campaign_slots(link_conn, manifest, slot_cap_usd)
                # Reconcile all outcomes before scheduling (which may stop
                # before reaching a later completed slot). The original signed
                # plan's mutable outcome fields are not authoritative.
                has_pending = any(
                    row["status"] == "pending" for row in slot_rows.values()
                )
                for slot in ordered_slots:
                    recorded = slot_rows.get(slot.slot_id)
                    target = slots_by_id[slot.slot_id]
                    if (
                        recorded is not None
                        and recorded["status"] in _TERMINAL_SLOT_STATUSES
                    ):
                        _restore_terminal_slot(link_conn, target, recorded)
                        # A prior terminal may claim it settled its reservation even
                        # though its owned receipt cannot support that classification.
                        # Stop before dispatch, regardless of budget or plan order;
                        # don't rewrite old spend. Injected offline runners can return
                        # a complete outcome with no linked run, unlike the live path.
                        if (
                            has_pending
                            and recorded.get("cost_complete") == 1
                            and target.cost_status != "usage_estimate"
                            and (
                                run_callable is None
                                or recorded.get("run_id") is not None
                            )
                        ):
                            halted_reason = "bookkeeping_conflict"
                    else:
                        _reset_slot_outcome(target)
                        if recorded is not None and recorded["status"] != "pending":
                            target.status = target.execution_status = str(
                                recorded["status"]
                            )
                            target.source_kind = "unknown"
                            target.cost_usd = _finite_nonnegative_usd(
                                recorded.get("estimated_cost_usd")
                            )
                            target.cost_status = (
                                "incomplete"
                                if target.cost_usd is not None
                                else "unavailable"
                            )
                            target.error_message = recorded.get("error_message")
            except Exception:
                if lock_pid is not None:
                    release_campaign_lock(link_conn, manifest.campaign_id, lock_pid)
                link_conn.close()
                raise

    def _try_claim_slot(slot: CampaignSlot) -> Tuple[bool, Optional[str]]:
        nonlocal skipped_count, halted_reason
        if halted_reason is not None:
            return False, None
        if link_conn is None:
            return True, None
        attempt_id = f"{manifest.campaign_id}:{slot.slot_id}:{uuid.uuid4().hex[:8]}"
        claimed, claim_reason = claim_campaign_slot(
            link_conn,
            manifest.campaign_id,
            slot.slot_id,
            attempt_id,
            budget_usd=budget_usd,
            slot_cap_usd=slot_cap_usd,
            suspend_on_missing_telemetry=suspend_on_missing_telemetry,
        )
        if claimed:
            return True, attempt_id
        if claim_reason in (
            "budget_ceiling_reached",
            "missing_telemetry",
            "bookkeeping_conflict",
        ):
            halted_reason = claim_reason
            return False, None
        skipped_count += 1
        return False, None

    outcomes_by_id: Dict[str, Dict[str, Any]] = {}
    try:
        if max_workers == 1 or len(ordered_slots) <= 1:
            for slot in ordered_slots:
                ok, attempt_id = _try_claim_slot(slot)
                if not ok:
                    if halted_reason is not None:
                        break
                    continue
                kind, res, err_msg = _invoke_slot(slot, attempt_id)
                outcome = _record_slot_outcome(
                    slot, kind, res, err_msg, link_conn, attempt_id=attempt_id
                )
                outcomes_by_id[slot.slot_id] = outcome
                if outcome.get("bookkeeping_conflict"):
                    halted_reason = "bookkeeping_conflict"
                    break
                if suspend_on_missing_telemetry and not outcome["cost_complete"]:
                    halted_reason = "missing_telemetry"
                    break
        else:
            chains: Dict[Tuple[str, str], deque] = {}
            for slot in ordered_slots:
                chain_key = (slot.model, slot.task_id)
                if chain_key not in chains:
                    chains[chain_key] = deque()
                chains[chain_key].append(slot)
            ready_chains = deque(
                sorted(chains.keys(), key=lambda ck: chains[ck][0].planned_order)
            )

            worker_count = min(max_workers, len(chains))
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                pending: Dict[
                    Future, Tuple[Tuple[str, str], CampaignSlot, Optional[str]]
                ] = {}

                def _fill_pool() -> None:
                    while (
                        len(pending) < worker_count
                        and ready_chains
                        and halted_reason is None
                    ):
                        ck = ready_chains.popleft()
                        q = chains[ck]
                        while q and halted_reason is None:
                            candidate = q.popleft()
                            ok, att_id = _try_claim_slot(candidate)
                            if ok:
                                pending[
                                    executor.submit(_invoke_slot, candidate, att_id)
                                ] = (ck, candidate, att_id)
                                break
                            if halted_reason is not None:
                                break

                _fill_pool()
                while pending:
                    done, _ = wait(pending.keys(), return_when=FIRST_COMPLETED)
                    for fut in done:
                        chain_key, slot, att_id = pending.pop(fut)
                        kind, res, err_msg = fut.result()
                        outcome = _record_slot_outcome(
                            slot, kind, res, err_msg, link_conn, attempt_id=att_id
                        )
                        outcomes_by_id[slot.slot_id] = outcome
                        if outcome.get("bookkeeping_conflict"):
                            halted_reason = "bookkeeping_conflict"
                        if (
                            suspend_on_missing_telemetry
                            and not outcome["cost_complete"]
                            and halted_reason is None
                        ):
                            halted_reason = "missing_telemetry"
                        if chains[chain_key] and halted_reason is None:
                            ready_chains.append(chain_key)
                    _fill_pool()
    finally:
        if link_conn is not None:
            try:
                if lock_pid is not None:
                    release_campaign_lock(link_conn, manifest.campaign_id, lock_pid)
                link_conn.close()
            except sqlite3.Error:
                pass

    results: List[Dict[str, Any]] = [
        outcomes_by_id[s.slot_id] for s in ordered_slots if s.slot_id in outcomes_by_id
    ]
    status_counts: Dict[str, int] = {}
    for outcome in results:
        st = outcome["execution_status"]
        status_counts[st] = status_counts.get(st, 0) + 1

    return {
        "manifest_id": manifest.campaign_id,
        "manifest_hash": manifest.manifest_hash,
        "dry_run": False,
        "total_slots": len(ordered_slots),
        "executed_count": len(results),
        "skipped_count": skipped_count,
        "halted_reason": halted_reason,
        "status_counts": status_counts,
        "execution_plan": execution_plan,
        "results": results,
        "manifest": executed_manifest,
    }


# ---------------------------------------------------------------------------
# Campaign Report Generator (REP-02 to REP-10)
# ---------------------------------------------------------------------------


def _slot_has_valid_cost(slot: CampaignSlot) -> bool:
    """Determine if an executed slot has complete, usable token and cost data (Finding 3)."""
    if slot.status not in ("completed", "failed", "timed_out", "interrupted"):
        return False
    if slot.input_tokens is None or slot.output_tokens is None:
        return False
    if slot.cost_status in ("unavailable", "incomplete", "unknown"):
        return False
    if slot.cost_usd is None:
        return False
    if not isinstance(slot.exclusion_reasons, (tuple, list)) or any(
        not isinstance(r, str) or r in ledger.COST_EXCLUSION_REASONS
        for r in slot.exclusion_reasons
    ):
        return False
    return True


def _evaluate_slot_eligibility(
    slot: CampaignSlot,
    capture_policy: str = "approved",
    provenance: Optional[Dict[str, Any]] = None,
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Evaluate slot through shared ledger eligibility rules (Finding 1)."""
    run_dict = slot.to_ledger_run()
    return ledger.evaluate_run_eligibility(
        run_dict,
        capture_policy=capture_policy,
        provenance=provenance,
        evidence_cache=evidence_cache,
    )


def _precompute_slot_empirical_map(
    slots: List[CampaignSlot],
    capture_policy: str = "approved",
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
    snapshot: Optional["ledger.LedgerSnapshot"] = None,
) -> Dict[int, bool]:
    """Precompute empirical-measured eligibility once per slot without repeated disk hashing."""
    policy_norm = (capture_policy or "approved").lower()
    use_snapshot = snapshot is not None and snapshot.capture_policy == policy_norm
    if evidence_cache is None:
        evidence_cache = {}
    result: Dict[int, bool] = {}

    for slot in slots:
        sid = id(slot)
        if sid in result:
            continue
        if slot.is_simulation or slot.source_kind != "live":
            result[sid] = False
            continue

        prov = None
        if use_snapshot and slot.run_id is not None:
            raw_run = snapshot.get_run_by_id(slot.run_id)
            if (
                raw_run is not None
                and str(raw_run.get("source_kind", "unknown")).lower()
                == str(slot.source_kind or "fixture").lower()
                and str(raw_run.get("evidence_status", "unverified")).lower()
                == str(
                    slot.evidence_status
                    or ("verified" if slot.status == "completed" else "unverified")
                ).lower()
                and bool(raw_run.get("is_simulation", 0)) == bool(slot.is_simulation)
                and raw_run.get("evidence_ref") == slot.evidence_ref
                and raw_run.get("evidence_hash") == slot.evidence_hash
            ):
                prov = snapshot.get_provenance_by_run_id(slot.run_id)

        elig = _evaluate_slot_eligibility(
            slot,
            capture_policy=capture_policy,
            provenance=prov,
            evidence_cache=evidence_cache,
        )
        result[sid] = bool(
            elig.get("is_measurement_eligible") and elig.get("category") == "measured"
        )

    return result


def _is_slot_empirical_measured(
    slot: CampaignSlot,
    capture_policy: str = "approved",
    empirical_cache: Optional[Dict[int, bool]] = None,
) -> bool:
    """Determine if a slot qualifies as an empirical measured run under shared ledger rules (Finding 1)."""
    if empirical_cache is not None:
        cached = empirical_cache.get(id(slot))
        if cached is not None:
            return cached
    if slot.is_simulation or slot.source_kind != "live":
        return False
    elig = _evaluate_slot_eligibility(slot, capture_policy=capture_policy)
    return bool(
        elig.get("is_measurement_eligible") and elig.get("category") == "measured"
    )


def _is_slot_cost_eligible(slot: CampaignSlot) -> bool:
    """Determine if a completed slot qualifies for cost and token measurement."""
    if slot.status != "completed":
        return False
    return _slot_has_valid_cost(slot)


def _compute_arm_metrics(
    arm_slots: List[CampaignSlot],
    empirical_only: bool = False,
    capture_policy: str = "approved",
    empirical_cache: Optional[Dict[int, bool]] = None,
) -> Dict[str, Any]:
    """Compute decoupled correctness and cost metrics for a single arm (REP-03, REP-06, REP-07, Findings 1, 2 & 3)."""
    n_scheduled = len(arm_slots)
    if n_scheduled == 0:
        return {
            "n_scheduled": 0,
            "n_executed": 0,
            "executed_attempts_count": 0,
            "sample_count": 0,
            "passed_count": 0,
            "failed_count": 0,
            "evaluator_error_count": 0,
            "attempt_success_rate": None,
            "verified_success_rate": None,
            "evaluated_success_rate": None,
            "evaluation_coverage": 0.0,
            "cost_eligible_sample_count": 0,
            "cost_excluded_sample_count": 0,
            "cost_exclusion_reasons": [],
            "mean_cost_usd": None,
            "min_cost_usd": None,
            "max_cost_usd": None,
            "mean_input_tokens": None,
            "mean_output_tokens": None,
            "mean_cache_read_tokens": None,
            "mean_total_tokens": None,
            "mean_duration_seconds": None,
            "mean_num_turns": None,
            "cost_per_success": None,
            "cost_per_success_type": "undefined",
            "cost_per_success_reason": "no_attempts",
            "has_missing_spend": False,
            "missing_cost_sample_count": 0,
        }

    executed_slots = [
        s
        for s in arm_slots
        if s.status in ("completed", "failed", "timed_out", "interrupted")
    ]
    n_executed = len(executed_slots)

    # 1. Correctness evaluation (decoupled from cost telemetry - REP-07, Finding 2)
    evaluated_slots = [
        s
        for s in arm_slots
        if s.verification_status in ("passed", "failed", "evaluator_error")
    ]
    passed_slots = [s for s in evaluated_slots if s.verification_status == "passed"]
    failed_slots = [
        s
        for s in evaluated_slots
        if s.verification_status in ("failed", "evaluator_error")
    ]
    evaluator_error_slots = [
        s for s in evaluated_slots if s.verification_status == "evaluator_error"
    ]

    attempt_success_rate = (len(passed_slots) / n_executed) if n_executed > 0 else None
    # Verified success rate divides by executed attempts per REP-02/Finding 2
    verified_success_rate = attempt_success_rate
    evaluated_success_rate = (
        (len(passed_slots) / len(evaluated_slots)) if evaluated_slots else None
    )
    evaluation_coverage = (len(evaluated_slots) / n_executed) if n_executed > 0 else 0.0

    # 2. Cost completeness & eligibility (REP-07, Finding 1)
    if empirical_only:
        if empirical_cache is None:
            empirical_cache = _precompute_slot_empirical_map(
                arm_slots, capture_policy=capture_policy
            )
        cost_eligible_slots = [
            s for s in arm_slots if _is_slot_cost_eligible(s) and empirical_cache[id(s)]
        ]
        cost_excluded_slots = [
            s
            for s in arm_slots
            if not (_is_slot_cost_eligible(s) and empirical_cache[id(s)])
        ]
    else:
        cost_eligible_slots = [s for s in arm_slots if _is_slot_cost_eligible(s)]
        cost_excluded_slots = [s for s in arm_slots if not _is_slot_cost_eligible(s)]

    cost_exclusion_reasons = []
    for s in cost_excluded_slots:
        if s.status != "completed":
            cost_exclusion_reasons.append(f"status_{s.status}")
        elif empirical_only and not empirical_cache[id(s)]:
            cost_exclusion_reasons.append("mixed_population_fixture_excluded")
        elif s.input_tokens is None or s.output_tokens is None:
            cost_exclusion_reasons.append("missing_usage_telemetry")
        elif s.cost_status in ("unavailable", "incomplete", "unknown"):
            cost_exclusion_reasons.append(f"cost_{s.cost_status}")
        elif s.cost_usd is None:
            cost_exclusion_reasons.append("missing_cost_calculation")
        for r in s.exclusion_reasons:
            if r not in cost_exclusion_reasons:
                cost_exclusion_reasons.append(r)

    # Token & cost aggregations on eligible completed runs
    valid_costs = [s.cost_usd for s in cost_eligible_slots if s.cost_usd is not None]
    valid_inputs = [
        s.input_tokens for s in cost_eligible_slots if s.input_tokens is not None
    ]
    valid_outputs = [
        s.output_tokens for s in cost_eligible_slots if s.output_tokens is not None
    ]
    valid_caches = [
        s.cache_read_tokens
        for s in cost_eligible_slots
        if s.cache_read_tokens is not None
    ]
    valid_totals = [
        s.total_tokens for s in cost_eligible_slots if s.total_tokens is not None
    ]
    valid_durations = [
        s.duration_seconds
        for s in cost_eligible_slots
        if s.duration_seconds is not None
    ]
    valid_turns = [s.num_turns for s in cost_eligible_slots if s.num_turns is not None]

    mean_cost = (sum(valid_costs) / len(valid_costs)) if valid_costs else None
    min_cost = min(valid_costs) if valid_costs else None
    max_cost = max(valid_costs) if valid_costs else None

    # 3. Cost per success (Findings 2 & 3):
    # Include all known failure/timeout spend across executed attempts, and disclose missing spend
    if empirical_only:
        executed_with_cost = [
            s
            for s in executed_slots
            if _slot_has_valid_cost(s) and empirical_cache[id(s)]
        ]
        executed_missing_cost = [
            s
            for s in executed_slots
            if not (_slot_has_valid_cost(s) and empirical_cache[id(s)])
        ]
        cost_eligible_passed = [
            s
            for s in passed_slots
            if _is_slot_cost_eligible(s) and empirical_cache[id(s)]
        ]
    else:
        executed_with_cost = [s for s in executed_slots if _slot_has_valid_cost(s)]
        executed_missing_cost = [
            s for s in executed_slots if not _slot_has_valid_cost(s)
        ]
        cost_eligible_passed = [s for s in passed_slots if _is_slot_cost_eligible(s)]
    has_missing_spend = len(executed_missing_cost) > 0
    missing_cost_sample_count = len(executed_missing_cost)

    total_arm_spend = sum(
        s.cost_usd for s in executed_with_cost if s.cost_usd is not None
    )

    if len(passed_slots) == 0:
        cost_per_success = None
        cost_per_success_type = "undefined"
        cost_per_success_reason = "no_successful_runs"
    elif len(cost_eligible_passed) == 0:
        cost_per_success = None
        cost_per_success_type = "undefined"
        cost_per_success_reason = "missing_cost_data"
    else:
        cost_per_success = total_arm_spend / len(cost_eligible_passed)
        if has_missing_spend:
            cost_per_success_type = "partial_observed"
            cost_per_success_reason = "partial_cost_coverage"
        else:
            cost_per_success_type = "complete"
            cost_per_success_reason = None

    return {
        "n_scheduled": n_scheduled,
        "n_executed": n_executed,
        "executed_attempts_count": n_executed,
        "sample_count": n_executed,
        "passed_count": len(passed_slots),
        "failed_count": len(failed_slots),
        "evaluator_error_count": len(evaluator_error_slots),
        "attempt_success_rate": attempt_success_rate,
        "verified_success_rate": verified_success_rate,
        "evaluated_success_rate": evaluated_success_rate,
        "evaluation_coverage": evaluation_coverage,
        "cost_eligible_sample_count": len(cost_eligible_slots),
        "cost_excluded_sample_count": len(cost_excluded_slots),
        "cost_exclusion_reasons": sorted(list(set(cost_exclusion_reasons))),
        "mean_cost_usd": mean_cost,
        "min_cost_usd": min_cost,
        "max_cost_usd": max_cost,
        "mean_input_tokens": (sum(valid_inputs) / len(valid_inputs))
        if valid_inputs
        else None,
        "mean_output_tokens": (sum(valid_outputs) / len(valid_outputs))
        if valid_outputs
        else None,
        "mean_cache_read_tokens": (sum(valid_caches) / len(valid_caches))
        if valid_caches
        else None,
        "mean_total_tokens": (sum(valid_totals) / len(valid_totals))
        if valid_totals
        else None,
        "mean_duration_seconds": (sum(valid_durations) / len(valid_durations))
        if valid_durations
        else None,
        "mean_num_turns": (sum(valid_turns) / len(valid_turns))
        if valid_turns
        else None,
        "cost_per_success": cost_per_success,
        "cost_per_success_type": cost_per_success_type,
        "cost_per_success_reason": cost_per_success_reason,
        "has_missing_spend": has_missing_spend,
        "missing_cost_sample_count": missing_cost_sample_count,
    }


def _compute_savings_and_pairs(
    slots: List[CampaignSlot],
    arms_summary: Dict[str, Any],
    empirical_only: bool = False,
    capture_policy: str = "approved",
    empirical_cache: Optional[Dict[int, bool]] = None,
) -> Dict[str, Any]:
    """
    Compute savings, paired differences, and handle edge cases across all evaluated arms:
    - REP-05: Zero baseline cost -> savings percentage undefined (None), absolute numbers reported.
    - REP-08: Missing member in pair -> excluded from paired differences; missing-pair count reported.
    - Supports multi-arm comparisons (Arm A vs Arm B, Arm A vs Arm C).
    - Finding 1: When empirical_only is True, fixtures/simulations in mixed populations cannot enter empirical paired differences.
    """
    if empirical_only and empirical_cache is None:
        empirical_cache = _precompute_slot_empirical_map(
            slots, capture_policy=capture_policy
        )
    comparison_arms = [k for k in arms_summary.keys() if k != "baseline"]
    primary_gov_arm = (
        "icm"
        if "icm" in comparison_arms
        else (
            "delegation"
            if "delegation" in comparison_arms
            else (comparison_arms[0] if comparison_arms else None)
        )
    )

    savings_by_arm: Dict[str, Any] = {}
    paired_by_arm: Dict[str, Any] = {}

    if "baseline" in arms_summary and comparison_arms:
        b_summary = arms_summary["baseline"]
        base_mean = b_summary.get("mean_cost_usd")

        for gov_arm in comparison_arms:
            g_summary = arms_summary[gov_arm]
            gov_mean = g_summary.get("mean_cost_usd")
            s_out = None

            if base_mean is not None and gov_mean is not None:
                abs_diff = base_mean - gov_mean

                # REP-05: Zero baseline cost
                if base_mean == 0.0:
                    pct_savings = None
                    pct_reason = "zero_baseline_cost"
                elif base_mean > 0.0:
                    pct_savings = (abs_diff / base_mean) * 100.0
                    pct_reason = None
                else:
                    pct_savings = None
                    pct_reason = "negative_baseline_cost"

                token_diff = (
                    (b_summary["mean_total_tokens"] - g_summary["mean_total_tokens"])
                    if (
                        b_summary.get("mean_total_tokens") is not None
                        and g_summary.get("mean_total_tokens") is not None
                    )
                    else None
                )

                s_out = {
                    "governed_arm": gov_arm,
                    "absolute_savings_usd": abs_diff,
                    "savings_percentage": pct_savings,
                    "savings_percentage_reason": pct_reason,
                    "total_tokens_saved": token_diff,
                    "baseline_mean_cost_usd": base_mean,
                    "governed_mean_cost_usd": gov_mean,
                }
            savings_by_arm[gov_arm] = s_out

            # Paired differences analysis (REP-08)
            pair_groups: Dict[Tuple[str, int, str, str], Dict[str, CampaignSlot]] = {}
            for s in slots:
                if s.arm in ("baseline", gov_arm):
                    pkey = (
                        s.task_id,
                        s.repetition_index,
                        s.cache_condition,
                        s.task_version,
                    )
                    if pkey not in pair_groups:
                        pair_groups[pkey] = {}
                    pair_groups[pkey][s.arm] = s

            total_pairs = len(pair_groups)
            complete_pairs = []
            incomplete_count = 0

            for pkey, arm_map in pair_groups.items():
                b_s = arm_map.get("baseline")
                g_s = arm_map.get(gov_arm)

                b_cost_ok = (
                    b_s is not None
                    and _is_slot_cost_eligible(b_s)
                    and (not empirical_only or empirical_cache[id(b_s)])
                )
                g_cost_ok = (
                    g_s is not None
                    and _is_slot_cost_eligible(g_s)
                    and (not empirical_only or empirical_cache[id(g_s)])
                )

                if (
                    b_cost_ok
                    and g_cost_ok
                    and b_s is not None
                    and g_s is not None
                    and b_s.cost_usd is not None
                    and g_s.cost_usd is not None
                ):
                    diff = b_s.cost_usd - g_s.cost_usd
                    complete_pairs.append(
                        {
                            "task_id": pkey[0],
                            "repetition_index": pkey[1],
                            "cache_condition": pkey[2],
                            "task_version": pkey[3],
                            "baseline_cost_usd": b_s.cost_usd,
                            "governed_cost_usd": g_s.cost_usd,
                            "cost_difference_usd": diff,
                        }
                    )
                else:
                    incomplete_count += 1

            mean_paired = (
                (
                    sum(p["cost_difference_usd"] for p in complete_pairs)
                    / len(complete_pairs)
                )
                if complete_pairs
                else None
            )

            paired_by_arm[gov_arm] = {
                "governed_arm": gov_arm,
                "total_planned_pairs": total_pairs,
                "complete_pairs_count": len(complete_pairs),
                "missing_or_incomplete_pairs_count": incomplete_count,
                "mean_paired_cost_difference_usd": mean_paired,
                "paired_cost_differences": complete_pairs,
            }

    primary_savings = (
        copy.deepcopy(savings_by_arm.get(primary_gov_arm))
        if primary_gov_arm and savings_by_arm.get(primary_gov_arm)
        else None
    )
    if primary_savings:
        primary_savings["by_arm"] = savings_by_arm

    primary_paired = (
        copy.deepcopy(paired_by_arm.get(primary_gov_arm))
        if primary_gov_arm and paired_by_arm.get(primary_gov_arm)
        else {
            "total_planned_pairs": 0,
            "complete_pairs_count": 0,
            "missing_or_incomplete_pairs_count": 0,
            "mean_paired_cost_difference_usd": None,
            "paired_cost_differences": [],
        }
    )
    primary_paired["by_arm"] = paired_by_arm

    return {"savings": primary_savings, "paired_differences": primary_paired}


def _compute_single_stratum_summary(
    stratum_slots: List[CampaignSlot],
    arms: List[str],
    capture_policy: str = "approved",
    empirical_cache: Optional[Dict[int, bool]] = None,
) -> Dict[str, Any]:
    """Compute metrics for a homogenous stratum of slots."""
    if empirical_cache is None:
        empirical_cache = _precompute_slot_empirical_map(
            stratum_slots, capture_policy=capture_policy
        )
    total_scheduled = len(stratum_slots)
    completed_slots = [s for s in stratum_slots if s.status == "completed"]
    failed_slots = [s for s in stratum_slots if s.status == "failed"]
    timed_out_slots = [s for s in stratum_slots if s.status == "timed_out"]
    unexecuted_slots = [s for s in stratum_slots if s.status == "unexecuted"]
    interrupted_slots = [s for s in stratum_slots if s.status == "interrupted"]

    total_executed = (
        len(completed_slots)
        + len(failed_slots)
        + len(timed_out_slots)
        + len(interrupted_slots)
    )

    # Finding 1: Empirical measurement eligibility via shared ledger rules
    empirical_measured_slots = [s for s in stratum_slots if empirical_cache[id(s)]]
    has_measured_data = len(empirical_measured_slots) > 0
    is_demo_report = (not has_measured_data) and (
        total_executed > 0 or any(s.cost_usd is not None for s in stratum_slots)
    )

    measured_totals = None
    if has_measured_data:
        measured_totals = {
            "total_cost_usd": sum(
                s.cost_usd for s in empirical_measured_slots if s.cost_usd is not None
            ),
            "total_tokens": sum(
                s.total_tokens
                for s in empirical_measured_slots
                if s.total_tokens is not None
            ),
            "measured_runs_count": len(empirical_measured_slots),
        }

    # Per-arm calculations
    arms_summary: Dict[str, Any] = {}
    sample_counts: Dict[str, int] = {}
    scheduled_counts: Dict[str, int] = {}
    for arm in arms:
        arm_slots = [s for s in stratum_slots if s.arm == arm]
        arm_res = _compute_arm_metrics(
            arm_slots,
            empirical_only=has_measured_data,
            capture_policy=capture_policy,
            empirical_cache=empirical_cache,
        )
        arms_summary[arm] = arm_res
        sample_counts[arm] = arm_res["sample_count"]
        scheduled_counts[arm] = arm_res["n_scheduled"]

    # REP-03: Uneven sample counts (check both scheduled and executed)
    sample_values = list(sample_counts.values())
    scheduled_values = list(scheduled_counts.values())
    is_balanced = (
        (len(set(sample_values)) <= 1) and (len(set(scheduled_values)) <= 1)
        if sample_values and scheduled_values
        else True
    )
    balance_status = "balanced" if is_balanced else "uneven"

    # Savings & paired differences
    sp_res = _compute_savings_and_pairs(
        stratum_slots,
        arms_summary,
        empirical_only=has_measured_data,
        capture_policy=capture_policy,
        empirical_cache=empirical_cache,
    )

    status = (
        "completed"
        if has_measured_data
        else ("demo_report" if is_demo_report else "no_eligible_measured_runs")
    )
    if total_scheduled == 0:
        status = "empty"

    return {
        "status": status,
        "has_measured_data": has_measured_data,
        "is_demo_report": is_demo_report,
        "measured_runs_count": len(empirical_measured_slots),
        "measured_totals": measured_totals,
        "total_scheduled": total_scheduled,
        "total_executed": total_executed,
        "execution_coverage_pct": (total_executed / total_scheduled * 100.0)
        if total_scheduled > 0
        else 0.0,
        "status_counts": {
            "completed": len(completed_slots),
            "failed": len(failed_slots),
            "timed_out": len(timed_out_slots),
            "unexecuted": len(unexecuted_slots),
            "interrupted": len(interrupted_slots),
        },
        "sample_counts": sample_counts,
        "scheduled_counts": scheduled_counts,
        "is_balanced": is_balanced,
        "balance_status": balance_status,
        "arms": arms_summary,
        "savings": sp_res["savings"],
        "paired_differences": sp_res["paired_differences"],
    }


def generate_campaign_report(
    manifest: Optional[CampaignManifest] = None,
    slots: Optional[List[CampaignSlot]] = None,
    runs: Optional[List[Dict[str, Any]]] = None,
    conn: Optional[sqlite3.Connection] = None,
    db_path: Optional[Path] = None,
    campaign_id: Optional[str] = None,
    pooling_method: str = "macro_average",  # "macro_average" or "micro_sum"
    strict_manifest: bool = True,
    capture_policy: str = "approved",
    evidence_cache: Optional[Dict[Tuple[str, Optional[str]], Dict[str, Any]]] = None,
    snapshot: Optional["ledger.LedgerSnapshot"] = None,
) -> Dict[str, Any]:
    """
    Generate comprehensive campaign report covering REP-02 through REP-10.
    Enforces manifest integrity, schedule reconciliation, and shared ledger eligibility rules (Findings 1, 2, 3, 4).

    Args:
        manifest: Pre-planned campaign manifest with slots.
        slots: Direct list of CampaignSlot objects.
        runs: Direct list of run dictionaries (e.g. from ledger).
        conn: Optional SQLite connection to read runs.
        db_path: Optional SQLite database path.
        campaign_id: Optional campaign ID filter for database runs.
        pooling_method: 'macro_average' (unweighted average of per-task means) or 'micro_sum' (aggregate pooled sum).
        strict_manifest: If True, enforce non-empty valid manifest_hash when manifest is supplied.
        capture_policy: Policy for evidence validation ('approved', 'permissive', etc.).
    """
    # Finding 4: Enforce manifest integrity validation before reporting
    if manifest is not None:
        if not manifest.manifest_hash:
            if strict_manifest:
                raise ValueError(
                    "Campaign manifest lacks a manifest_hash. Manifest integrity cannot be verified in strict mode."
                )
        elif not manifest.verify_integrity():
            raise ValueError(
                f"Campaign manifest integrity verification failed: manifest_hash {manifest.manifest_hash} does not match computed plan hash."
            )

    active_slots: List[CampaignSlot] = []

    # 1. Harvest slots
    if slots:
        active_slots = [
            CampaignSlot.from_dict(s.to_dict())
            if isinstance(s, CampaignSlot)
            else CampaignSlot.from_dict(s)
            for s in slots
        ]
    elif manifest:
        active_slots = [CampaignSlot.from_dict(s.to_dict()) for s in manifest.slots]

    effective_cid = campaign_id or (manifest.campaign_id if manifest else None)

    # 2. Enrich or import from runs/ledger if supplied
    all_runs: List[Dict[str, Any]] = []
    if runs:
        all_runs = list(runs)
    elif snapshot is not None:
        if effective_cid:
            all_runs = [
                dict(r) for r in snapshot.runs if r.get("manifest_id") == effective_cid
            ]
        else:
            all_runs = [dict(r) for r in snapshot.runs]
    elif conn is not None or db_path is not None:
        db_conn = conn or ledger.get_connection(db_path)
        should_close = conn is None
        try:
            cursor = db_conn.cursor()
            if effective_cid:
                cursor.execute(
                    "SELECT * FROM runs WHERE manifest_id = ? ORDER BY id",
                    (effective_cid,),
                )
            else:
                cursor.execute("SELECT * FROM runs ORDER BY id")
            all_runs = [dict(r) for r in cursor.fetchall()]
        finally:
            if should_close:
                db_conn.close()

    def _run_to_slot(r: Dict[str, Any]) -> CampaignSlot:
        notes_raw = r.get("notes")
        parsed_notes: Dict[str, Any] = {}
        if isinstance(notes_raw, str):
            try:
                parsed_notes = json.loads(notes_raw)
            except Exception:
                pass

        slot_id = str(parsed_notes.get("slot_id") or "")
        if not slot_id and r.get("id"):
            slot_id = f"run_{r.get('id')}_{r.get('task_id')}_{r.get('arm')}"
        intended_cond = str(
            parsed_notes.get("intended_cache_condition")
            or parsed_notes.get("cache_condition")
            or "cold"
        )
        observed_cond = str(parsed_notes.get("observed_cache_condition") or "unknown")
        order = int(parsed_notes.get("planned_order") or r.get("id") or 1)

        raw_exc = r.get("exclusion_reasons")
        parsed_exc: List[str] = []
        if isinstance(raw_exc, str):
            try:
                p_exc = json.loads(raw_exc)
                if isinstance(p_exc, list):
                    parsed_exc = [str(x) for x in p_exc]
            except Exception:
                pass
        elif isinstance(raw_exc, list):
            parsed_exc = [str(x) for x in raw_exc]

        exec_st = str(r.get("execution_status") or "completed")
        verif_st = str(r.get("verification_status") or "not_run")

        return CampaignSlot(
            slot_id=slot_id,
            campaign_id=str(r.get("manifest_id") or effective_cid or "legacy_campaign"),
            task_id=str(r.get("task_id", "")),
            task_version=parsed_notes.get("task_version", "1.0.0"),
            repetition_index=int(r.get("run_index", 1)),
            arm=str(r.get("arm", "baseline")).lower(),
            planned_order=order,
            cache_condition=intended_cond,
            intended_cache_condition=intended_cond,
            observed_cache_condition=observed_cond,
            model=str(r.get("model", "gemini-2.5-pro")),
            status=exec_st,
            execution_status=exec_st,
            verification_status=verif_st,
            run_id=r.get("id"),
            cost_usd=r.get("cost_usd"),
            cost_status=r.get("cost_status"),
            input_tokens=r.get("input_tokens"),
            output_tokens=r.get("output_tokens"),
            thinking_tokens=r.get("thinking_tokens"),
            cache_read_tokens=r.get("cache_read_tokens"),
            total_tokens=r.get("total_tokens"),
            duration_seconds=r.get("duration_seconds"),
            num_turns=r.get("num_turns"),
            exclusion_reasons=parsed_exc,
            source_kind=str(r.get("source_kind") or "fixture"),
            evidence_status=str(r.get("evidence_status") or "unverified"),
            is_simulation=int(r.get("is_simulation") or 0),
            evidence_ref=r.get("evidence_ref"),
            evidence_hash=r.get("evidence_hash"),
            notes=r.get("notes"),
            quality_scores=parsed_notes.get("quality_scores"),
        )

    # 3. Reconcile database runs into active_slots (Finding 4: require explicit slot IDs, flag duplicates/unscheduled)
    reconciliation_issues: Dict[str, Any] = {
        "duplicate_runs": [],
        "unscheduled_runs": [],
        "mismatched_runs": [],
        "has_schedule_violations": False,
    }

    if active_slots and all_runs:
        slots_by_id = {s.slot_id: s for s in active_slots}
        reconciled_slot_ids: Set[str] = set()

        for r in all_runs:
            s_candidate = _run_to_slot(r)
            cand_id = s_candidate.slot_id

            if cand_id in slots_by_id:
                target_slot = slots_by_id[cand_id]
                # Validate configuration match (task, arm, repetition, model, cache condition)
                cand_task = r.get("task_id")
                cand_arm = str(r.get("arm", "")).lower()
                cand_rep = int(r.get("run_index", 1))
                cand_model = str(r.get("model", "")).lower() if r.get("model") else None
                cand_cache = s_candidate.intended_cache_condition

                is_mismatch = (
                    cand_task != target_slot.task_id
                    or not _same_task_version(
                        s_candidate.task_version, target_slot.task_version
                    )
                    or cand_arm != target_slot.arm.lower()
                    or cand_rep != target_slot.repetition_index
                    or (
                        cand_model is not None
                        and target_slot.model
                        and cand_model != target_slot.model.lower()
                    )
                    or (
                        cand_cache
                        and target_slot.cache_condition
                        and cand_cache != target_slot.cache_condition
                    )
                )

                if is_mismatch:
                    reconciliation_issues["mismatched_runs"].append(
                        {
                            "run_id": r.get("id"),
                            "slot_id": cand_id,
                            "task_id": r.get("task_id"),
                            "expected_task_id": target_slot.task_id,
                            "model": r.get("model"),
                            "expected_model": target_slot.model,
                            "reason": "configuration_mismatch",
                        }
                    )
                    continue

                if cand_id in reconciled_slot_ids:
                    # Finding 4: Flag duplicate execution of scheduled slot
                    reconciliation_issues["duplicate_runs"].append(
                        {
                            "run_id": r.get("id"),
                            "slot_id": cand_id,
                            "reason": "duplicate_slot_execution",
                        }
                    )
                    continue

                reconciled_slot_ids.add(cand_id)
                target_slot.status = s_candidate.status
                target_slot.execution_status = s_candidate.execution_status
                target_slot.verification_status = s_candidate.verification_status
                target_slot.run_id = s_candidate.run_id
                target_slot.cost_usd = s_candidate.cost_usd
                target_slot.cost_status = s_candidate.cost_status
                target_slot.input_tokens = s_candidate.input_tokens
                target_slot.output_tokens = s_candidate.output_tokens
                target_slot.thinking_tokens = s_candidate.thinking_tokens
                target_slot.cache_read_tokens = s_candidate.cache_read_tokens
                target_slot.total_tokens = s_candidate.total_tokens
                target_slot.duration_seconds = s_candidate.duration_seconds
                target_slot.num_turns = s_candidate.num_turns
                target_slot.exclusion_reasons = s_candidate.exclusion_reasons
                target_slot.source_kind = s_candidate.source_kind
                target_slot.evidence_status = s_candidate.evidence_status
                target_slot.is_simulation = s_candidate.is_simulation
                target_slot.evidence_ref = s_candidate.evidence_ref
                target_slot.evidence_hash = s_candidate.evidence_hash
                target_slot.notes = s_candidate.notes
                target_slot.observed_cache_condition = (
                    s_candidate.observed_cache_condition
                )
            else:
                # Finding 4: Unscheduled run; do NOT silently append to scheduled active_slots!
                reconciliation_issues["unscheduled_runs"].append(
                    {
                        "run_id": r.get("id"),
                        "slot_id": cand_id,
                        "task_id": r.get("task_id"),
                        "arm": r.get("arm"),
                        "reason": "unscheduled_run",
                    }
                )

        reconciliation_issues["has_schedule_violations"] = bool(
            reconciliation_issues["duplicate_runs"]
            or reconciliation_issues["unscheduled_runs"]
            or reconciliation_issues["mismatched_runs"]
        )
    elif not active_slots and all_runs:
        for r in all_runs:
            active_slots.append(_run_to_slot(r))

    # REP-04: Honest empty state if no slots exist
    if not active_slots:
        return {
            "campaign_id": (
                manifest.campaign_id
                if manifest
                else (effective_cid or "empty_campaign")
            ),
            "status": "empty",
            "has_measured_data": False,
            "is_demo_report": False,
            "measured_runs_count": 0,
            "measured_totals": None,
            "total_scheduled": 0,
            "total_executed": 0,
            "execution_coverage_pct": 0.0,
            "status_counts": {
                "completed": 0,
                "failed": 0,
                "timed_out": 0,
                "unexecuted": 0,
                "interrupted": 0,
            },
            "sample_counts": {},
            "scheduled_counts": {},
            "is_balanced": True,
            "balance_status": "balanced",
            "has_multiple_strata": False,
            "cache_conditions_present": [],
            "stratification_warning": None,
            "pooling_method": pooling_method,
            "pooling_method_description": "None (no attempts scheduled)",
            "pooled_summary": {
                "arms": {},
                "savings": None,
                "paired_differences": None,
                "is_blended_strata": False,
                "strata_present": None,
            },
            "arms": {},
            "savings": None,
            "paired_differences": None,
            "strata": {},
            "by_task": {},
            "all_attempts": [],
            "reconciliation_issues": reconciliation_issues,
            "message": "No scheduled evaluation attempts or measured runs exist.",
        }

    # Identify all arms and tasks present
    arms = sorted(list(set(s.arm for s in active_slots)))
    tasks = sorted(list(set(s.task_id for s in active_slots)))

    # Identify cache conditions (REP-09)
    cache_conditions_present = sorted(
        list(set(s.cache_condition for s in active_slots))
    )
    has_multiple_strata = len(cache_conditions_present) > 1

    # Precompute empirical eligibility once per slot (reusing snapshot provenance when available)
    empirical_cache = _precompute_slot_empirical_map(
        active_slots,
        capture_policy=capture_policy,
        evidence_cache=evidence_cache,
        snapshot=snapshot,
    )

    # 3. Stratified reporting (REP-09: Cold and warm conditions reported separately)
    strata_reports: Dict[str, Any] = {}
    for cond in cache_conditions_present:
        c_slots = [s for s in active_slots if s.cache_condition == cond]
        strata_reports[cond] = _compute_single_stratum_summary(
            c_slots,
            arms,
            capture_policy=capture_policy,
            empirical_cache=empirical_cache,
        )

    # 4. Task-level breakdown (REP-10: Large and small tasks coexist)
    by_task: Dict[str, Any] = {}
    for tid in tasks:
        t_slots = [s for s in active_slots if s.task_id == tid]
        by_task[tid] = _compute_single_stratum_summary(
            t_slots,
            arms,
            capture_policy=capture_policy,
            empirical_cache=empirical_cache,
        )

    # 5. Pooled summary with explicit pooling method (REP-10)
    overall_summary = _compute_single_stratum_summary(
        active_slots,
        arms,
        capture_policy=capture_policy,
        empirical_cache=empirical_cache,
    )

    # If macro_average requested, average per-task means for pooled summary
    if pooling_method == "macro_average" and len(tasks) > 1:
        macro_arms: Dict[str, Any] = {}
        for arm in arms:
            arm_task_means = [
                by_task[t]["arms"][arm]["mean_cost_usd"]
                for t in tasks
                if by_task[t]["arms"][arm]["mean_cost_usd"] is not None
            ]
            arm_task_inputs = [
                by_task[t]["arms"][arm]["mean_input_tokens"]
                for t in tasks
                if by_task[t]["arms"][arm]["mean_input_tokens"] is not None
            ]
            arm_task_outputs = [
                by_task[t]["arms"][arm]["mean_output_tokens"]
                for t in tasks
                if by_task[t]["arms"][arm]["mean_output_tokens"] is not None
            ]
            arm_task_totals = [
                by_task[t]["arms"][arm]["mean_total_tokens"]
                for t in tasks
                if by_task[t]["arms"][arm]["mean_total_tokens"] is not None
            ]
            arm_task_successes = [
                by_task[t]["arms"][arm]["verified_success_rate"]
                for t in tasks
                if by_task[t]["arms"][arm]["verified_success_rate"] is not None
            ]
            arm_task_attempts = [
                by_task[t]["arms"][arm]["attempt_success_rate"]
                for t in tasks
                if by_task[t]["arms"][arm]["attempt_success_rate"] is not None
            ]
            arm_task_evals = [
                by_task[t]["arms"][arm]["evaluated_success_rate"]
                for t in tasks
                if by_task[t]["arms"][arm]["evaluated_success_rate"] is not None
            ]
            arm_task_covs = [
                by_task[t]["arms"][arm]["evaluation_coverage"]
                for t in tasks
                if by_task[t]["arms"][arm]["evaluation_coverage"] is not None
            ]

            macro_arms[arm] = dict(overall_summary["arms"][arm])
            macro_arms[arm]["mean_cost_usd"] = (
                (sum(arm_task_means) / len(arm_task_means)) if arm_task_means else None
            )
            macro_arms[arm]["mean_input_tokens"] = (
                (sum(arm_task_inputs) / len(arm_task_inputs))
                if arm_task_inputs
                else None
            )
            macro_arms[arm]["mean_output_tokens"] = (
                (sum(arm_task_outputs) / len(arm_task_outputs))
                if arm_task_outputs
                else None
            )
            macro_arms[arm]["mean_total_tokens"] = (
                (sum(arm_task_totals) / len(arm_task_totals))
                if arm_task_totals
                else None
            )
            macro_arms[arm]["verified_success_rate"] = (
                (sum(arm_task_successes) / len(arm_task_successes))
                if arm_task_successes
                else None
            )
            macro_arms[arm]["attempt_success_rate"] = (
                (sum(arm_task_attempts) / len(arm_task_attempts))
                if arm_task_attempts
                else None
            )
            macro_arms[arm]["evaluated_success_rate"] = (
                (sum(arm_task_evals) / len(arm_task_evals)) if arm_task_evals else None
            )
            macro_arms[arm]["evaluation_coverage"] = (
                (sum(arm_task_covs) / len(arm_task_covs)) if arm_task_covs else None
            )

        overall_summary["arms"] = macro_arms
        # Recalculate savings under macro averages
        sp_macro = _compute_savings_and_pairs(
            active_slots,
            macro_arms,
            empirical_only=overall_summary["has_measured_data"],
            capture_policy=capture_policy,
            empirical_cache=empirical_cache,
        )
        overall_summary["savings"] = sp_macro["savings"]

        # Macro-average paired differences across tasks
        task_paired_diffs = [
            by_task[t]["paired_differences"]["mean_paired_cost_difference_usd"]
            for t in tasks
            if by_task[t].get("paired_differences")
            and by_task[t]["paired_differences"].get("mean_paired_cost_difference_usd")
            is not None
        ]
        if task_paired_diffs and overall_summary.get("paired_differences"):
            macro_paired_mean = sum(task_paired_diffs) / len(task_paired_diffs)
            overall_summary["paired_differences"]["mean_paired_cost_difference_usd"] = (
                macro_paired_mean
            )
            overall_summary["paired_differences"]["pooling_method"] = "macro_average"

    pooling_desc = (
        "Macro-average (unweighted arithmetic mean of per-task metrics, preventing token-heavy tasks from dominating pooled statistics)"
        if pooling_method == "macro_average"
        else "Micro-sum (raw aggregation across all attempts regardless of task size)"
    )

    # Attach stratification disclosure (REP-09)
    stratification_warning = None
    if has_multiple_strata:
        stratification_warning = (
            f"Multiple cache conditions detected: {cache_conditions_present}. "
            "Strata are computed separately under 'strata' and must NOT be blended into a homogenous headline."
        )

    return {
        "campaign_id": manifest.campaign_id
        if manifest
        else (effective_cid or "ad_hoc_campaign"),
        "has_measured_data": overall_summary["has_measured_data"],
        "is_demo_report": overall_summary.get("is_demo_report", False),
        "measured_runs_count": overall_summary.get("measured_runs_count", 0),
        "measured_totals": overall_summary.get("measured_totals"),
        "status": overall_summary["status"],
        "total_scheduled": overall_summary["total_scheduled"],
        "total_executed": overall_summary["total_executed"],
        "execution_coverage_pct": overall_summary["execution_coverage_pct"],
        "status_counts": overall_summary["status_counts"],
        "sample_counts": overall_summary["sample_counts"],
        "scheduled_counts": overall_summary.get("scheduled_counts", {}),
        "is_balanced": overall_summary["is_balanced"],
        "balance_status": overall_summary["balance_status"],
        "has_multiple_strata": has_multiple_strata,
        "cache_conditions_present": cache_conditions_present,
        "stratification_warning": stratification_warning,
        "pooling_method": pooling_method,
        "pooling_method_description": pooling_desc,
        "pooled_summary": {
            "arms": overall_summary["arms"],
            "savings": overall_summary["savings"],
            "paired_differences": overall_summary["paired_differences"],
            "is_blended_strata": has_multiple_strata,
            "strata_present": cache_conditions_present if has_multiple_strata else None,
        },
        "arms": overall_summary["arms"],
        "savings": overall_summary["savings"],
        "paired_differences": overall_summary["paired_differences"],
        "strata": strata_reports,
        "by_task": by_task,
        "all_attempts": [s.to_dict() for s in active_slots],
        "reconciliation_issues": reconciliation_issues,
    }


# ---------------------------------------------------------------------------
# Multi-Dimensional Benchmark Scoring Rubric (TSK-025)
# ---------------------------------------------------------------------------


def score_workspace(
    workspace_path: Path,
    target_files: Optional[List[str]] = None,
    test_passed: bool = False,
    lint_errors: int = 0,
    a11y_violations: Optional[int] = None,
    modified_files: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Compute multi-dimensional benchmark quality scores (0-5 scale per dimension).

    Dimensions:
    - correctness (0-5): 5 if test_passed else 0
    - engineering (0-5): max(0, 5 - min(5, max(0, lint_errors)))
    - maintainability (0-5): AST analysis on .py files in target_files or workspace.
      <=50 max function LOC -> 5, <=100 -> 3, >100 -> 1; SyntaxError -> 0.
    - process (0-5): git diff modified files (or passed modified_files) vs target_files scope.
      5 if all modified files are in target_files (or unconstrained), minus 1 per out-of-scope touch.
    - design (Optional[int], 0-5): None if a11y_violations is None, else max(0, 5 - a11y_violations).
    - total: sum of active dimension scores.
    - max_possible: 20 (backend) or 25 (UI with design).
    - normalized_pct: round(total / max_possible * 100, 1).
    """
    workspace_path = Path(workspace_path)

    # 1. Correctness
    correctness = 5 if test_passed else 0

    # 2. Engineering Practices
    lint_errs = max(0, int(lint_errors)) if lint_errors is not None else 0
    engineering = max(0, 5 - min(5, lint_errs))

    # 3. Maintainability (AST on .py files)
    py_files: List[Path] = []
    if target_files is not None:
        for tf in target_files:
            if tf.endswith(".py"):
                p = Path(tf)
                if not p.is_absolute():
                    p = workspace_path / p
                if p.is_file():
                    py_files.append(p)
    else:
        if workspace_path.is_file() and workspace_path.suffix == ".py":
            py_files.append(workspace_path)
        elif workspace_path.is_dir():
            for root, dirs, files in os.walk(workspace_path):
                dirs[:] = [
                    d
                    for d in dirs
                    if not d.startswith(".")
                    and d not in ("node_modules", "__pycache__", "venv")
                ]
                for f in files:
                    if f.endswith(".py"):
                        py_files.append(Path(root) / f)

    syntax_error = False
    max_func_loc = 0
    for py_file in py_files:
        try:
            content = py_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(content, filename=str(py_file))
        except SyntaxError:
            syntax_error = True
            break
        except Exception:
            continue

        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(node, "end_lineno", node.lineno)
                loc = max(1, end - node.lineno + 1)
                if loc > max_func_loc:
                    max_func_loc = loc

    if syntax_error:
        maintainability = 0
    elif max_func_loc <= 50:
        maintainability = 5
    elif max_func_loc <= 100:
        maintainability = 3
    else:
        maintainability = 1

    # 4. Process Discipline
    candidate_modified: List[str] = []
    if modified_files is not None:
        candidate_modified = list(modified_files)
    elif (workspace_path / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "-C", str(workspace_path), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if res.returncode == 0:
                for line in res.stdout.splitlines():
                    line = line.strip()
                    if line:
                        fname = line[2:].strip()
                        if " -> " in fname:
                            fname = fname.split(" -> ")[-1].strip()
                        candidate_modified.append(fname)
        except Exception:
            pass

    if target_files is None:
        process = 5
    else:

        def _norm_path(p_str: str) -> str:
            p = Path(p_str)
            if p.is_absolute():
                try:
                    p = p.relative_to(workspace_path)
                except ValueError:
                    pass
            return p.as_posix().lstrip("./")

        target_set = {_norm_path(t) for t in target_files}
        out_of_scope = []
        for m in candidate_modified:
            m_norm = _norm_path(m)
            if m_norm not in target_set:
                out_of_scope.append(m_norm)

        process = max(0, 5 - len(out_of_scope))

    # 5. Design & UX (UI tasks only)
    if a11y_violations is None:
        design = None
    else:
        a11y_cnt = max(0, int(a11y_violations))
        design = max(0, 5 - a11y_cnt)

    # Aggregations
    active_scores = [correctness, engineering, maintainability, process]
    if design is not None:
        active_scores.append(design)
        max_possible = 25
    else:
        max_possible = 20

    total = sum(active_scores)
    normalized_pct = round((total / max_possible) * 100.0, 1)

    return {
        "correctness": correctness,
        "engineering": engineering,
        "maintainability": maintainability,
        "process": process,
        "design": design,
        "total": total,
        "max_possible": max_possible,
        "normalized_pct": normalized_pct,
    }


# ---------------------------------------------------------------------------
# Blind A/B Judge & Quality CI (TSK-026)
# ---------------------------------------------------------------------------


def prepare_blind_ab_packet(
    campaign_id: str,
    task_id: str,
    baseline_diff: str,
    governed_diff: str,
    seed: int = 42,
) -> Dict[str, Any]:
    """
    Sanitize and blind diff pairs for blind A/B judge evaluation (TSK-026).

    - Strips diff chunks modifying tasks/TSK-* or .agents/*
    - Redacts case-insensitive tokens 'icm', 'baseline', 'governed'
    - Deterministically assigns arms to Arm_Alpha and Arm_Beta based on seed
    """

    def _sanitize_diff(raw_diff: str) -> str:
        lines = raw_diff.splitlines(keepends=True)
        chunks: List[List[str]] = []
        current_chunk: List[str] = []

        for line in lines:
            if line.startswith("diff --git ") or (
                not any(c and c[0].startswith("diff --git ") for c in chunks)
                and line.startswith("--- a/")
            ):
                if current_chunk:
                    chunks.append(current_chunk)
                current_chunk = [line]
            else:
                current_chunk.append(line)
        if current_chunk:
            chunks.append(current_chunk)

        filtered_chunks: List[str] = []
        for chunk in chunks:
            chunk_head = "".join(chunk[:6])
            if any(
                p in chunk_head
                for p in ("tasks/TSK-", "tasks\\TSK-", ".agents/", ".agents\\")
            ):
                continue
            chunk_text = "".join(chunk)
            redacted = re.sub(
                r"(?i)\b(icm|baseline|governed)\b", "[ARM_REDACTED]", chunk_text
            )
            filtered_chunks.append(redacted)

        return "".join(filtered_chunks).strip()

    clean_baseline = _sanitize_diff(baseline_diff)
    clean_governed = _sanitize_diff(governed_diff)

    rng = random.Random(f"{campaign_id}:{task_id}:{seed}")
    if rng.choice([True, False]):
        alpha_arm = "governed"
        beta_arm = "baseline"
        arm_alpha_diff = clean_governed
        arm_beta_diff = clean_baseline
    else:
        alpha_arm = "baseline"
        beta_arm = "governed"
        arm_alpha_diff = clean_baseline
        arm_beta_diff = clean_governed

    return {
        "campaign_id": campaign_id,
        "task_id": task_id,
        "blind_packet": {
            "Arm_Alpha": arm_alpha_diff,
            "Arm_Beta": arm_beta_diff,
            "dimensions": [
                "correctness",
                "engineering",
                "maintainability",
                "process",
                "design",
            ],
        },
        "sealed_key": {
            "Arm_Alpha": alpha_arm,
            "Arm_Beta": beta_arm,
        },
    }


def compute_quality_ci(
    paired_scores: List[Tuple[Dict[str, Any], Dict[str, Any]]],
    seed: int = 42,
    iterations: int = 1000,
) -> Dict[str, Any]:
    """
    Compute mean paired delta (governed - baseline) and 95% bootstrap confidence interval
    for each numeric rubric dimension across paired task runs (TSK-026).
    """
    dimensions = [
        "correctness",
        "engineering",
        "maintainability",
        "process",
        "design",
        "normalized_pct",
    ]
    results: Dict[str, Any] = {}
    if iterations < 1:
        raise ValueError("iterations must be positive")
    rng = random.Random(seed)
    choices = rng.choices

    for dim in dimensions:
        deltas: List[float] = []
        for b_dict, g_dict in paired_scores:
            b_val = b_dict.get(dim)
            g_val = g_dict.get(dim)
            if b_val is not None and g_val is not None:
                deltas.append(float(g_val) - float(b_val))

        n = len(deltas)
        if n == 0:
            results[dim] = {
                "mean_delta": None,
                "ci_95": None,
                "n": 0,
            }
            continue

        mean_delta = round(sum(deltas) / n, 3)
        boot_means = [sum(choices(deltas, k=n)) / n for _ in range(iterations)]
        boot_means.sort()

        low_idx = int(math.floor(0.025 * (iterations - 1)))
        high_idx = int(math.ceil(0.975 * (iterations - 1)))
        ci_low = round(boot_means[low_idx], 3)
        ci_high = round(boot_means[high_idx], 3)

        results[dim] = {
            "mean_delta": mean_delta,
            "ci_95": [ci_low, ci_high],
            "n": n,
        }

    results["sample_count"] = len(paired_scores)
    return results


# ---------------------------------------------------------------------------
# CLI Command Interface
# ---------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Campaign Matrix Planner & Report Generator (Phase 4)"
    )
    subparsers = parser.add_subparsers(
        dest="command", help="Campaign command to execute"
    )

    # Command: plan
    plan_parser = subparsers.add_parser(
        "plan", help="Generate immutable campaign evaluation matrix (REP-01)"
    )
    plan_parser.add_argument(
        "--tasks",
        required=True,
        help="Comma-separated task IDs (e.g. BENCH-001,BENCH-002)",
    )
    plan_parser.add_argument(
        "--arms",
        default="baseline,icm",
        help="Comma-separated arms (default: baseline,icm)",
    )
    plan_parser.add_argument(
        "--repetitions", type=int, default=1, help="Repetitions per task-arm slot"
    )
    plan_parser.add_argument(
        "--start-repetition",
        type=int,
        default=1,
        help="Starting repetition index (default: 1)",
    )
    plan_parser.add_argument(
        "--seed", type=int, default=42, help="Seed for randomized arm ordering"
    )
    plan_parser.add_argument(
        "--cache-conditions",
        default="cold",
        help="Comma-separated cache conditions (cold,warm)",
    )
    plan_parser.add_argument(
        "--model", default="gemini-2.5-pro", help="Target model identifier"
    )
    plan_parser.add_argument(
        "--output", default="campaign_manifest.json", help="Path to write manifest JSON"
    )

    # Command: plan-batch (alias/wrapper for plan)
    plan_batch_parser = subparsers.add_parser(
        "plan-batch",
        help="Alias for 'plan': generate immutable campaign evaluation matrix (REP-01)",
    )
    plan_batch_parser.add_argument(
        "--tasks",
        required=True,
        help="Comma-separated task IDs (e.g. BENCH-001,BENCH-002)",
    )
    plan_batch_parser.add_argument(
        "--arms",
        default="baseline,icm",
        help="Comma-separated arms (default: baseline,icm)",
    )
    plan_batch_parser.add_argument(
        "--repetitions", type=int, default=1, help="Repetitions per task-arm slot"
    )
    plan_batch_parser.add_argument(
        "--start-repetition",
        type=int,
        default=1,
        help="Starting repetition index (default: 1)",
    )
    plan_batch_parser.add_argument(
        "--seed", type=int, default=42, help="Seed for randomized arm ordering"
    )
    plan_batch_parser.add_argument(
        "--cache-conditions",
        default="cold",
        help="Comma-separated cache conditions (cold,warm)",
    )
    plan_batch_parser.add_argument(
        "--model", default="gemini-2.5-pro", help="Target model identifier"
    )
    plan_batch_parser.add_argument(
        "--output", default="campaign_manifest.json", help="Path to write manifest JSON"
    )

    # Command: execute-batch
    exec_parser = subparsers.add_parser(
        "execute-batch",
        help="Execute campaign batch in ascending planned_order via live runner (REP-01/REP-02)",
    )
    exec_parser.add_argument(
        "--manifest", required=True, help="Path to campaign manifest JSON"
    )
    exec_parser.add_argument("--db", default=None, help="Path to SQLite database")
    exec_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print ordered execution plan without any provider calls",
    )
    exec_parser.add_argument(
        "--cli", default="agy", help="CLI executable for live runs (default: agy)"
    )
    exec_parser.add_argument(
        "--timeout",
        type=int,
        default=180,
        help="Timeout seconds per run (default: 180)",
    )
    exec_parser.add_argument(
        "--max-workers",
        type=int,
        default=1,
        help="Maximum concurrent disjoint (model, task_id) chains (default: 1)",
    )
    exec_parser.add_argument(
        "--workers", type=int, default=None, help="Alias for --max-workers"
    )
    exec_parser.add_argument(
        "--budget-usd",
        type=float,
        default=None,
        help="Coordinator dispatch circuit breaker in USD (estimates/reservations, not a provider billing cap)",
    )
    exec_parser.add_argument(
        "--slot-cap-usd",
        type=float,
        default=0.50,
        help="Per-slot conservative spend reservation in USD (default: 0.50)",
    )
    exec_parser.add_argument(
        "--suspend-on-missing-telemetry",
        action="store_true",
        help="Stop new dispatches after any attempt lacks complete cost telemetry, including across resumes",
    )

    # Command: report
    report_parser = subparsers.add_parser(
        "report", help="Generate campaign report from manifest or database"
    )
    report_parser.add_argument("--manifest", help="Path to campaign manifest JSON")
    report_parser.add_argument("--db", help="Path to SQLite database")
    report_parser.add_argument(
        "--campaign-id", help="Filter runs in database to a specific campaign ID"
    )
    report_parser.add_argument(
        "--pooling",
        choices=["macro_average", "micro_sum"],
        default="macro_average",
        help="Task pooling methodology",
    )
    report_parser.add_argument("--output", help="Optional path to write report JSON")

    args = parser.parse_args()

    if args.command in ("plan", "plan-batch"):
        task_list = [t.strip() for t in args.tasks.split(",") if t.strip()]
        arm_list = [a.strip() for a in args.arms.split(",") if a.strip()]
        cond_list = [c.strip() for c in args.cache_conditions.split(",") if c.strip()]

        manifest = plan_campaign(
            tasks=task_list,
            arms=arm_list,
            repetitions=args.repetitions,
            random_seed=args.seed,
            cache_conditions=cond_list,
            model=args.model,
            start_repetition=args.start_repetition,
        )
        out_p = Path(args.output)
        manifest.save(out_p)
        print(
            f"✓ Campaign manifest created with {len(manifest.slots)} scheduled slots: {out_p.resolve()}"
        )
        print(f"  Manifest SHA-256: {manifest.manifest_hash}")

    elif args.command == "execute-batch":
        manifest_path = Path(args.manifest)
        manifest = CampaignManifest.load(manifest_path)
        try:
            result = execute_campaign_batch(
                manifest=manifest,
                db_path=Path(args.db) if args.db else None,
                dry_run=args.dry_run,
                cli_cmd=args.cli,
                timeout_seconds=args.timeout,
                max_workers=args.workers
                if args.workers is not None
                else args.max_workers,
                budget_usd=args.budget_usd,
                slot_cap_usd=args.slot_cap_usd,
                suspend_on_missing_telemetry=args.suspend_on_missing_telemetry,
            )
        except ValueError as exc:
            print(f"✗ {exc}", file=sys.stderr)
            sys.exit(1)

        if args.dry_run:
            print(json.dumps(result, indent=2))
        else:
            # Persist per-slot outcomes (incl. failed/timed-out attempts and error
            # details) so reports can recover them (REP-02). Status fields are not
            # covered by manifest_hash, so integrity verification still passes.
            result["manifest"].save(manifest_path)
            print(
                f"✓ Executed {result['executed_count']}/{result['total_slots']} slots "
                f"for campaign {result['manifest_id']}: {result['status_counts']}"
            )
            print(
                f"  Manifest updated with per-slot outcomes: {manifest_path.resolve()}"
            )

    elif args.command == "report":
        manifest = None
        if args.manifest:
            manifest = CampaignManifest.load(Path(args.manifest))

        report = generate_campaign_report(
            manifest=manifest,
            db_path=Path(args.db) if args.db else None,
            campaign_id=args.campaign_id,
            pooling_method=args.pooling,
        )
        report_json = json.dumps(report, indent=2)
        if args.output:
            Path(args.output).write_text(report_json, encoding="utf-8")
            print(f"✓ Campaign report written to: {Path(args.output).resolve()}")
        else:
            print(report_json)

    else:
        parser.print_help()


if __name__ == "__main__":
    main()
