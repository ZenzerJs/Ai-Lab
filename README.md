<div align="center">

# 🧪 Ai-Lab

**Does giving an AI coding agent a structured workflow actually save tokens and prevent mistakes—or just add extra steps?**

[![CI](https://github.com/ZenzerJs/Ai-Lab/actions/workflows/ci.yml/badge.svg)](https://github.com/ZenzerJs/Ai-Lab/actions/workflows/ci.yml)
[![Dashboard](https://img.shields.io/badge/Dashboard-Live_on_GitHub_Pages-8B73E6?logo=githubpages&logoColor=white)](https://zenzerjs.github.io/Ai-Lab/)
[![Python](https://img.shields.io/badge/Python-Research_Tooling-3776AB?logo=python&logoColor=white)](requirements.txt)
[![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)](dashboard/package.json)
[![OKF](https://img.shields.io/badge/Knowledge-OKF_v0.2-8672DA)](docs/SPEC-VERSIONS.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-5470A6)](LICENSE)

**[Open live dashboard](https://zenzerjs.github.io/Ai-Lab/)** · **[Test campaign playbook](experiments/ICM-v3-TEST-CAMPAIGN.md)**

<img src="docs/images/screenshot.jpg" alt="Ai-Lab interactive research dashboard" width="900" />

<sub>Research dashboard built from the checked-in trial snapshot.</sub>

</div>

---

## 💡 What Is Ai-Lab?

When coding agents work on multi-file bugs, a plain prompt often burns tokens re-reading files or guessing edits. Adding structure (**Interpretable Context Methodology**, or **ICM**) can keep agents focused—but extra planning turns also cost money.

Ai-Lab measures that tradeoff directly by running the **same coding tasks** on the **same model** with different workflows, then grading patches against tests outside the task worktree:

- **Same task, same model:** Baseline prompts run head-to-head against governed ICM contracts in randomized order.
- **Separate grading:** Graded patches face unit and invariant tests outside the task worktree. Timeouts can end without a grade.
- **Accounting:** Usage-based dollar estimates, unpriced attempts and simulations are labeled separately.

---

## 🧭 The ICM Versions at a Glance

Ai-Lab evolves its workflow contracts step by step and plots every version on a **Cost vs. Pass Rate** chart:

| Version | What changed | Best suited for |
|---|---|---|
| **Baseline** | Plain task prompt with no ICM rules. | Reference anchor for every task. |
| **ICM v1** | Full 5-stage pipeline (`intake → plan → exec → verify → retro`) with written stage files. | Original baseline governance study. |
| **ICM-Lite** | Collapses all 5 stages into one compact contract. | Small single-file fixes (`<150 LOC`). |
| **ICM v2** | Removes stage-file paperwork and injects a compact AST symbol map. | Reducing unnecessary file-read turns. |
| **ICM v3** | Enforces a 3-turn batch-first cadence with a cache-stable repo prefix. | Medium-to-large multi-file tasks (`13–50` files). |
| **ICM Staged** | Splits read-only planning and fresh-context execution into two sessions. | Large repositories (`>50` files) to shed exploration bloat. |

---

## 📊 What the Data Shows So Far

The [committed dashboard snapshot](dashboard/public/data.json) contains **1,381 observations**: 1,371 labeled live and 10 imported, across 47 task IDs and 10 live model IDs. The dashboard's 166 series are task/model combinations, not 166 distinct tasks. Of the 1,381 observations, 757 have a numeric cost estimate. These are estimates from recorded usage and rate cards, not charges from a billing statement.

### What happened on the Neon benchmark?

Four fixed workflows ran on the same model. Excluding the 40-run pilot, the shared-timeout comparison has **333 observed attempts out of 336 planned** on 21 selected tasks. A timeout counts as a non-pass. Missing slots do not count as attempts.

| Workflow | Passed / attempted | Pass rate | Recorded estimated USD / pass | Attempts without cost |
|---|---:|---:|---:|---:|
| Baseline | 59/84 | 70.2% | $0.9278 | 8 |
| ICM-Lite | 65/83 | 78.3% | $0.7819 | 1 |
| ICM v3 | 63/83 | 75.9% | $0.5869 | 4 |
| ICM Staged | 65/83 | 78.3% | $0.7922 | 1 |

**v3 had the lowest recorded estimated cost per pass; Lite and Staged tied on observed pass rate.** The cost numerator sums known estimated costs from successes **and** failures, divided by the number of successes. Fourteen timed-out attempts have unknown cost, so the ordering is not a claim about total billed spend. The ordering on recorded estimated cost is the same on the 81 complete four-arm blocks.

The offline `auto-v3` router selected recorded outcomes from these same four workflows: 66/83 passes (79.5%). It was **not** run as a fifth arm. These results describe this model and selected fixtures, not arbitrary repositories. The dashboard's separate 31.0% pooled cost decrease compares 149 matched priced pairs across 80 task/model series; the per-series mean decrease is 3.9%. Neither is the Neon-only effect.

[Recalculate Neon denominators, missing cells, clustered intervals and router selections](scripts/report_neon_campaign.py) locally with `python scripts/report_neon_campaign.py` after installing `requirements.txt`. It reads the published snapshot, manifests and fixture metadata; it does not call a provider or certify raw evidence provenance. For publication, follow the [original source-ledger receipt guide](docs/NEON_SOURCE_RECEIPT.md).

---

## 🏗️ How Experiments Run

```mermaid
flowchart LR
    T["Task & Model"] --> R["Campaign Runner"]
    R --> B["Baseline Arm<br/>(plain prompt)"]
    R --> G["Governed Arm<br/>(ICM v1 / Lite / v2 / v3 / Staged)"]
    B --> E["Isolated Evaluator<br/>(hidden tests)"]
    G --> E
    E --> D["SQLite Ledger → Dashboard JSON"]
```

1. **Plan:** `scripts/campaign.py plan-batch` generates a SHA-256 content-hashed manifest with randomized arm order.
2. **Isolate:** `scripts/runner.py` creates a fresh disposable worktree per run with evaluator files kept outside the task workspace. Worktree separation is not an OS security boundary.
3. **Verify:** An independent evaluator grades the saved patch and logs tokens, cache reads, tool calls, and pass/fail status to SQLite (`data/usage.db`).
4. **Publish:** `dashboard/build_data.py` exports the sanitized snapshot to `dashboard/public/data.json`.

---

## 🚀 Quickstart

### 1. View the dashboard locally (no API keys needed)

```bash
git clone https://github.com/ZenzerJs/Ai-Lab.git
cd Ai-Lab/dashboard
npm ci
npm run dev
```

Open [http://localhost:5173](http://localhost:5173). It loads the checked-in `dashboard/public/data.json` snapshot.

### 2. Run the offline verification suite

From the repository root:

```bash
python -m pip install -r requirements.txt
python -m pytest tests/unit/ -v --tb=short
python scripts/lint_frontmatter.py
```

### 3. Run new `icm_v3` / `icm_staged` test batches

Follow [`experiments/ICM-v3-TEST-CAMPAIGN.md`](experiments/ICM-v3-TEST-CAMPAIGN.md) for copy-paste local CLI commands (to hydrate `data/usage.db` and run matched `icm_v3` / `icm_staged` batches on `gemini-4-argon-low`, `gemini-4-hydrogen-low`, and `gemini-3.8-flash-low`) as well as prompts for ChatGPT Codex and Devin/Neon.

> [!CAUTION]
> Experiment runners clone, reset, and delete temporary worktrees during isolation. **Never run live trials against a working checkout with uncommitted edits.**

---

## 📁 Repository Layout

```text
Ai-Lab/
├── contracts/                  # Versioned ICM contracts & SHA-256 registry (v1, lite, v2, v3, staged)
├── benchmarks/                 # 40 multi-file coding suites (BENCH-001..BENCH-040)
├── experiments/                # Legacy EXP tasks, NDJSON evidence logs, & test campaign playbook
├── scripts/                    # Experiment runner, campaign planner, AST repo map, SQLite ledger & hydrator
├── dashboard/                  # React 18 + TypeScript research UI (Overview, Experiments, Analytics, Simulator, Sandboxes, Ledger)
├── docs/                       # OKF v0.2 knowledge base, architecture overview & findings
├── tasks/                      # ICM stage contracts & audit records
└── tests/                      # Python unit, integration, and Playwright browser regression suites
```

---

## 📚 Deep-Dive Docs

- [Architecture overview](docs/concepts/architecture-overview.md) — Runner isolation, AST navigation, and telemetry schema
- [ICM break-even analysis](docs/concepts/icm-breakeven-analysis.md) — Why small tasks pay overhead and multi-file tasks save tokens
- [Quality benchmark findings](docs/concepts/quality-benchmark-findings.md) — 5-dimension rubric scoring and blind evaluation details
- [ICM v3 & Staged test campaign](experiments/ICM-v3-TEST-CAMPAIGN.md) — Priority runs, local commands, and Codex/Neon prompts

<div align="center">

*Built by [@ZenzerJs](https://github.com/ZenzerJs) · [MIT License](LICENSE)*

</div>
