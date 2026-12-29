# TSK-031 — Dashboard implementation

Use existing surface, typography and color tokens. Give paired results a signed interval plot and explicit data scope, filter counts and experiment-level rows. Give the Pareto frontier a responsive plot with distinct optional version links, legible labels, accurate axes and linked detail. Align secondary pages around their main action and scope.

## Files

Create tasks/TSK-031/{01_intake,02_plan,03_exec,04_verify,05_retro}.md, dashboard/src/components/workspace/ParetoPlot.tsx, dashboard/src/research.css and dashboard/tests/research.test.cjs. Edit dashboard/src/main.tsx, dashboard/src/components/workspace/{Analytics,IterationLineage,Experiments,Simulator,Workbench,Evidence}.tsx, dashboard/src/workspace-enhancements.css, docs/concepts/frontend-workspace.md and docs/log.md. No deletions.

## Acceptance matrix

All checks run through python scripts/filter_output.py --.

| Objective | Testable result | Command |
| --- | --- | --- |
| Analytical evidence | Coverage and interval values, full paired evidence, correct scope labels, missing data and chart structure | npm --prefix dashboard test |
| Pareto | Frontier and active axes, selectable points and alternative readouts pass tests | npm --prefix dashboard test |
| Usability | Responsive layout and retained controls at 320, 390, 768, 1024 and 1440px | node temporary browser regression harness against production build |
| Quality | Formatting, lint, types and bundle succeed | npm --prefix dashboard run format:check, npm --prefix dashboard run lint, npm --prefix dashboard run build |
| Provenance | Unchanged JSON, valid knowledge bundle | git diff --exit-code HEAD -- dashboard/public/data.json, python scripts/lint_frontmatter.py |

Reviewed and approved by the implementing agent under the user’s UI request. Preserve computation helpers, distinct intervals and FDR semantics. The deployment decision is separate from implementation.
