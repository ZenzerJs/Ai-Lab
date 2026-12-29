# TSK-032 — Platform coverage, navigation and README

The user extended the scope to sidebar spacing and publishing the updated README. Preserve the test contract and runtime logic, native POSIX checks, mobile focus and all six routes. Remove the redundant project promotion and balance navigation spacing on short screens. Use the checked-in snapshot to refresh the README and take a new dashboard screenshot.

Modify tests/unit/test_complexity_router.py, tests/unit/test_runner_hardening.py, dashboard/src/components/workspace/Shell.tsx, dashboard/src/index.css, dashboard/src/workspace-enhancements.css, README.md, docs/images/screenshot.jpg, docs/concepts/architecture-overview.md and docs/log.md. Create tasks/TSK-032/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. No deletions.

## Acceptance matrix

Commands run through python scripts/filter_output.py --.

| Objective | Result | Command |
| --- | --- | --- |
| Windows | Four target tests pass without skipping, no changes in scripts | python -m pytest tests/unit/test_complexity_router.py tests/unit/test_runner_hardening.py -q --tb=short and git diff --exit-code -- scripts |
| Navigation | All six destinations reachable, one active item, short viewport accessible and mobile focus retained | node temporary navigation browser script against production build |
| Documentation | Model rows reproduce the snapshot and docs lint passes | python temporary README verification script and python scripts/lint_frontmatter.py |
| Release | Dashboard build, formatting, lint, tests and Linux CI pass | npm --prefix dashboard run build, format:check, lint and test, GitHub verify-stack |

Reviewed and approved under the user's requests. Publish via a PR after checks. No dashboard data edits.
