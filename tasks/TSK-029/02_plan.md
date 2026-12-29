# TSK-029 — Cross-metric workflow graphs

Add an All metrics option alongside the existing selector. Use SVG bars anchored to zero, a dedicated percentage point scale for pass rate and one shared relative scale for costs, tool use and time. Keep signed labels, missing values and cohort counts in HTML. SVG is sufficient for these two-dimensional data. Fade updated marks with existing motion tokens for pointer users.

## Manifest

Create tasks/TSK-029/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. Edit dashboard/src/components/workspace/WorkflowComparison.tsx, dashboard/src/workspace-enhancements.css, dashboard/tests/overview.test.cjs, docs/concepts/frontend-workspace.md and docs/log.md. No deletions.

## Acceptance matrix

Run each command through python scripts/filter_output.py --.

| Objective | Key result | Command |
| --- | --- | --- |
| Accurate graphs | Tests for signed changes, missing data, zero, shared scales and extrema pass | npm --prefix dashboard test |
| Preserve controls | Existing overview and segmented tab tests pass | npm --prefix dashboard test |
| Production | Type-safe bundle, lint, formatting and OKF checks exit zero | npm --prefix dashboard run build, npm --prefix dashboard run lint, npm --prefix dashboard run format:check, python scripts/lint_frontmatter.py |
| Publish | Remote branch tip equals local HEAD | git ls-remote --heads origin refs/heads/feat/gemini-cli-recovery-and-neon-campaign and git rev-parse HEAD |

Browser assertions will check layout, keyboard and reduced motion. Reviewed and approved by implementing agent within the explicit request for graphs, animation, commit and push.
