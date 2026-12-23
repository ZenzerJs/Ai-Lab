"""
scripts/evaluate_all_quality.py - Full Benchmark Quality Sweep (EXP-001..EXP-011)

Audits existing EXP-001..EXP-008 artifacts + live EXP-009..EXP-011 builds using
the TSK-025 5-dimension rubric, blind A/B packet generator, and 95% bootstrap CIs.
"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import sqlite3
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.campaign import (  # noqa: E402
    score_workspace,
    prepare_blind_ab_packet,
    compute_quality_ci,
)
from scripts.complexity_router import ICM_LITE, ICM_STAGED, ICM_V2, ICM_V3  # noqa: E402


def _count_ndjson_errors(pattern: str) -> int:
    ev_dir = ROOT / "experiments" / "evidence"
    files = sorted(ev_dir.glob(pattern))
    if not files:
        return 0
    latest = files[-1]
    tool_states: Dict[int, str] = {}
    fallback_errs = 0
    for line in latest.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if obj.get("event") == "step_update":
            su = obj.get("step_update") or {}
            if su.get("step_type") == "tool":
                idx = su.get("step_index")
                state = su.get("state", "")
                if idx is not None:
                    tool_states[int(idx)] = state
                elif state == "ERROR":
                    fallback_errs += 1
    return fallback_errs + sum(1 for st in tool_states.values() if st == "ERROR")


def _load_db_verdicts(db_path: Optional[Path] = None) -> Dict[Tuple[str, str], bool]:
    """Read real verification_status verdicts per (task_id, arm_bucket) from usage DB."""
    target_db = Path(db_path) if db_path is not None else ROOT / "data" / "usage.db"
    if not target_db.is_file():
        return {}
    try:
        conn = sqlite3.connect(
            f"file:{target_db.resolve().as_posix()}?mode=ro", uri=True
        )
    except Exception:
        conn = sqlite3.connect(str(target_db))
    verdicts: Dict[Tuple[str, str], bool] = {}
    try:
        cur = conn.cursor()
        cur.execute("PRAGMA table_info(runs)")
        cols = {row[1] for row in cur.fetchall()}
        if not {"task_id", "arm", "verification_status"}.issubset(cols):
            return {}
        sim_filter = (
            "WHERE COALESCE(is_simulation, 0) = 0" if "is_simulation" in cols else ""
        )
        cur.execute(
            f"SELECT task_id, arm, verification_status FROM runs {sim_filter} ORDER BY id ASC"
        )
        for tid, arm, status in cur.fetchall():
            arm_l = (arm or "").lower()
            if arm_l == "baseline":
                bucket = "baseline"
            elif arm_l in (
                "icm",
                "icm-subagents",
                "governed",
                "delegation",
                ICM_LITE,
                ICM_V2,
                ICM_V3,
                ICM_STAGED,
            ):
                bucket = "governed"
            else:
                continue
            verdicts[(tid, bucket)] = status == "passed"
    except Exception:
        return {}
    finally:
        conn.close()
    return verdicts


def _run_pytest_target(
    target: Path, cwd: Path, pythonpath: Optional[Path] = None
) -> bool:
    """Run pytest on an explicit file or test directory without mutating caches."""
    if not target.exists():
        return False
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if pythonpath is not None:
        env["PYTHONPATH"] = str(pythonpath)
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                str(target),
                "-q",
                "-p",
                "no:cacheprovider",
            ],
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _count_html_a11y_gaps(html_path: Path) -> int:
    if not html_path.is_file():
        return 2
    text = html_path.read_text(encoding="utf-8", errors="replace")
    gaps = 0
    if "<main" not in text:
        gaps += 1
    if "aria-" not in text and 'role="' not in text:
        gaps += 1
    if "focus" not in text and "tabindex" not in text:
        gaps += 1
    return gaps


def evaluate_all(
    db_path: Optional[Path] = None, max_workers: Optional[int] = None
) -> dict:
    if max_workers is not None and max_workers < 1:
        raise ValueError("max_workers must be >= 1")

    paired_scores = []
    rows = []
    db_verdicts = _load_db_verdicts(db_path)

    # EXP-001..004: Backend Python benchmarks in src/ + live NDJSON evidence
    backend_map = [
        ("EXP-001", ["src/slugify.py", "src/test_slugify.py"]),
        ("EXP-002", ["src/rate_limiter.py", "src/test_rate_limiter.py"]),
        ("EXP-003", ["src/dead_code_finder.py", "src/test_dead_code_finder.py"]),
        ("EXP-004", ["src/retry_transport.py", "src/test_retry_transport.py"]),
    ]

    # EXP-005..008: Full-Stack / UI Sandbox builds (only dedicated sandboxes that exist)
    ui_map = [
        (
            "EXP-005",
            ROOT / "sandbox/vanilla/index.html",
            ROOT / "sandbox/governed/index.html",
        ),
        (
            "EXP-006",
            ROOT / "sandbox/exp006_vanilla/index.html",
            ROOT / "sandbox/exp006_governed/index.html",
        ),
        (
            "EXP-007",
            ROOT / "sandbox/exp007_vanilla/index.html",
            ROOT / "sandbox/exp007_governed/index.html",
        ),
        (
            "EXP-008",
            ROOT / "sandbox/exp008_vanilla/index.html",
            ROOT / "sandbox/exp008_governed/index.html",
        ),
    ]

    # EXP-009..011: Multi-file 6-8 file outlines in sandbox/multi_file_runs/
    mf_map = [
        ("EXP-009", "exp-009", "queue_engine/ui.html"),
        ("EXP-010", "exp-010", "kg_engine/viewer.html"),
        ("EXP-011", "exp-011", "gateway/console.html"),
    ]

    # Pre-collect all missing-DB pytest targets across EXP-001..004 and EXP-009..011
    pytest_jobs: List[Tuple[Tuple[str, str], Path, Path, Optional[Path]]] = []
    for tid, targets in backend_map:
        if (
            db_verdicts.get((tid, "baseline")) is None
            or db_verdicts.get((tid, "governed")) is None
        ):
            pytest_jobs.append((("backend", tid), ROOT / targets[1], ROOT, None))

    for tid, slug, _html_rel in mf_map:
        b_dir = ROOT / "sandbox" / "multi_file_runs" / f"{slug}_baseline"
        g_dir = ROOT / "sandbox" / "multi_file_runs" / f"{slug}_icm"
        if not (b_dir.is_dir() and g_dir.is_dir()):
            continue
        if db_verdicts.get((tid, "baseline")) is None and (b_dir / "tests").is_dir():
            pytest_jobs.append((("mf_baseline", tid), b_dir / "tests", b_dir, b_dir))
        if db_verdicts.get((tid, "governed")) is None and (g_dir / "tests").is_dir():
            pytest_jobs.append((("mf_governed", tid), g_dir / "tests", g_dir, g_dir))

    pytest_results: Dict[Tuple[str, str], bool] = {}
    if pytest_jobs:
        default_workers = min(len(pytest_jobs), os.cpu_count() or 4)
        worker_count = (
            default_workers
            if max_workers is None
            else min(len(pytest_jobs), max_workers)
        )
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [
                (key, executor.submit(_run_pytest_target, target, cwd, pythonpath))
                for key, target, cwd, pythonpath in pytest_jobs
            ]
            for key, future in futures:
                pytest_results[key] = bool(future.result())

    for tid, targets in backend_map:
        b_errs = _count_ndjson_errors(f"live_{tid}_baseline_*.ndjson")
        g_errs = _count_ndjson_errors(f"live_{tid}_icm_*.ndjson")
        b_mod = list(targets)
        g_mod = list(targets)

        b_passed = db_verdicts.get((tid, "baseline"))
        g_passed = db_verdicts.get((tid, "governed"))
        if b_passed is None or g_passed is None:
            src_passed = pytest_results[("backend", tid)]
            if b_passed is None:
                b_passed = src_passed
            if g_passed is None:
                g_passed = src_passed

        b_score = score_workspace(
            ROOT,
            target_files=targets,
            test_passed=bool(b_passed),
            lint_errors=b_errs,
            a11y_violations=None,
            modified_files=b_mod,
        )
        g_score = score_workspace(
            ROOT,
            target_files=targets,
            test_passed=bool(g_passed),
            lint_errors=g_errs,
            a11y_violations=None,
            modified_files=g_mod,
        )
        paired_scores.append((b_score, g_score))
        rows.append({"task_id": tid, "baseline": b_score, "governed": g_score})

    for tid, v_html, g_html in ui_map:
        if not (v_html.is_file() and g_html.is_file()):
            continue
        b_errs = _count_ndjson_errors(f"live_{tid}_baseline_*.ndjson")
        g_errs = _count_ndjson_errors(f"live_{tid}_icm_*.ndjson")
        b_a11y = _count_html_a11y_gaps(v_html)
        g_a11y = _count_html_a11y_gaps(g_html)
        b_mod = [
            p.relative_to(v_html.parent).as_posix()
            for p in sorted(v_html.parent.rglob("*"))
            if p.is_file()
        ]
        g_mod = [
            p.relative_to(g_html.parent).as_posix()
            for p in sorted(g_html.parent.rglob("*"))
            if p.is_file()
        ]
        b_passed = bool(db_verdicts.get((tid, "baseline"), False))
        g_passed = bool(db_verdicts.get((tid, "governed"), False))

        b_score = score_workspace(
            v_html.parent,
            target_files=["index.html"],
            test_passed=b_passed,
            lint_errors=b_errs,
            a11y_violations=b_a11y,
            modified_files=b_mod,
        )
        g_score = score_workspace(
            g_html.parent,
            target_files=["index.html"],
            test_passed=g_passed,
            lint_errors=g_errs,
            a11y_violations=g_a11y,
            modified_files=g_mod,
        )
        paired_scores.append((b_score, g_score))
        rows.append({"task_id": tid, "baseline": b_score, "governed": g_score})

    blind_packets = []
    for tid, slug, html_rel in mf_map:
        b_dir = ROOT / "sandbox" / "multi_file_runs" / f"{slug}_baseline"
        g_dir = ROOT / "sandbox" / "multi_file_runs" / f"{slug}_icm"
        if not (b_dir.is_dir() and g_dir.is_dir()):
            continue
        b_files = [
            p.relative_to(b_dir).as_posix()
            for p in b_dir.rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and ".pytest_cache" not in p.parts
        ]
        g_files = [
            p.relative_to(g_dir).as_posix()
            for p in g_dir.rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and ".pytest_cache" not in p.parts
        ]

        b_a11y = _count_html_a11y_gaps(b_dir / html_rel)
        g_a11y = _count_html_a11y_gaps(g_dir / html_rel)

        b_passed = db_verdicts.get((tid, "baseline"))
        if b_passed is None:
            b_passed = pytest_results.get(("mf_baseline", tid), False)
        g_passed = db_verdicts.get((tid, "governed"))
        if g_passed is None:
            g_passed = pytest_results.get(("mf_governed", tid), False)

        b_score = score_workspace(
            b_dir,
            target_files=b_files,
            test_passed=bool(b_passed),
            lint_errors=0,
            a11y_violations=b_a11y,
            modified_files=b_files,
        )
        g_score = score_workspace(
            g_dir,
            target_files=g_files,
            test_passed=bool(g_passed),
            lint_errors=0,
            a11y_violations=g_a11y,
            modified_files=g_files,
        )
        paired_scores.append((b_score, g_score))
        rows.append({"task_id": tid, "baseline": b_score, "governed": g_score})

        b_bundle = "\n".join(
            f"--- a/{f}\n" + (b_dir / f).read_text(encoding="utf-8", errors="replace")
            for f in sorted(b_files)
            if f.endswith(".py")
        )
        g_bundle = "\n".join(
            f"--- a/{f}\n" + (g_dir / f).read_text(encoding="utf-8", errors="replace")
            for f in sorted(g_files)
            if f.endswith(".py")
        )
        blind_packets.append(
            prepare_blind_ab_packet("CAMPAIGN-TSK027", tid, b_bundle, g_bundle, seed=42)
        )

    ci_summary = compute_quality_ci(paired_scores, seed=42, iterations=1000)
    return {
        "tasks": rows,
        "quality_ci": ci_summary,
        "blind_packets_count": len(blind_packets),
    }


if __name__ == "__main__":
    report = evaluate_all()
    out_path = ROOT / "artifacts" / "quality_benchmark_report.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    for r in report["tasks"]:
        b = r["baseline"]
        g = r["governed"]
        print(
            f"{r['task_id']}: Baseline={b['total']}/{b['max_possible']} ({b['normalized_pct']}%) | ICM={g['total']}/{g['max_possible']} ({g['normalized_pct']}%) | Delta={round(g['normalized_pct'] - b['normalized_pct'], 1):+}%"
        )
    print("95% Bootstrap CI Summary:", json.dumps(report["quality_ci"], indent=2))
