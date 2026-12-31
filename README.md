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

<a href="https://zenzerjs.github.io/Ai-Lab/"><img src="docs/images/screenshot.jpg" alt="Ai-Lab dashboard comparing verified pass rates for ICM-Lite, ICM v3 and ICM Staged against matched baselines" width="1000" /></a>

<sub>December 31, 2026 snapshot · 1,602 runs · 47 tasks · 11 models</sub>

</div>

---

## 💡 What Is Ai-Lab?

A coding agent can spend tokens rereading files or planning an edit. Which use of those tokens pays off? Ai-Lab compares a plain prompt with several versions of the **Interpretable Context Methodology (ICM)** on the same tasks and models. Each trial runs in an isolated workspace. A separate evaluator checks the result.

### Explore the dashboard

| Question | Where to look |
| --- | --- |
| Which workflows pass more often for the same task and model? | [Overview](https://zenzerjs.github.io/Ai-Lab/#overview) compares each workflow with its matched baseline. |
| How do two models compare? | Choose **Explore models** on Overview. Select a matrix cell to inspect a workflow, compare two models on shared tasks in **Head-to-head**, or follow a version in **Evolution**. |
| What happened on a particular task? | [Experiments](https://zenzerjs.github.io/Ai-Lab/#tasks) breaks down individual runs and rubric scores. |
| What changed between campaigns? | Open **Compare campaigns** in [Deep analytics](https://zenzerjs.github.io/Ai-Lab/#analytics). Choose two campaign IDs and compare all tasks, their shared tasks or one benchmark. |
| How consistent is a difference? | [Deep analytics](https://zenzerjs.github.io/Ai-Lab/#analytics) lets you inspect paired changes and exploratory 95% intervals. Use the histograms and correlation grid to explore run measurements within a pricing scope. |
| How would different prices affect spend? | [Model simulator](https://zenzerjs.github.io/Ai-Lab/#simulator) applies saved rates to recorded token counts. It makes no model calls. |
| What did the agents build? | [Sandboxes](https://zenzerjs.github.io/Ai-Lab/#sandboxes) lets you try the artifacts and switch between versions. |
| Can I inspect the source records? | [Evidence ledger](https://zenzerjs.github.io/Ai-Lab/#audit) has compact rows for scanning. Choose **Inspect** beside a run ID to see token and cache usage, or export the filtered records as JSON. |

---

## 🧭 The ICM Versions at a Glance

The Pareto frontier shows which versions achieve a given pass rate at the lowest recorded cost. For unpriced models, it uses average tool calls instead. Add a second model to compare plots on shared scales. Larger circles indicate more runs. Zoom in and select a point to pin its details.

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

The [December 31 snapshot](dashboard/public/data.json) contains **1,602 runs across 47 tasks and 11 models**. Of those, 1,592 are live trials and 10 are archived imports. USD estimates cover 978 runs (61.0%). The remaining 624 still contribute to quality and usage analyses where measurements are available.

The latest 221 live runs added 189 verified passes and $115.60 in estimated spend. Gemini 4 Neon High accounted for 143 runs and $110.45. See the [review of BENCH-024, 026 and 031](docs/concepts/neon-high-review.md) for grading ambiguities that affect the interpretation of 20 failed attempts.

### Campaign coverage

The exporter records campaign IDs for 820 live runs across 31 campaigns. The comparison excludes the other 772 live runs. Selecting shared tasks aligns task IDs only. Models, workflows and repetitions can still differ.

### What counts as a Neon trial?

The `gemini-4-neon` row includes 40 pilot runs across 10 tasks and 333 nonpilot runs across 21 tasks (23 distinct tasks combined). In the nonpilot group, baseline passed 59/84 attempts, ICM-Lite 65/83, ICM v3 63/83 and ICM Staged 65/83. Fourteen attempts timed out without a cost estimate; their spend is unknown, not zero. Neon High and Neon Devin are separate model rows.

The dashboard’s [auto-v3 comparison](dashboard/src/lib/suites.ts) asks which of those workflows the router would have selected on each task. It reuses recorded runs; no fifth arm ran for this comparison. These counts can be checked in the [exported snapshot](dashboard/public/data.json). Checking the export does not independently verify the original SQLite ledger.

### Verified pass rates

Each row includes live runs for task and model combinations where both the workflow and baseline ran. The baseline changes from row to row because each workflow covered a different mix of tasks and models.

| Workflow | Matched task and model combinations | Workflow passes | Baseline passes | Difference |
| --- | ---: | ---: | ---: | ---: |
| ICM-Lite | 91 | 181/217 | 170/213 | +3.6 pp |
| ICM v3 | 115 | 184/237 | 174/229 | +1.7 pp |
| ICM Staged | 101 | 171/212 | 162/213 | +4.6 pp |

Differences are in percentage points. For a comparison that also matches repetition and evaluator, use [Deep analytics](https://zenzerjs.github.io/Ai-Lab/#analytics). For a separate assessment of design, accessibility and structure, see the [quality rubric study](docs/concepts/quality-benchmark-findings.md).

### Estimated cost on matched passing pairs

Across **192 matched pairs** where both attempts passed and had USD estimates, the governed workflows cost an estimated **`$45.70` versus `$67.49` for baseline (32.3% lower)**. Giving each task/model series equal weight yields **8.9% lower** estimated cost. That gap reflects how much the pooled figure depends on which series account for the most spend.

The pairs span 108 task/model series and 37 distinct tasks. They include 77 `icm`, 114 `icm_v3` and one `icm_lite` pair. The exporter takes the last record for repeated arm/repetition keys in six series, replacing nine earlier rows. Failed, unmatched, unpriced and unselected attempts fall outside this comparison. These estimates describe the selected pairs and cannot predict savings on a new workload.

The cumulative timeline selects a governed arm for each repetition. Its 197 pairs show $22.20 in estimated savings. The headline selects an arm for each series and shows $21.79 across 192 pairs.

### Live runs by model

| Model | Live runs | Verified passes | Runs with USD estimates |
| --- | ---: | ---: | ---: |
| `gemini-4-neon` | 373 | 280 | 350 |
| `swe-2-max-lightning` | 350 | 242 | 0 |
| `gemini-4-neon-devin` | 190 | 128 | 0 |
| `gemini-4-hydrogen-low` | 233 | 200 | 233 |
| `gemini-4-neon-high` | 143 | 113 | 143 |
| `gemini-4-argon-low` | 73 | 66 | 73 |
| `gemini-3.8-flash-low` | 70 | 56 | 70 |
| `claude-fable-5-2-devin` | 60 | 42 | 0 |
| `claude-sonnet-5-5-low` | 49 | 47 | 49 |
| `gpt-6.2-sol` | 33 | 24 | 33 |
| `gpt-6-luna` | 18 | 9 | 17 |
| **Total** | **1,592** | **1,207** | **968** |

The 10 archived imports also have USD estimates. Runs without a price are excluded from cost totals.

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

1. **Plan:** `scripts/campaign.py plan-batch` randomizes the order of the arms and records a SHA-256 integrity hash of the plan.
2. **Isolate:** [`scripts/runner.py`](scripts/runner.py) copies the task snapshot into a disposable workspace with its own Git history by default. Hidden evaluator files stay outside that workspace. This separation is not an OS-level sandbox.
3. **Verify:** An independent evaluator grades the saved patch and logs tokens, cache reads, tool calls, and pass/fail status to SQLite (`data/usage.db`).
4. **Publish:** `dashboard/build_data.py` exports the sanitized snapshot to `dashboard/public/data.json`.

---

## 🚀 Quickstart

### 1. View the dashboard locally (no API keys needed)

CI uses Node.js 22. From a fresh clone, install the dashboard dependencies and start Vite:

```bash
git clone https://github.com/ZenzerJs/Ai-Lab.git
cd Ai-Lab
npm --prefix dashboard ci
npm --prefix dashboard run dev
```

Open [http://localhost:5173](http://localhost:5173). It loads the checked-in `dashboard/public/data.json` snapshot.

### 2. Run the offline verification suite

From the repository root, use Python 3.11 and Node.js 22 to match CI. If you skipped the dashboard quickstart, run `npm --prefix dashboard ci` first.

```bash
python -m pip install -r requirements.txt
python scripts/filter_output.py -- python -m pytest tests/unit/ tests/integration/ -q --tb=short
python scripts/filter_output.py -- python scripts/lint_frontmatter.py
python scripts/filter_output.py -- npm --prefix dashboard test
```

On Windows, use `npm.cmd` in the last command. The router test can exercise link containment without administrator privileges. Linux CI also checks the native symlink, ownership and permission behavior.

### 3. Run new `icm_v3` / `icm_staged` test batches

The [test campaign playbook](experiments/ICM-v3-TEST-CAMPAIGN.md) shows how to hydrate a local ledger and run matched CLI batches. Unlike the dashboard and offline checks, live batches call model providers and may incur charges. The playbook’s coverage table describes an earlier 802-run snapshot; use the [current export](dashboard/public/data.json) to decide what to run next.

> [!CAUTION]
> Experiment runners clone, reset, and delete temporary worktrees during isolation. **Never run live trials against a working checkout with uncommitted edits.**

---

## 📁 Repository Layout

```text
Ai-Lab/
├── contracts/                  # Versioned ICM contracts & SHA-256 registry (v1, lite, v2, v3, staged)
├── benchmarks/                 # 40 isolated coding suites (BENCH-001..BENCH-040)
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
