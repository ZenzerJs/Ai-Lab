# TSK-033 — Visual and evidence plan

Researchers need to compare agent workflows without losing the sample behind a number. Keep the navy #192238, iris #6955d8, sea #126959, lavender #eeeafb and paper #ffffff system and Bricolage Grotesque, Manrope and IBM Plex Mono roles. A branching version diagram connects a model matrix to evidence, replacing an extra bank of summary cards. Use the existing comparison chart as the starting point. Keep navigation and the five-stage illustration.

    Overview / orbit  | activity and coverage
    Matched changes   | matrix / comparison / evolution
    Pareto            | linked version evidence

Use CSS motion tokens and SVG, with keyboard operation and reduced motion. All statistics derive from the loaded snapshot. Exclude imports and simulations from the model lab. Separate unmeasured cells from zeroes. Label comparison coverage and correlation sample sizes.

Modify dashboard/src/main.tsx, dashboard/src/components/workspace/{Overview,IterationLineage,ParetoPlot,Analytics,Evidence}.tsx, dashboard/src/lib/lineage.ts, docs/concepts/frontend-workspace.md, docs/log.md, docs/images/screenshot.jpg and README.md. Create dashboard/src/components/workspace/{ModelExplorer,Distributions,SnapshotStrip}.tsx, dashboard/src/lib/exploration.ts, dashboard/src/exploration.css, dashboard/tests/exploration.test.cjs and tasks/TSK-033/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. No deletions.

## Acceptance matrix

Run verification via python scripts/filter_output.py --.

| Objective | Required result | Command |
| --- | --- | --- |
| Evidence | Missing telemetry, pairing, plots and confidence checks pass | npm --prefix dashboard test |
| UI | Build, lint and formatting pass | npm --prefix dashboard run build, lint, typecheck and format:check |
| Interactions | Six routes, all explorer modes, mobile, dark, keyboard and reduced motion assertions pass | node temporary Chrome verification script |
| Provenance | Data unchanged and docs valid | git diff --exit-code origin/main -- dashboard/public/data.json and python scripts/lint_frontmatter.py |

Reviewed and approved for the full visual pass. Merge after CI and verify Pages.
