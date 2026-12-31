# TSK-033 — Verification

Local Windows unit, integration, snapshot integrity and Pages workflow suites passed. Dashboard tests, typecheck, Prettier, ESLint and production build passed. Coverage includes missing prices and telemetry, zero passes, shared tasks, histogram boundaries, correlations and reconciliation with the live cohorts.

In a clean local clone, npm ci, all hooks via the pinned pre-commit version, the dashboard tests, mock experiment, ledger summary, data build and production build passed. The output filter propagated expected exit codes 0, 1 and 7. All test and build commands used scripts/filter_output.py.

Chrome passed 51 layout checks across six routes and seven widths from 320 to 1440. Verified matrix pagination, seven metrics, links to priced and unpriced cohorts, timeline selection, two frontiers, zoom, keyboard pinning, three pricing scopes, histogram totals, interval inspection, correlation selection, compact run details and dark mode. A separate check covered motion preferences and plot label overlap for ten models at both width extremes.

README values and links, Ruff, workflow lint, frontmatter and diff checks passed. The approved data.json is unchanged.

Approximate authored stage tokens are 110, 520, 18000, 285 and 110. No billing telemetry.
