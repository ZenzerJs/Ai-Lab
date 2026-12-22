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

<sub>Published research dashboard built from verified trial snapshots.</sub>

</div>

---

## 💡 What Is Ai-Lab?

When coding agents work on multi-file bugs, a plain prompt often burns tokens re-reading files or guessing edits. Adding structure (**Interpretable Context Methodology**, or **ICM**) can keep agents focused—but extra planning turns also cost money.

Ai-Lab measures that tradeoff directly by running the **same coding tasks** on the **same model** with different workflows, then grading every patch in a clean sandbox:

- **Same task, same model:** Baseline prompts run head-to-head against governed ICM contracts in randomized order.
- **Hidden automated grading:** Every trial is checked against isolated unit and invariant tests after the run finishes.
- **Honest accounting:** Real API dollar estimates stay strictly separated from unpriced cohorts and rate-card simulations.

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

The December 4, 2026 snapshot ([`dashboard/public/data.json`](dashboard/public/data.json)) records **1,008 runs across 41 tasks and 9 models** (`998` live attempts + `10` archived imported runs, spanning `34` automated `BENCH-*` suites and `EXP-001`..`EXP-007`).

### Key takeaways

1. **Pooled cost falls 5.6%, but the equal-weight task-model average shows higher costs:** Across `90` matched priced pairs in `62` task-model cohorts (6 models), Baseline estimated spend was **`$10.2828`** vs. **`$9.7093`** for governed runs (savings **`$0.5735`**, `95% bootstrap CI: -3.9% to +14.6%` savings). The equal-weight macro-average is **`-4.5%` savings** (+4.5% cost). The pooled CI includes zero; neither the headline nor its CI establishes a general cost reduction. This is a mixed-arm comparison, not a v1-only result.
2. **`ICM v3` remains cheaper per run on Flash:** Across `16` live attempts on `gemini-3.8-flash-low`, `ICM v3` averaged **`$0.0593/run`** (`$0.0863/pass`, `11/16` passes) compared to **`$0.1235/run`** (`$0.1560/pass`, `19/24` passes) for Baseline. These are descriptive all-attempt arm averages, not a matched-pair comparison.
3. **Codex costs are now included and corrected:** [PR #48](https://github.com/ZenzerJs/Ai-Lab/pull/48) added 51 attempts (33 Sol, 18 Luna) to the preceding 957-run snapshot. Sol recorded `24/33` passes and **`$2.704142`** estimated cost; Luna recorded `9/18` passes and **`$0.182218`** across 17 priced attempts (one timeout with no captured usage or cost). Reasoning tokens are already included in Codex output tokens; removing the duplicate reasoning charge changed 47 of 50 priced run estimates, reducing estimated costs by `$0.057937` in total (`$0.037530` Sol, `$0.020407` Luna), to **`$2.886360`**.
4. **Quality & scope hygiene improved in paired audits:** On the retrospective 5-dimension rubric (`TSK-025`..`TSK-027`), governed runs scored higher on Design/A11y and structure; see [quality findings](docs/concepts/quality-benchmark-findings.md) and [break-even analysis](docs/concepts/icm-breakeven-analysis.md).

### Comparison scope and savings

- `407` runs have recorded USD estimates (397 live, 10 imported); `322` runs are comparison-eligible (97 Baseline, 225 governed). The other `686` remain visible but are excluded from measured comparisons, including imported, unpriced, failed or otherwise ineligible attempts. The headline uses only matching task, model and run index pairs, selecting one eligible governed arm per task-model cohort by ledger priority (77 v1 pairs, 12 v3 pairs, 1 Lite pair). The dashboard's headline counts of 114 Baseline / 208 governed are measurement-cost-eligible counts for the included arm types, not the paired sample size.
- The six historical Luna staged attempts marked `phase1_plan_missing` retain their raw outcomes (4 passes, 2 failures), usage and estimated costs, but are excluded because Phase 2 received no plan. The Luna v3 timeout is also excluded; missing costs are not treated as zero.
- Priced cohorts use audited rate-card USD estimates, not necessarily actual billed charges. The 600 unpriced Devin/SWE attempts report evaluator outcomes and available telemetry separately; they and rate-card simulations never enter measured USD comparisons.

For a version-specific view, independently pair each eligible arm with Baseline on task, model and run index. Positive savings mean lower governed cost; negative savings mean higher governed cost. For v1 alone, matched estimated cost sums are `$8.7644` Baseline vs. `$8.6158` governed.

| Governed arm | Matched pairs | Task-model cohorts | Pooled savings | Macro-average savings | 95% CI (pooled savings) |
|---|---:|---:|---:|---:|---:|
| `icm` (v1) | 77 | 49 | +1.7% | -12.0% | -9.0% to +12.0% |
| `icm_lite` | 27 | 26 | +6.7% | +7.2% | +2.8% to +10.9% |
| `icm_v3` | 49 | 41 | +22.7% | +17.4% | +17.1% to +27.9% |
| `icm_staged` | 31 | 27 | -18.8% | -25.1% | -27.0% to -11.6% |

Pooled savings are `(sum(baseline) - sum(governed)) / sum(baseline)`; the macro-average weights each paired task-model cohort equally. Intervals use the dashboard's 10,000-resample paired percentile bootstrap (seed 9); the dashboard does not publish a macro-average CI. Arm rows are descriptive recomputations from the snapshot, can reuse Baseline runs, and are not additive or adjusted for multiple comparisons. They condition on eligible passing runs, so they do not account for the cost of all failed attempts.

### Snapshot by model (live runs)

| Model | Live attempts | Evaluator passes | Arms tested | Billing |
|---|---:|---:|---|---|
| `gemini-3.8-flash-low` | 70 | 56/70 | `baseline`, `icm`, `icm_lite`, `icm_v3`, `icm_staged` | Priced USD |
| `gemini-4-argon-low` | 73 | 66/73 | `baseline`, `icm`, `icm_lite`, `icm_v3`, `icm_staged` | Priced USD |
| `gemini-4-hydrogen-low` | 186 | 154/186 | `baseline`, `icm`, `icm_lite`, `icm_v3`, `icm_staged` | Priced USD |
| `claude-sonnet-5-5-low` | 18 | 17/18 | `baseline`, `icm` | Priced USD |
| `gpt-6.2-sol` | 33 | 24/33 | `baseline`, `icm`, `icm_v3`, `icm_staged` | Priced USD |
| `gpt-6-luna` | 18 | 9/18 | `baseline`, `icm_v3`, `icm_staged` | Priced USD (17/18) |
| `swe-2-max-lightning` | 350 | 242/350 | `baseline`, `icm`, `icm_lite` | Unpriced |
| `gemini-4-neon-devin` | 190 | 128/190 | `baseline`, `icm`, `icm_lite`, `icm_v2` | Unpriced |
| `claude-fable-5-2-devin` | 60 | 42/60 | `baseline`, `icm`, `icm_v2` | Unpriced |
| **Total** | **998** | **738/998** | | **397 priced live attempts** |

Pass counts are raw evaluator outcomes, not comparison-eligible counts; the denominator includes failed and timed-out live attempts.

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

1. **Plan:** `scripts/campaign.py plan-batch` generates a SHA-256 signed manifest with randomized arm order.
2. **Isolate:** `scripts/runner.py` creates a fresh disposable worktree per run so agents cannot see hidden evaluator tests or host `.git` history.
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
├── benchmarks/                 # 34 isolated multi-file coding suites (BENCH-001..BENCH-034)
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
