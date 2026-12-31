# Antigravity Workspace Master Architectural Directives

Welcome to the **Antigravity AI-Lab Workspace**. This workspace strictly enforces the **Interpretable Context Methodology (ICM)**, the **Google Cloud Open Knowledge Format (OKF v0.2)**, AST-based structural code navigation, and automated token-budget optimization.

---

## 1. Architectural Foundation

### Interpretable Context Methodology (ICM)
All tasks progress through a 5-stage formal pipeline with explicit stage contracts located in `tasks/TSK-XXX/`:
1. `01_intake.md`: Scope boundaries, constraints, out-of-scope declarations, and stage token budgets.
2. `02_plan.md`: Technical architecture, impacted files manifest, and OKR Acceptance Matrix.
3. `03_exec.md`: Search/replace change tracking, symbol modification ledger, and escape-hatch justifications.
4. `04_verify.md`: Automated test assertions, linter outputs, and token telemetry ledger.
5. `05_retro.md`: Retrospective observations, learnings, and knowledge propagation into `docs/`.

### Google Cloud Open Knowledge Format (OKF v0.2)
Layer 3 project knowledge is structured as a self-describing OKF bundle under `docs/`:
- Bundle Root: `docs/index.md` (strictly lowercase, frontmatter contains *only* `okf_version: "0.2"`).
- Knowledge Log: `docs/log.md` (strictly lowercase, chronological update log).
- Specification Tracking: `docs/SPEC-VERSIONS.md` (pinned upstream SHAs).
- Concepts & Schemas: `docs/concepts/` and `docs/schemas/`.
- Knowledge Graph Visualizer: `docs/viz.html` (Cytoscape.js interface).

---

## 2. Master Operational Directives

Autonomous agents must strictly comply with the modular rules defined in `.agents/rules/`:

| Rule File | Summary Directive |
|---|---|
| [`.agents/rules/session-resume.md`](.agents/rules/session-resume.md) | Inspect `tasks/` to locate active `TSK-XXX` and resume from its latest stage contract; never assume conversational memory. |
| [`.agents/rules/context-assembly.md`](.agents/rules/context-assembly.md) | Assemble prompt context deterministically: (1) System Persona, (2) Tool Definitions, (3) OKF Concept slice, (4) Active Stage Contract, (5) Volatile User Input. Invariant: Sections 1–4 must never contain volatile timestamps or build IDs that bust prefix caching. |
| [`.agents/rules/diff-only-editing.md`](.agents/rules/diff-only-editing.md) | Edits to files >50 lines must use standard Search/Replace blocks (`<<<<<<< SEARCH`, `=======`, `>>>>>>> REPLACE`). Full overwrites require explicit justification. |
| [`.agents/rules/context-isolation.md`](.agents/rules/context-isolation.md) | Full-file dumps are barred when symbol lookups suffice. Query code via `ast-grep` or `scripts/repo_map.py`. |
| [`.agents/rules/log-sanitation.md`](.agents/rules/log-sanitation.md) | Test/build commands must execute via `scripts/filter_output.py`. Raw stdout/stderr terminal dumps into conversation context are forbidden. |
| [`.agents/rules/okr-gate.md`](.agents/rules/okr-gate.md) | Moving from `02_plan` to `03_exec` strictly requires an approved OKR matrix with deterministic, machine-verifiable exit criteria. |
| [`.agents/rules/tool-discipline.md`](.agents/rules/tool-discipline.md) | Git modification tools barred during `01_intake` and `02_plan`. Sequential-thinking tools barred during `03_exec` and `04_verify`. |

---

### Local Tier 1 Verification
Run the Tier 1 Python test suites locally through `scripts/filter_output.py` to match the parallel CI checks aggregated by `verify-stack`:
```sh
python3 scripts/filter_output.py -- python3 -m pytest tests/unit/ -v --tb=short
python3 scripts/filter_output.py -- python3 -m pytest tests/integration/ -v --tb=short
python3 scripts/filter_output.py -- python3 -m pytest tests/browser/test_dashboard_production.py::TestSnapshotIntegrity tests/browser/test_dashboard_production.py::TestPagesWorkflowRegression -v --tb=short
```

## 3. Tooling & MCP Server Infrastructure

### Multi-Root MCP Server Configuration (`.agents/mcp_config.json`)
The workspace provides sandboxed MCP servers configured in `.agents/mcp_config.json`:
- **`git` (`uvx mcp-server-git`)**: Structured git status, diffs, and commit history.
- **`filesystem` (`npx @modelcontextprotocol/server-filesystem`)**: Multi-root mounting sandboxed to `./tasks`, `./src`, `./docs`, `./scripts`, `./data`, `./experiments`, `./dashboard`, and `./config`. Root configuration and `.git` are protected from MCP write operations.
- **`sequential-thinking` (`npx @modelcontextprotocol/server-sequential-thinking`)**: Cognitive scratchpad constrained to max 10 steps per invocation, active strictly during the `02_plan` stage.

### Automation Scripts (`scripts/`)
All scripts are implemented as cross-platform Python 3 utilities with `.ps1` and `.sh` shims:
- `scripts/repo_map.py`: Tree-sitter AST symbol extractor with `tiktoken` binary-search pruning enforcing a strict 1,800-token margin budget.
- `scripts/filter_output.py`: Output wrapper collapsing successful test runs into a 1-line summary (`✓ Command succeeded: [args]`) and isolating failure traces. Local smoke test (mirrors CI):
  ```bash
  python scripts/filter_output.py -- python -c "print('test passing')"
  rc=0
  python scripts/filter_output.py -- python -c "import sys; sys.stderr.write('err\n'); sys.exit(1)" || rc=$?
  if [ "$rc" -ne 1 ]; then
    echo "Expected exit code 1 from filter_output.py, got $rc" >&2
    exit 1
  fi
  rc=0
  python scripts/filter_output.py -- python -c "import sys; sys.exit(7)" || rc=$?
  test "$rc" -eq 7
  ```
- `scripts/lint_frontmatter.py`: Linter enforcing OKF v0.2 frontmatter compliance, case sensitivity, link integrity, and schema house rules across `docs/`.

---

## 4. Local CI Verification & Pre-Commit Hooks

All local verification commands mirror the parallel jobs in `.github/workflows/ci.yml` (aggregated by `verify-stack`) and are wrapped with `scripts/filter_output.py` per [`.agents/rules/log-sanitation.md`](.agents/rules/log-sanitation.md).

### Pre-Commit Hooks
Install Python dependencies (which include pinned `ruff` and `pre-commit`) and enable local git hooks once per clone:
```bash
pip install -r requirements.txt
pre-commit install
```

Run all configured pre-commit hooks (`ruff-check`, `ruff-format-check`, `lint-frontmatter`, `actionlint`, `dashboard-typecheck`, `dashboard-lint`, `dashboard-format-check`) across the repository:
```bash
python scripts/filter_output.py -- pre-commit run --all-files
```

### Local CI Parity Checks
Run these commands before opening or updating a pull request:
```bash
# Workflow syntax and permissions lint (local actionlint, or the digest-pinned Docker fallback)
python scripts/filter_output.py -- python scripts/lint_workflows.py

# Python static lint and format check (excludes benchmarks/ and sandbox/ via pyproject.toml)
python scripts/filter_output.py -- ruff check scripts/ src/ tests/ dashboard/build_data.py
python scripts/filter_output.py -- ruff format --check scripts/ src/ tests/ dashboard/build_data.py

# Python unit, integration, and snapshot/workflow regression tests
python scripts/filter_output.py -- python -m pytest tests/unit/ -v --tb=short
python scripts/filter_output.py -- python -m pytest tests/browser/test_dashboard_production.py::TestSnapshotIntegrity tests/browser/test_dashboard_production.py::TestPagesWorkflowRegression -v --tb=short
python scripts/filter_output.py -- python -m pytest tests/integration/ -v --tb=short

# OKF v0.2 documentation frontmatter lint
python scripts/filter_output.py -- python scripts/lint_frontmatter.py

# Filter output wrapper smoke test (mirrors CI exit-code propagation checks)
python scripts/filter_output.py -- python -c "print('test passing')"
rc=0
python scripts/filter_output.py -- python -c "import sys; sys.stderr.write('err\n'); sys.exit(1)" || rc=$?
if [ "$rc" -ne 1 ]; then
  echo "Expected exit code 1 from filter_output.py, got $rc" >&2
  exit 1
fi
rc=0
python scripts/filter_output.py -- python -c "import sys; sys.exit(7)" || rc=$?
test "$rc" -eq 7

# Dry-run A/B benchmark and ledger summary
python scripts/filter_output.py -- python scripts/run_experiment.py --task MOCK-001 --dry-run
python scripts/filter_output.py -- python scripts/ledger.py summary MOCK-001

# Dashboard lint, format check, unit tests, strict TypeScript typecheck, data build, and Vite production build
# Note: run `npm --prefix dashboard test` before `build_data.py`; revert `dashboard/public/data.json`
# after dry-run builds unless intentionally publishing a verified snapshot with the `data-publish` label.
# Note: `format:check` and `format` diff changed dashboard files against `FORMAT_BASE` (defaults to `origin/main`
# in `dashboard/scripts/format-changes.mjs`). If a local clone lacks `origin/main`, fetch `origin/main` or set
# `FORMAT_BASE` explicitly (e.g., `FORMAT_BASE=HEAD~1`).
python scripts/filter_output.py -- npm --prefix dashboard ci
python scripts/filter_output.py -- npm --prefix dashboard run lint
python scripts/filter_output.py -- npm --prefix dashboard run format:check
python scripts/filter_output.py -- npm --prefix dashboard test
python scripts/filter_output.py -- npm --prefix dashboard run typecheck
python scripts/filter_output.py -- python dashboard/build_data.py
python scripts/filter_output.py -- npm --prefix dashboard run build
```

To auto-fix Prettier formatting drift on changed dashboard files:
```bash
python scripts/filter_output.py -- npm --prefix dashboard run format
```
