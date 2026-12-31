#!/usr/bin/env python3
"""
dashboard/build_data.py - Static Data Exporter for Antigravity Savings Dashboard

Extracts normalized runs, per-task metrics, error bands, and cumulative savings
from data/usage.db and writes dashboard/public/data.json.
Gracefully handles empty databases by generating valid schema structures.
"""

import itertools
import json
import math
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

# Add scripts directory to path to import ledger
DASHBOARD_DIR = Path(__file__).resolve().parent
WORKSPACE_ROOT = DASHBOARD_DIR.parent
SCRIPTS_DIR = WORKSPACE_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import ledger  # noqa: E402
from prepare_historical_cost_review import carries_cost_review  # noqa: E402
import campaign  # noqa: E402
from complexity_router import (  # noqa: E402
    ARM_TO_CONTRACT_ID,
    ICM_LITE,
    ICM_STAGED,
    ICM_V2,
    ICM_V3,
    load_contract_registry,
)

# Ensure UTF-8 output encoding
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

OUTPUT_PATH = DASHBOARD_DIR / "public" / "data.json"
OPS_DB_PATH = WORKSPACE_ROOT / "data" / "ops_exp005.db"
GOVERNED_ARMS = (
    "icm-subagents",
    "icm",
    "delegation",
    "governed",
    ICM_V3,
    ICM_STAGED,
    ICM_V2,
    ICM_LITE,
)


def _governed_key(
    arms: Dict[str, Any], preferred: Optional[str] = None
) -> Optional[str]:
    if preferred and preferred in arms:
        return preferred
    return next((arm for arm in GOVERNED_ARMS if arm in arms), None)


def _arm_bucket(arm: Optional[str]) -> Optional[str]:
    arm = (arm or "").lower()
    if arm == "baseline":
        return arm
    if arm in GOVERNED_ARMS:
        return "icm"
    return None


def get_build_identity() -> str:
    """Return short Git commit SHA or environment build identifier."""
    env_sha = os.environ.get("GITHUB_SHA") or os.environ.get("BUILD_ID")
    if env_sha:
        return env_sha[:8]
    try:
        import subprocess

        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(WORKSPACE_ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    except Exception:
        pass
    return "dev-local"


def sanitize_export_text(text: Optional[str]) -> Optional[str]:
    """Redact private file paths and sentinel secrets from public export."""
    return ledger.sanitize_export_text(text)


_CACHE_MISSING = object()


def sanitize_export_payload(obj: Any) -> Any:
    """Recursively sanitize string keys and values across nested dictionary and list structures."""
    cache: Dict[str, Any] = {}

    def _sanitize_str(text: str) -> Optional[str]:
        cached = cache.get(text, _CACHE_MISSING)
        if cached is not _CACHE_MISSING:
            # Retain the caller's unchanged string so the parent can also be reused.
            if type(text) is str and type(cached) is str and cached == text:
                return text
            return cached
        cleaned = sanitize_export_text(text)
        cache[text] = cleaned
        return cleaned

    def _walk(value: Any) -> Any:
        if isinstance(value, str):
            return _sanitize_str(value)
        if isinstance(value, dict):
            new_dict: Optional[Dict[Any, Any]] = None
            for idx, (k, v) in enumerate(value.items()):
                new_k = _sanitize_str(k) if isinstance(k, str) else k
                new_v = _walk(v)
                if new_dict is None:
                    if new_k is k and new_v is v:
                        continue
                    new_dict = dict(itertools.islice(value.items(), idx))
                if new_k in new_dict:
                    raise ValueError("Distinct export keys collide after redaction")
                new_dict[new_k] = new_v
            return value if new_dict is None else new_dict
        if isinstance(value, tuple):
            return tuple(_walk(item) for item in value)
        if isinstance(value, list):
            new_list: Optional[List[Any]] = None
            for idx, item in enumerate(value):
                new_item = _walk(item)
                if new_list is None:
                    if new_item is not item:
                        new_list = list(value[:idx])
                        new_list.append(new_item)
                else:
                    new_list.append(new_item)
            return value if new_list is None else new_list
        return value

    return _walk(obj)


def build_operational_block(ops_db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Build the EXP-005 operational benchmark block from the isolated ops DB.


    Returns has_data=False (valid empty structure) when the DB is absent —
    operational runs carry turns/duration/outcome only; no token telemetry exists
    for the FreeBuff provider, and none is invented.
    """
    db_file = Path(ops_db_path) if ops_db_path is not None else OPS_DB_PATH
    if not db_file.exists():
        return {"has_data": False, "runs": [], "tasks": []}
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cursor.fetchall()}
        defect_col = next(
            (
                c
                for c in (
                    "is_defect",
                    "defect",
                    "has_defect",
                    "defect_runs",
                    "verification_status",
                )
                if c in cols
            ),
            None,
        )
        extra_select = f", {defect_col}" if defect_col else ""
        cursor.execute(
            f"SELECT task_id, arm, run_index, num_turns, duration_seconds, timestamp{extra_select} "
            "FROM runs WHERE task_id LIKE 'EXP-005%' ORDER BY task_id, arm, run_index"
        )
        raw_rows = [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()

    if not raw_rows:
        return {"has_data": False, "runs": [], "tasks": []}

    runs = [
        {
            "task_id": r["task_id"],
            "arm": r["arm"],
            "run_index": r["run_index"],
            "num_turns": r["num_turns"],
            "duration_seconds": r["duration_seconds"],
            "timestamp": r["timestamp"],
        }
        for r in raw_rows
    ]

    # Aggregate per task/arm
    agg: Dict[str, Dict[str, Dict[str, float]]] = {}
    for r in runs:
        tid, arm = r["task_id"], _arm_bucket(r["arm"])
        if arm is None:
            continue
        agg.setdefault(tid, {}).setdefault(arm, {"n": 0, "turns": 0, "duration": 0.0})
        a = agg[tid][arm]
        a["n"] += 1
        a["turns"] += r["num_turns"]
        a["duration"] += r["duration_seconds"]

    tasks_out: List[Dict[str, Any]] = []
    tot = {
        "baseline": {"n": 0, "turns": 0, "duration": 0.0},
        "icm": {"n": 0, "turns": 0, "duration": 0.0},
    }
    for tid in sorted(agg):
        entry: Dict[str, Any] = {"task_id": tid}
        for arm in ("baseline", "icm"):
            if arm in agg[tid]:
                a = agg[tid][arm]
                n = a["n"]
                entry[arm] = {
                    "n": n,
                    "mean_turns": round(a["turns"] / n, 1),
                    "mean_duration_seconds": round(a["duration"] / n, 1),
                }
                tot[arm]["n"] += n
                tot[arm]["turns"] += a["turns"]
                tot[arm]["duration"] += a["duration"]
        tasks_out.append(entry)

    def _arm_defect_count(arm_name: str) -> Optional[int]:
        if defect_col is None:
            return None
        arm_rows = [r for r in raw_rows if _arm_bucket(r.get("arm")) == arm_name]
        if not arm_rows:
            return None
        if defect_col == "verification_status":
            verdicts = [
                r.get("verification_status")
                for r in arm_rows
                if r.get("verification_status")
                in ("passed", "failed", "evaluator_error")
            ]
            if not verdicts:
                return None
            return sum(1 for v in verdicts if v in ("failed", "evaluator_error"))
        vals = [r.get(defect_col) for r in arm_rows if r.get(defect_col) is not None]
        if not vals:
            return None
        if defect_col == "defect_runs":
            return sum(int(v) for v in vals)
        return sum(1 for v in vals if bool(v))

    bn, bturns, bdur = (
        tot["baseline"]["n"],
        tot["baseline"]["turns"],
        tot["baseline"]["duration"],
    )
    icm_n, iturns, idur = tot["icm"]["n"], tot["icm"]["turns"], tot["icm"]["duration"]
    summary = {
        "total_runs": len(runs),
        "baseline": {
            "runs": bn,
            "total_turns": bturns,
            "total_duration_seconds": round(bdur, 1),
            "defect_runs": _arm_defect_count("baseline"),
        },
        "icm": {
            "runs": icm_n,
            "total_turns": iturns,
            "total_duration_seconds": round(idur, 1),
            "defect_runs": _arm_defect_count("icm"),
        },
    }
    if bdur > 0:
        summary["duration_overhead_percent"] = round((idur - bdur) / bdur * 100, 1)

    return {
        "has_data": True,
        "model": "glm-5.3-flash",
        "provider": "FreeBuff ($0 direct user cost)",
        "mode": "operational (turns/duration/outcome; no token telemetry exposed)",
        "summary": summary,
        "tasks": tasks_out,
        "runs": runs,
    }


def compute_bootstrap_ci(
    baseline_vals: List[float], icm_vals: List[float], num_resamples: int = 10000
) -> Optional[List[float]]:
    """Compute 95% bootstrap confidence interval for percentage change."""
    if (
        len(baseline_vals) < 3
        or len(baseline_vals) != len(icm_vals)
        or num_resamples <= 0
    ):
        return None
    import random

    rng = random.Random(9)
    choices = rng.choices
    pairs = list(zip(baseline_vals, icm_vals))
    n = len(pairs)
    deltas = []
    for _ in range(num_resamples):
        b_sum = 0.0
        i_sum = 0.0
        for b_val, i_val in choices(pairs, k=n):
            b_sum += b_val
            i_sum += i_val
        if b_sum > 0:
            deltas.append((b_sum - i_sum) / b_sum * 100.0)
    if not deltas:
        return None
    deltas.sort()
    lo = deltas[int(0.025 * len(deltas))]
    hi = deltas[int(0.975 * len(deltas))]
    return [round(lo, 1), round(hi, 1)]


def build_declared_benchmarks(
    tasks: List[Dict[str, Any]],
    runs: Optional[List[Dict[str, Any]]] = None,
    benchmarks_dir: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Cross-check declared benchmarks/BENCH-* directories against measured runs."""
    root = (
        benchmarks_dir
        if benchmarks_dir is not None
        else (WORKSPACE_ROOT / "benchmarks")
    )
    if not root.exists() or not root.is_dir():
        return []
    declared = sorted(
        p.name for p in root.iterdir() if p.is_dir() and p.name.startswith("BENCH-")
    )
    counts: Dict[str, int] = {}
    if runs is not None:
        for r in runs:
            tid = r.get("task_id")
            reasons = r.get("exclusion_reasons") or []
            has_evidence_failure = any(
                isinstance(reason, str)
                and (
                    reason.startswith("evidence_")
                    or reason in ("unverified_evidence", "unverified_import")
                )
                for reason in reasons
            )
            if (
                tid
                and r.get("source_kind") == "live"
                and not r.get("is_simulation")
                and r.get("evidence_status") not in ("unverified", "invalid", "missing")
                and not has_evidence_failure
            ):
                counts[tid] = counts.get(tid, 0) + 1
    else:
        for t in tasks:
            tid = t.get("task_id")
            if (
                tid
                and t.get("has_measured_data")
                and not t.get("is_simulation")
                and not t.get("is_demo_report")
            ):
                measured = t.get("measured_runs_count")
                counts[tid] = counts.get(tid, 0) + int(
                    measured if measured is not None else (t.get("total_runs") or 0)
                )
    return [
        {
            "task_id": tid,
            "measured_runs": counts.get(tid, 0),
            "status": "measured"
            if counts.get(tid, 0) > 0
            else "suite present, unmeasured",
        }
        for tid in declared
    ]


def build_headline_block(
    tasks: List[Dict[str, Any]],
    cum: Dict[str, Any],
    operational: Optional[Dict[str, Any]] = None,
    total_runs: Optional[int] = None,
    priced_runs: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """
    Construct high-impact headline metrics with strict honesty invariants.
    Zero fabricated numbers; returns None if qualifying empirical evidence is insufficient.
    """
    stats = []
    sentence = None
    scope = None

    # H1: Delta cost per passing task (%)
    # Requires >= 1 task with valid measured data
    valid_tasks = [t for t in tasks if t.get("has_measured_data") and t.get("savings")]
    counts = cum.get("per_arm_counts", {})
    b_pac = counts.get("baseline", {})
    task_arms = [
        (t, _governed_key(t["arms"], t.get("governed_arm"))) for t in valid_tasks
    ]
    governed_keys = {key for _, key in task_arms if key}
    governed_counts = [counts.get(key, {}) for key in sorted(governed_keys)]
    n_governed = sum(
        row.get("cost_eligible") or row.get("completed", 0) for row in governed_counts
    )
    unique_task_count = len({t.get("task_id") for t in tasks if t.get("task_id")})
    total_run_count = (
        int(total_runs) if total_runs is not None else int(cum.get("total_runs") or 0)
    )
    priced_run_count = (
        int(priced_runs)
        if priced_runs is not None
        else int((b_pac.get("cost_eligible") or b_pac.get("completed", 0)) + n_governed)
    )
    if valid_tasks and cum.get("has_measured_data"):
        b_costs = []
        i_costs = []
        task_savings_pcts = []
        n_paired_tasks = 0
        for t, gov_key in task_arms:
            # Only tasks whose arms share run_index pairs feed the paired cost
            # totals in cumulative_savings; count and CI must match that set.
            b_runs = {
                r.get("run_index"): r
                for r in t["arms"].get("baseline", {}).get("runs", [])
            }
            g_runs = {
                r.get("run_index"): r
                for r in t["arms"].get(gov_key, {}).get("runs", [])
            }
            paired = [
                (b_runs[i].get("cost_usd"), g_runs[i].get("cost_usd"))
                for i in sorted(set(b_runs) & set(g_runs))
            ]
            paired = [(b, g) for b, g in paired if b is not None and g is not None]
            if not paired:
                continue
            n_paired_tasks += 1
            t_b = sum(b for b, _ in paired)
            t_g = sum(g for _, g in paired)
            if t_b > 0:
                task_savings_pcts.append((t_b - t_g) / t_b * 100.0)
            # Weight the bootstrap by pair, matching cumulative_savings'
            # totals: every matched run counts equally, not every task.
            for b, g in paired:
                b_costs.append(b)
                i_costs.append(g)

        tot_b = cum.get("total_baseline_cost_usd")
        tot_i = cum.get("total_icm_cost_usd")
        if tot_b is not None and tot_i is not None and tot_b > 0:

            def _signed_cost(savings_pct: float) -> str:
                if savings_pct < 0:
                    return f"+{abs(savings_pct):.1f}% cost"
                if savings_pct > 0:
                    return f"-{abs(savings_pct):.1f}% savings"
                return "0.0% cost"

            pct = round((tot_b - tot_i) / tot_b * 100.0, 1)
            cost_delta_pct = round((tot_i - tot_b) / tot_b * 100.0, 1)
            signed_cost_label = _signed_cost(pct)
            macro_avg_pct = (
                round(sum(task_savings_pcts) / len(task_savings_pcts), 1)
                if task_savings_pcts
                else None
            )
            macro_note = (
                f"macro_average across {len(task_savings_pcts)} tasks: {_signed_cost(macro_avg_pct)}"
                if macro_avg_pct is not None
                else "macro_average unavailable"
            )
            ci = compute_bootstrap_ci(b_costs, i_costs)
            scope = {
                "unique_task_count": unique_task_count,
                "paired_priced_task_count": n_paired_tasks,
                "total_run_count": total_run_count,
                "priced_run_count": priced_run_count,
                "pooling_method": "pooled_sum",
                "macro_average_savings_pct": macro_avg_pct,
                "pooling_note": f"pooled_sum across matched priced pairs ({macro_note})",
                "signed_cost_label": signed_cost_label,
                "cost_delta_pct": cost_delta_pct,
                "savings_pct": pct,
            }
            stats.append(
                {
                    "id": "cost_reduction",
                    "label": "Cost Reduction per Task",
                    "value": pct,
                    "unit": "%",
                    "baseline": f"${tot_b:.4f}",
                    "icm": f"${tot_i:.4f}",
                    "n_baseline": b_pac.get("cost_eligible")
                    or b_pac.get("completed", 0),
                    "n_icm": n_governed,
                    "n_tasks": n_paired_tasks,
                    "source": "live CLI",
                    "ci95": ci,
                    "cost_delta_pct": cost_delta_pct,
                    "signed_cost_label": signed_cost_label,
                    "pooling_method": "pooled_sum",
                    "macro_average_savings_pct": macro_avg_pct,
                    "priced_run_count": priced_run_count,
                    "total_run_count": total_run_count,
                }
            )

    # H2: Pass / Defect rate (only emit when defect_runs is genuinely tracked)
    if operational and operational.get("has_data") and operational.get("summary"):
        summ = operational["summary"]
        b_defects = summ.get("baseline", {}).get("defect_runs")
        b_runs = summ.get("baseline", {}).get("runs", 0)
        i_defects = summ.get("icm", {}).get("defect_runs")
        i_runs = summ.get("icm", {}).get("runs", 0)
        if (
            b_defects is not None
            and i_defects is not None
            and b_runs > 0
            and i_runs > 0
        ):
            stats.append(
                {
                    "id": "defect_rate",
                    "label": "Defect Rate (Quality)",
                    "value": f"{round(i_defects / i_runs * 100, 1)}%",
                    "unit": "defects",
                    "baseline": f"{b_defects}/{b_runs} defects",
                    "icm": f"{i_defects}/{i_runs} defects",
                    "n_baseline": b_runs,
                    "n_icm": i_runs,
                    "n_tasks": len(operational.get("tasks", [])),
                    "source": "operational benchmark",
                }
            )

    # H3: Cache Hit Ratio
    if valid_tasks and cum.get("has_measured_data"):
        b_cache = cum.get("baseline_cache_hit_pct")
        i_cache = cum.get("icm_cache_hit_pct")
        if b_cache is not None and i_cache is not None:
            stats.append(
                {
                    "id": "cache_efficiency",
                    "label": "Prompt Cache Hit Ratio",
                    "value": round(i_cache, 1),
                    "unit": "%",
                    "baseline": f"{round(b_cache, 1)}%",
                    "icm": f"{round(i_cache, 1)}%",
                    "n_baseline": b_pac.get("cost_eligible")
                    or b_pac.get("completed", 0),
                    "n_icm": n_governed,
                    "n_tasks": len(valid_tasks),
                    "source": "live CLI",
                }
            )

    # H4: Cross-model Tokens per Passing Patch
    if valid_tasks and cum.get("has_measured_data"):
        b_tpp = b_pac.get("tokens_per_passing_patch")
        i_passes = sum(row.get("passed_count", 0) for row in governed_counts)
        i_tpp = None
        if i_passes and all(
            row.get("tokens_per_passing_patch") is not None for row in governed_counts
        ):
            i_tpp = (
                sum(
                    row["tokens_per_passing_patch"] * row["passed_count"]
                    for row in governed_counts
                )
                / i_passes
            )
        if (
            isinstance(b_tpp, (int, float))
            and isinstance(i_tpp, (int, float))
            and not isinstance(b_tpp, bool)
            and not isinstance(i_tpp, bool)
            and b_tpp > 0
        ):
            pct = round((b_tpp - i_tpp) / b_tpp * 100.0, 1)
            n_models = len({t.get("model") for t in tasks if t.get("model")})
            stats.append(
                {
                    "id": "tokens_per_pass",
                    "label": "Tokens per Passing Patch",
                    "value": pct,
                    "unit": "%",
                    "baseline": f"{int(round(b_tpp)):,}",
                    "icm": f"{int(round(i_tpp)):,}",
                    "n_baseline": b_pac.get("passed_count", 0),
                    "n_icm": i_passes,
                    "n_tasks": len(tasks),
                    "source": f"{n_models} models" if n_models else "live CLI",
                }
            )

    if not stats:
        return None

    # Construct descriptive sentence
    if stats:
        first = stats[0]
        if first["id"] == "cost_reduction" and scope is not None:
            sentence = (
                f"Across {scope['unique_task_count']} tasks ({scope['total_run_count']} runs; "
                f"{scope['priced_run_count']} priced runs across {scope['paired_priced_task_count']} paired tasks; "
                f"{scope['pooling_note']}), the ICM harness resulted in "
                f"{scope['signed_cost_label']} ({first['baseline']} vs {first['icm']})."
            )
        elif first["id"] == "defect_rate":
            sentence = f"Across operational runs, the ICM harness delivered {first['icm']} compared to {first['baseline']} in baseline arm."

    return {
        "sentence": sentence,
        "scope": scope,
        "stats": stats,
    }


def _resolve_evidence_path(evidence_ref: Optional[str]) -> Optional[Path]:
    """Resolve a DB evidence_ref path cleanly if and only if the file exists on disk."""
    if not evidence_ref:
        return None
    raw = str(evidence_ref).strip()
    if not raw:
        return None
    norm = raw.replace("\\", "/")
    candidates = [Path(raw), Path(norm)]
    if not Path(norm).is_absolute():
        candidates.append(WORKSPACE_ROOT / norm)
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _count_ndjson_tool_errors(ndjson_path: Path) -> Optional[int]:
    """Count ERROR tool steps in a DB-linked NDJSON file, deduped by step_index."""
    try:
        lines = ndjson_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    tool_states: Dict[int, str] = {}
    fallback_errs = 0
    parsed_lines = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        parsed_lines += 1
        if obj.get("event") == "step_update":
            su = obj.get("step_update") or {}
            if su.get("step_type") == "tool":
                idx = su.get("step_index")
                state = su.get("state", "")
                if idx is not None:
                    tool_states[int(idx)] = state
                elif state == "ERROR":
                    fallback_errs += 1

    if parsed_lines == 0:
        return None
    return fallback_errs + sum(1 for st in tool_states.values() if st == "ERROR")


def _compute_db_tool_errors(raw_runs: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Compute tool errors strictly from DB-linked runs (column or linked NDJSON)."""
    b_errors = 0
    i_errors = 0
    telemetry_runs = 0
    for r in raw_runs:
        if r.get("is_simulation") or (r.get("source_kind") or "").lower() == "imported":
            continue
        bucket = _arm_bucket(r.get("arm"))
        if bucket is None:
            continue

        err_count: Optional[int] = None
        if r.get("tool_errors_count") is not None:
            err_count = int(r["tool_errors_count"])
        else:
            ev_path = _resolve_evidence_path(r.get("evidence_ref"))
            if ev_path is not None:
                err_count = _count_ndjson_tool_errors(ev_path)

        if err_count is None:
            continue

        telemetry_runs += 1
        if bucket == "baseline":
            b_errors += err_count
        else:
            i_errors += err_count

    if telemetry_runs == 0:
        return None

    if b_errors > 0:
        reduction: Optional[float] = round((b_errors - i_errors) / b_errors * 100.0, 1)
    elif i_errors == 0:
        reduction = 0.0
    else:
        reduction = None

    return {
        "baseline": b_errors,
        "icm": i_errors,
        "reduction_percent": reduction,
    }


def _build_multi_file_outlines(cum_tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Build multi-file outline summaries strictly from DB-backed EXP-009..011 tasks."""
    outline_meta = {
        "EXP-009": ("Event-driven job queue & DAG", 7),
        "EXP-010": ("Knowledge graph & BM25 search", 8),
        "EXP-011": ("Policy-enforced API gateway", 6),
    }
    items: List[Dict[str, Any]] = []
    for t in cum_tasks:
        tid = t.get("task_id")
        if tid not in outline_meta:
            continue
        arms = t.get("arms") or {}
        b_arm = arms.get("baseline")
        gov_key = _governed_key(arms, t.get("governed_arm"))
        g_arm = arms.get(gov_key) if gov_key else None
        if not b_arm or not g_arm:
            continue
        b_cost = b_arm.get("mean_cost_usd")
        g_cost = g_arm.get("mean_cost_usd")
        if b_cost is None or g_cost is None:
            continue
        title, n_files = outline_meta[tid]
        raw_pct = round((b_cost - g_cost) / b_cost * 100.0, 1) if b_cost > 0 else 0.0
        items.append(
            {
                "task_id": tid,
                "title": title,
                "files": n_files,
                "baseline_turns": b_arm.get("mean_num_turns", 0),
                "icm_turns": g_arm.get("mean_num_turns", 0),
                "baseline_cost_usd": b_cost,
                "icm_cost_raw_usd": g_cost,
                "icm_cost_normalized_usd": g_cost,
                "raw_savings_percent": raw_pct,
                "normalized_savings_percent": raw_pct,
            }
        )
    return items


def _load_pricing_display_config() -> Tuple[List[str], Set[str], Set[str]]:
    """Return ordered model ids, simulator-hidden ids, and conditional show-if-recorded ids."""
    path = ledger.DEFAULT_PRICING_PATH
    if not path.exists():
        return [], set(), set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return [], set(), set()
    models = data.get("models") or {}
    if not isinstance(models, dict):
        return [], set(), set()
    ordered = list(models.keys())
    hidden = {
        k
        for k, v in models.items()
        if isinstance(v, dict) and v.get("simulator_hidden")
    }
    show_if_rec = {
        k
        for k, v in models.items()
        if isinstance(v, dict) and v.get("show_if_recorded")
    }
    return ordered, hidden, show_if_rec


_LINEAGE_VERSION_ORDER = {
    "baseline": 0,
    "icm_v1": 1,
    ICM_V2: 2,
    ICM_V3: 3,
    ICM_STAGED: 4,
    ICM_LITE: 5,
}
_CONTRACT_ORDER = {
    "icm_v1": 0,
    ICM_LITE: 1,
    ICM_V2: 2,
    ICM_V3: 3,
    ICM_STAGED: 4,
}


def _resolve_lineage_version(run: Dict[str, Any]) -> str:
    """Resolve canonical lineage version identifier for a run."""
    cv = run.get("contract_version")
    if isinstance(cv, str) and cv.strip():
        return cv.strip()
    arm_l = str(run.get("arm") or "").strip().lower()
    return ARM_TO_CONTRACT_ID.get(arm_l, arm_l)


def _is_priced_run(run: Dict[str, Any]) -> bool:
    """Return True iff the run carries complete USD cost telemetry."""
    return (
        run.get("cost_usd") is not None
        and run.get("_is_cost_complete", True)
        and str(run.get("cost_status") or "").lower()
        not in ("unavailable", "incomplete", "unknown")
    )


def _per_task_comparison_means(runs: List[Dict[str, Any]]) -> Dict[str, float]:
    """Compute per-task mean USD cost over comparison-eligible priced runs."""
    by_task: Dict[str, List[float]] = {}
    for r in runs:
        if r.get("is_comparison_eligible") and _is_priced_run(r):
            tid = r.get("task_id")
            if tid:
                by_task.setdefault(str(tid), []).append(float(r["cost_usd"]))
    return {tid: sum(vals) / len(vals) for tid, vals in by_task.items() if vals}


def _matched_cohort_cost_delta(
    group_runs: List[Dict[str, Any]],
    ref_runs: List[Dict[str, Any]],
) -> Tuple[Optional[float], Optional[float]]:
    """Compute (cost_delta_pct, savings_pct) over matched priced passing tasks on the same model."""
    g_means = _per_task_comparison_means(group_runs)
    r_means = _per_task_comparison_means(ref_runs)
    common_tasks = sorted(set(g_means) & set(r_means))
    if not common_tasks:
        return None, None
    g_matched_mean = sum(g_means[tid] for tid in common_tasks) / len(common_tasks)
    r_matched_mean = sum(r_means[tid] for tid in common_tasks) / len(common_tasks)
    if r_matched_mean <= 0.0:
        return None, None
    cost_delta_pct = round(
        (g_matched_mean - r_matched_mean) / r_matched_mean * 100.0, 2
    )
    savings_pct = round((r_matched_mean - g_matched_mean) / r_matched_mean * 100.0, 2)
    return cost_delta_pct, savings_pct


def _compute_group_cache_hit_ratio(
    runs: List[Dict[str, Any]],
    cache_mode_by_model: Dict[str, str],
) -> Optional[float]:
    """Compute prompt cache hit ratio respecting separate vs subset token accounting."""
    total_cache_read = 0
    total_prompt = 0
    valid_count = 0
    for r in runs:
        inp = r.get("input_tokens")
        cache_read = r.get("cache_read_tokens")
        if inp is None or cache_read is None:
            continue
        inp_i = int(inp)
        cache_i = int(cache_read)
        model = str(r.get("model") or "")
        mode = cache_mode_by_model.get(model)
        if mode is None:
            mode = (
                "subset"
                if any(k in model.lower() for k in ("claude", "anthropic"))
                else "separate"
            )
        if mode == "subset":
            fresh_in = max(0, inp_i - cache_i)
            prompt_tokens = fresh_in + cache_i
        else:
            prompt_tokens = inp_i + cache_i
        total_cache_read += cache_i
        total_prompt += prompt_tokens
        valid_count += 1
    if valid_count == 0 or total_prompt <= 0:
        return None
    return total_cache_read / total_prompt


def build_iteration_lineage(
    runs: List[Dict[str, Any]],
    pricing_rows: List[Dict[str, Any]],
    registry: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Build multi-version iteration lineage metrics grouped strictly by (model, version)."""
    if registry is None:
        try:
            registry = load_contract_registry()
        except Exception:
            registry = {}

    contracts_list = [
        {"id": cid, **meta}
        for cid, meta in sorted(
            registry.items(),
            key=lambda kv: (_CONTRACT_ORDER.get(kv[0], 99), kv[0]),
        )
    ]

    cache_mode_by_model = {
        str(p["model"]): str(p.get("cache_accounting") or "separate").lower()
        for p in pricing_rows
        if p.get("model")
    }

    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for r in runs:
        if (
            str(r.get("source_kind") or "").lower() != "live"
            or r.get("is_simulation")
            or not r.get("_provenance_valid")
            or str(r.get("evidence_status") or "").lower() != "verified"
        ):
            continue
        model = str(r.get("model") or "").strip()
        if not model:
            continue
        version = _resolve_lineage_version(r)
        groups.setdefault((model, version), []).append(r)

    baseline_tasks_by_model: Dict[str, Set[str]] = {}
    for (model, version), g_runs in groups.items():
        if version == "baseline":
            baseline_tasks_by_model[model] = {
                str(r["task_id"]) for r in g_runs if r.get("task_id")
            }

    entries: List[Dict[str, Any]] = []
    sorted_keys = sorted(
        groups.keys(),
        key=lambda mv: (mv[0], _LINEAGE_VERSION_ORDER.get(mv[1], 99), mv[1]),
    )
    for model, version in sorted_keys:
        g_runs = groups[(model, version)]
        meta = registry.get(version, {}) if version != "baseline" else {}
        parent_version = meta.get("parent_version")
        task_ids = sorted({str(r["task_id"]) for r in g_runs if r.get("task_id")})
        base_tasks = baseline_tasks_by_model.get(model, set())
        matched_baseline_task_ids = (
            list(task_ids)
            if version == "baseline"
            else sorted(set(task_ids) & base_tasks)
        )

        n_runs = len(g_runs)
        passed_count = sum(
            1
            for r in g_runs
            if str(r.get("verification_status") or "").lower() == "passed"
        )
        pass_rate = (passed_count / n_runs) if n_runs > 0 else None

        priced_runs = [r for r in g_runs if _is_priced_run(r)]
        priced_n_runs = len(priced_runs)
        mean_cost_usd = (
            sum(float(r["cost_usd"]) for r in priced_runs) / priced_n_runs
            if priced_n_runs > 0
            else None
        )
        priced_passed_count = sum(
            1
            for r in priced_runs
            if str(r.get("verification_status") or "").lower() == "passed"
        )
        cost_per_passing_patch_usd = (
            sum(float(r["cost_usd"]) for r in priced_runs) / priced_passed_count
            if priced_passed_count > 0
            else None
        )

        llm_vals = [
            float(r["llm_calls_count"])
            for r in g_runs
            if r.get("llm_calls_count") is not None
        ]
        tpl_vals = [
            float(r["tools_per_llm_call"])
            for r in g_runs
            if r.get("tools_per_llm_call") is not None
        ]
        bust_vals = [
            int(r["cache_bust_count"])
            for r in g_runs
            if r.get("cache_bust_count") is not None
        ]

        if version == "baseline":
            cost_delta_vs_baseline_pct, savings_vs_baseline_pct = None, None
        else:
            baseline_runs = groups.get((model, "baseline"), [])
            cost_delta_vs_baseline_pct, savings_vs_baseline_pct = (
                _matched_cohort_cost_delta(g_runs, baseline_runs)
            )

        if parent_version and (model, parent_version) in groups:
            cost_delta_vs_prev_version_pct, _ = _matched_cohort_cost_delta(
                g_runs, groups[(model, parent_version)]
            )
        else:
            cost_delta_vs_prev_version_pct = None

        arm_names = [str(r.get("arm") or "").lower() for r in g_runs if r.get("arm")]
        arm_name = arm_names[0] if arm_names else version

        entries.append(
            {
                "version": version,
                "arm": arm_name,
                "model": model,
                "hypothesis": meta.get("hypothesis"),
                "changes_from_prev": list(meta.get("changes_from_prev") or []),
                "parent_version": parent_version,
                "execution_strategy": meta.get("execution_strategy"),
                "task_ids": task_ids,
                "matched_baseline_task_ids": matched_baseline_task_ids,
                "n_runs": n_runs,
                "passed_count": passed_count,
                "pass_rate": pass_rate,
                "priced_n_runs": priced_n_runs,
                "mean_cost_usd": mean_cost_usd,
                "cost_per_passing_patch_usd": cost_per_passing_patch_usd,
                "mean_llm_calls": (sum(llm_vals) / len(llm_vals)) if llm_vals else None,
                "mean_cache_hit_ratio": _compute_group_cache_hit_ratio(
                    g_runs, cache_mode_by_model
                ),
                "mean_tools_per_call": (sum(tpl_vals) / len(tpl_vals))
                if tpl_vals
                else None,
                "total_cache_busts": sum(bust_vals) if bust_vals else None,
                "cost_delta_vs_baseline_pct": cost_delta_vs_baseline_pct,
                "savings_vs_baseline_pct": savings_vs_baseline_pct,
                "cost_delta_vs_prev_version_pct": cost_delta_vs_prev_version_pct,
            }
        )

    return {
        "has_data": bool(entries),
        "versions": entries,
        "contracts": contracts_list,
    }


_JSON_STANDARD_TYPES = frozenset((type(None), bool, int, float, str, list, dict))


def _json_values_equal(left: Any, right: Any) -> bool:
    """Compare JSON-serializable values with exact JSON type semantics."""
    left_type = type(left)
    right_type = type(right)
    if left_type is right_type:
        if left_type is str or left_type is int or left_type is bool or left is None:
            return left == right
        if left_type is float:
            if left == right:
                return left != 0.0 or math.copysign(1.0, left) == math.copysign(
                    1.0, right
                )
            return math.isnan(left) and math.isnan(right)
        if left_type is list:
            return len(left) == len(right) and all(
                _json_values_equal(a, b) for a, b in zip(left, right)
            )
        if left_type is dict:
            if len(left) != len(right):
                return False
            if all(type(k) is str for k in left) and all(type(k) is str for k in right):
                for key, left_val in left.items():
                    if key not in right or not _json_values_equal(left_val, right[key]):
                        return False
                return True
            return json.dumps(
                left, sort_keys=True, separators=(",", ":")
            ) == json.dumps(right, sort_keys=True, separators=(",", ":"))
    elif left_type in _JSON_STANDARD_TYPES and right_type in _JSON_STANDARD_TYPES:
        return False

    return json.dumps(left, sort_keys=True, separators=(",", ":")) == json.dumps(
        right, sort_keys=True, separators=(",", ":")
    )


def _normalize_task_run_refs(
    tasks: List[Dict[str, Any]],
    runs: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Reference top-level runs without losing task-specific fields or field absence."""
    runs_by_id = {
        run["id"]: run
        for run in runs
        if isinstance(run.get("id"), int) and not isinstance(run["id"], bool)
    }

    def _to_refs(items: List[Any]) -> List[Any]:
        refs: List[Any] = []
        for item in items:
            if isinstance(item, dict):
                run_id = item.get("id")
                if (
                    isinstance(run_id, int)
                    and not isinstance(run_id, bool)
                    and run_id in runs_by_id
                ):
                    original = runs_by_id[run_id]
                    changed = {
                        key: value
                        for key, value in item.items()
                        if key not in original
                        or not _json_values_equal(value, original[key])
                    }
                    removed = [key for key in original if key not in item]
                    refs.append(
                        [run_id, changed, removed] if changed or removed else run_id
                    )
                else:
                    refs.append(item)
            else:
                refs.append(item)
        return refs

    normalized: List[Dict[str, Any]] = []
    for task in tasks:
        if not isinstance(task, dict):
            normalized.append(task)
            continue
        task_copy = dict(task)
        arms = task.get("arms")
        if isinstance(arms, dict):
            arms_copy: Dict[str, Any] = {}
            for arm_name, arm_stats in arms.items():
                if isinstance(arm_stats, dict) and isinstance(
                    arm_stats.get("runs"), list
                ):
                    arm_copy = dict(arm_stats)
                    arm_copy["runs"] = _to_refs(arm_stats["runs"])
                    arms_copy[arm_name] = arm_copy
                else:
                    arms_copy[arm_name] = arm_stats
            task_copy["arms"] = arms_copy
        if isinstance(task.get("excluded_runs"), list):
            task_copy["excluded_runs"] = _to_refs(task["excluded_runs"])
        normalized.append(task_copy)
    return normalized


def build_data_payload(
    db_path: Optional[Path] = None,
    capture_policy: str = "approved",
) -> Dict[str, Any]:
    """Extract and structure data for the local dashboard using shared ledger helpers."""
    conn = ledger.get_connection(db_path)
    try:
        # Load pricing and runs once into an immutable snapshot with pre-validated provenance
        snapshot = ledger.LedgerSnapshot.from_connection(
            conn, capture_policy=capture_policy
        )
        pricing_rows = [dict(r) for r in snapshot.pricing_rows]

        # Fetch cumulative metrics via shared helper backed by the snapshot
        cum = ledger.cumulative_savings(
            snapshot=snapshot, capture_policy=capture_policy
        )

        # Working copies of all runs in id ASC order without task-prefix bias
        raw_runs = [dict(r) for r in snapshot.runs]

        ordered_models, hidden_models, show_if_recorded = _load_pricing_display_config()
        order_index = {m: idx for idx, m in enumerate(ordered_models)}
        recorded_models = {r["model"] for r in raw_runs if r.get("model")}
        simulator_pricing_rows = [
            p
            for p in pricing_rows
            if p.get("model") not in hidden_models
            or (
                p.get("model") in show_if_recorded and p.get("model") in recorded_models
            )
        ]
        simulator_pricing_rows.sort(
            key=lambda p: (
                0 if p.get("model") in order_index else 1,
                order_index.get(p.get("model"), 0),
                p.get("model", ""),
            )
        )

        # Process each run through shared eligibility and accounting
        task_pairs: Dict[Tuple[str, str], Dict[int, Dict[str, Any]]] = {}
        processed_runs: List[Dict[str, Any]] = []

        for idx, r in enumerate(raw_runs):
            raw_proxy = snapshot.runs[idx]
            is_row_partial = (r.get("cost_status") == "incomplete") or (
                isinstance(r.get("exclusion_reasons"), str)
                and "partial_telemetry" in r["exclusion_reasons"]
            )
            cost_info = ledger.calculate_cost_detailed(
                r["input_tokens"],
                r["cache_read_tokens"],
                r["output_tokens"],
                r["model"],
                thinking_tokens=r.get("thinking_tokens"),
                snapshot=snapshot,
                is_simulation=bool(r.get("is_simulation", 0)),
                is_partial=is_row_partial,
            )
            if r.get("cost_status") in ("unavailable", "incomplete"):
                pass
            else:
                r["cost_status"] = cost_info["cost_status"]

            if r.get("cost_usd") is None:
                r["cost_usd"] = cost_info["cost_usd"]

            r["source_kind"] = r.get("source_kind") or "unknown"
            r["evidence_status"] = r.get("evidence_status") or "unverified"

            prov = (
                snapshot.get_provenance(raw_proxy)
                if (
                    r["source_kind"] == raw_proxy.get("source_kind")
                    and r["evidence_status"] == raw_proxy.get("evidence_status")
                )
                else None
            )
            elig = ledger.evaluate_run_eligibility(
                r,
                capture_policy=capture_policy,
                provenance=prov,
            )
            r["is_eligible"] = elig["is_eligible"]
            r["is_comparison_eligible"] = elig["is_comparison_eligible"]
            r["reporting_category"] = elig["category"]
            r["exclusion_reasons"] = elig["exclusion_reasons"]
            r["_provenance_valid"] = elig["provenance_valid"]
            r["_is_cost_complete"] = elig["is_cost_complete"]

            pre_sanitized = (
                snapshot.get_sanitized_fields(raw_proxy)
                if (
                    r.get("evidence_ref") == raw_proxy.get("evidence_ref")
                    and r.get("notes") == raw_proxy.get("notes")
                )
                else None
            )
            public_r = ledger.to_public_run(r, pre_sanitized=pre_sanitized)
            processed_runs.append(public_r)

            # Only pair eligible measured runs for timeline (requires comparison eligibility)
            if (
                r.get("is_comparison_eligible")
                and not r.get("is_simulation")
                and r["cost_usd"] is not None
            ):
                tid = r["task_id"]
                mdl = r["model"]
                ridx = r["run_index"]
                arm = r["arm"].lower()
                task_pairs.setdefault((tid, mdl), {}).setdefault(ridx, {})[arm] = r

        models_per_tid: Dict[str, set] = {}
        for tid, mdl in task_pairs:
            models_per_tid.setdefault(tid, set()).add(mdl)

        # Build timeline for cumulative savings curve using only qualifying measured runs
        timeline: List[Dict[str, Any]] = []
        cumulative_saved = 0.0
        step = 1

        for tid, mdl in sorted(task_pairs):
            multi_mdl = len(models_per_tid.get(tid, set())) > 1
            for ridx in sorted(task_pairs[(tid, mdl)]):
                arms = task_pairs[(tid, mdl)][ridx]
                gov_arm = _governed_key(arms)
                if not gov_arm:
                    for k in arms:
                        if k != "baseline":
                            gov_arm = k
                            break
                if "baseline" in arms and gov_arm and gov_arm in arms:
                    b_cost = arms["baseline"]["cost_usd"]
                    g_cost = arms[gov_arm]["cost_usd"]
                    delta = b_cost - g_cost
                    cumulative_saved += delta
                    timeline.append(
                        {
                            "step": step,
                            "label": f"{tid} ({mdl}) Run {ridx}"
                            if multi_mdl
                            else f"{tid} Run {ridx}",
                            "task_id": tid,
                            "model": mdl,
                            "run_index": ridx,
                            "governed_arm": gov_arm,
                            "timestamp": arms[gov_arm]["timestamp"],
                            "baseline_cost_usd": b_cost,
                            "icm_cost_usd": g_cost,
                            "delta_saved_usd": delta,
                            "cumulative_savings_usd": cumulative_saved,
                        }
                    )
                    step += 1

        # Multi-model cascade
        cascade: List[Dict[str, Any]] = []
        cascade_by_model = ledger.batch_cascade_savings(
            snapshot=snapshot,
            model_ids=[p["model"] for p in simulator_pricing_rows],
            capture_policy=capture_policy,
        )
        for p in simulator_pricing_rows:
            m = p["model"]
            m_cum = cascade_by_model[m]
            cascade.append(
                {
                    "model": m,
                    "is_simulation": True,
                    "counter_semantics_qualification": m_cum.get(
                        "counter_semantics_qualification"
                    ),
                    "input_usd_per_mtok": p["input_usd_per_mtok"],
                    "cache_read_usd_per_mtok": p["cache_read_usd_per_mtok"],
                    "output_usd_per_mtok": p["output_usd_per_mtok"],
                    "pricing_mode": p.get("pricing_mode"),
                    "provider_note": p.get("provider_note"),
                    "total_baseline_cost_usd": m_cum["total_baseline_cost_usd"],
                    "total_icm_cost_usd": m_cum["total_icm_cost_usd"],
                    "cumulative_savings_usd": m_cum["cumulative_savings_usd"],
                    "cumulative_savings_percent": m_cum["cumulative_savings_percent"],
                    "cost_per_mtok_baseline": m_cum["cost_per_mtok_baseline"],
                    "cost_per_mtok_icm": m_cum["cost_per_mtok_icm"],
                    "savings_usd_per_mtok": m_cum["savings_usd_per_mtok"],
                    "projected_savings_10m": m_cum["projected_savings_10m"],
                    "projected_savings_100m": m_cum["projected_savings_100m"],
                    "projected_savings_1b": (m_cum["savings_usd_per_mtok"] * 1000.0)
                    if m_cum["savings_usd_per_mtok"] is not None
                    else None,
                    "source_url": p.get("source_url", ""),
                }
            )

        has_data = bool(cum.get("has_measured_data", False))
        is_demo_report = bool(cum.get("is_demo_report", False))
        if not is_demo_report and not has_data and len(processed_runs) > 0:
            is_demo_report = True

        # Generate shared campaign report if possible (EXP-01)
        campaign_rep = None
        try:
            campaign_rep = campaign.generate_campaign_report(
                snapshot=snapshot,
                strict_manifest=False,
                capture_policy=capture_policy,
            )
            if campaign_rep and campaign_rep.get("is_demo_report"):
                is_demo_report = True
        except Exception:
            campaign_rep = None

        ops_block = build_operational_block()
        priced_runs_total = sum(
            1 for r in processed_runs if r.get("cost_usd") is not None
        )
        headline_block = build_headline_block(
            cum.get("tasks", []),
            cum,
            operational=ops_block,
            total_runs=len(processed_runs),
            priced_runs=priced_runs_total,
        )
        declared_benchmarks = build_declared_benchmarks(
            cum.get("tasks", []), processed_runs
        )

        quality_block = None
        try:
            from evaluate_all_quality import evaluate_all

            try:
                q_rep = (
                    evaluate_all(db_path=db_path)
                    if db_path is not None
                    else evaluate_all()
                )
            except TypeError:
                q_rep = evaluate_all()
            outlines = _build_multi_file_outlines(cum.get("tasks", []))
            tool_errors = _compute_db_tool_errors(raw_runs)
            quality_block = {
                "has_data": bool(q_rep.get("tasks")),
                "tasks": q_rep["tasks"],
                "quality_ci": q_rep["quality_ci"],
                "multi_file_outlines": outlines,
                "tool_errors": tool_errors,
            }
        except Exception:
            quality_block = None

        iteration_lineage = build_iteration_lineage(raw_runs, pricing_rows)

        cumulative_summary = {k: v for k, v in cum.items() if k != "tasks"}
        campaign_summary = (
            {
                k: v
                for k, v in campaign_rep.items()
                if k not in ("all_attempts", "by_task")
            }
            if isinstance(campaign_rep, dict)
            else campaign_rep
        )

        payload = {
            "schema_version": "1.0",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "build_identity": get_build_identity(),
            "has_data": has_data,
            "is_demo_report": is_demo_report,
            "is_simulation": False,
            "headline": headline_block,
            "declared_benchmarks": declared_benchmarks,
            "cumulative": cumulative_summary,
            "tasks": cum.get("tasks", []),
            "runs": processed_runs,
            "timeline": timeline,
            "pricing": simulator_pricing_rows,
            "cascade": cascade,
            "operational": ops_block,
            "quality_rubric": quality_block,
            "campaign": campaign_summary,
            "iteration_lineage": iteration_lineage,
        }
        sanitized = sanitize_export_payload(payload)
        sanitized = {
            **sanitized,
            "tasks": _normalize_task_run_refs(sanitized["tasks"], sanitized["runs"]),
        }
        return sanitized
    finally:
        conn.close()


def export_data(
    output_file: Path = OUTPUT_PATH,
    db_path: Optional[Path] = None,
    capture_policy: str = "approved",
) -> Path:
    """Export the payload to static data.json."""
    # The reviewed historical projection is deliberately not a DB regeneration.
    # Prevent accidental overwrite until the original source receipts are reconciled.
    if output_file.resolve() == OUTPUT_PATH.resolve() and output_file.is_file():
        current = json.loads(output_file.read_text(encoding="utf-8"))
        if carries_cost_review(current):
            raise ValueError(
                "Active historical cost review: export to a separate output path for reconciliation; "
                "do not overwrite the published review snapshot."
            )
    output_file.parent.mkdir(parents=True, exist_ok=True)
    data = build_data_payload(db_path=db_path, capture_policy=capture_policy)
    raw_json = json.dumps(data, separators=(",", ":"))
    with open(output_file, "w", encoding="utf-8") as f:
        f.write(raw_json)
    print(
        f"✓ Dashboard data exported to: {output_file} ({len(data['runs'])} runs, {len(data['tasks'])} tasks)"
    )
    return output_file


def main():
    # Allow env-var overrides for CI / test isolation
    env_out = os.environ.get("AI_LAB_OUTPUT_PATH")
    env_db = os.environ.get("AI_LAB_DB_PATH")

    out_path = (
        Path(env_out)
        if env_out
        else (Path(sys.argv[1]) if len(sys.argv) > 1 else OUTPUT_PATH)
    )
    db_path = Path(env_db) if env_db else (WORKSPACE_ROOT / "data" / "usage.db")

    # In CI, data/usage.db may not exist (it's gitignored).
    # The committed data.json snapshot is used directly; skip export gracefully.
    if not db_path.exists():
        if out_path.resolve() == OUTPUT_PATH.resolve() and out_path.is_file():
            current = json.loads(out_path.read_text(encoding="utf-8"))
            if carries_cost_review(current):
                print(
                    f"Active historical cost review: preserving reviewed snapshot: {out_path}"
                )
                return
        if out_path.exists() and not env_out:
            # Real output path exists and no override: preserve committed snapshot
            print(f"✓ No database found — using committed snapshot: {out_path}")
        else:
            # Emit a minimal valid placeholder so the dashboard renders without errors
            out_path.parent.mkdir(parents=True, exist_ok=True)
            placeholder = {
                "schema_version": "1.0",
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "build_identity": get_build_identity(),
                "has_data": False,
                "is_demo_report": True,
                "is_simulation": False,
                "cumulative": {
                    "tasks_evaluated": 0,
                    "total_runs": 0,
                    "has_measured_data": False,
                    "is_demo_report": True,
                },
                "tasks": [],
                "runs": [],
                "timeline": [],
                "pricing": [],
                "cascade": [],
                "operational": {"has_data": False, "runs": [], "tasks": []},
                "iteration_lineage": {
                    "has_data": False,
                    "versions": [],
                    "contracts": [],
                },
            }
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(json.dumps(placeholder, separators=(",", ":")))
            print(f"✓ No database — wrote empty placeholder: {out_path}")
        return

    export_data(out_path, db_path=db_path)


if __name__ == "__main__":
    main()
