# TSK-030 — Overview and GitHub Pages

Use a shared aligned plot and HTML labels for detailed and cross-metric views. Replace the central diagram with an isometric stack showing five stages and motion controls. Use semantic violet, ink, sea and rust, the existing fonts, dark theme and reduced motion.

## Manifest

Reviewed CI amendment approved for tests/unit/test_gemini_adapter.py. Scope the Windows OS stub to the runner so pathlib and pytest retain the host platform. Require both Windows and Linux to pass python -m pytest tests/unit/test_gemini_adapter.py -q via the filter.

Review amendment approved for scripts/campaign.py. Remove the unused threading import identified by the required Ruff gate. Verify with python -m ruff check scripts/ src/ tests/ dashboard/build_data.py via the same filter.

Create tasks/TSK-030/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. Edit dashboard/src/components/workspace/{WorkflowComparison,Overview}.tsx, dashboard/src/workspace-enhancements.css, dashboard/tests/overview.test.cjs, docs/concepts/frontend-workspace.md and docs/log.md. Reconcile main via the existing PR. No deletions or data changes.

## Acceptance matrix

Commands run via python scripts/filter_output.py --.

| Objective | Key result | Command |
| --- | --- | --- |
| Accurate plots | Signed values, missing readings, units, geometry and controls covered | npm --prefix dashboard test |
| Desktop and mobile | Production build, lint and changed-file formatting pass | npm --prefix dashboard run build, npm --prefix dashboard run lint, npm --prefix dashboard run format:check |
| Signed-off snapshot | Integrity and workflow regression tests pass, unchanged against feature HEAD | python -m pytest tests/browser/test_dashboard_production.py::TestSnapshotIntegrity tests/browser/test_dashboard_production.py::TestPagesWorkflowRegression -q, git diff --exit-code 3621b70 -- dashboard/public/data.json |
| Publish | OKF passes, check branch CI, merge through GitHub and verify live content | python scripts/lint_frontmatter.py, git ls-remote origin refs/heads/main and production browser assertions |

Reviewed and approved by implementing agent within the explicit request to rebuild charts and publish PR 105. Verify the ledger and use the required label. Local checks supplement the platform CI run.
