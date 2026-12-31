# TSK-033 — Execution

Add scoped components using surgical edits in existing files and Prettier on changed dashboard files. Replace the generated README screenshot from a production-build browser capture. No new dependencies or changes to pricing or runner behavior.

Overview uses SnapshotStrip and opens ModelExplorer from the hero. IterationLineage reuses buildRunDerivedSupplement, links the selection and supplies shared extents to ParetoPlot. The exploration library computes metric-specific task intersections, histograms and Pearson coefficients. Analytics uses Distributions and selectable interval rows. Evidence adds density control and inline run usage. The new stylesheet is imported once in main.tsx.

Keep edits to existing sources scoped to search/replace blocks. The generated screenshot is binary and was replaced as a unit. Prettier normalizes touched files for the format gate. Refresh README, chart interpretation notes and the knowledge log.

Add dashboard/tests/segmented-tabs.test.cjs to the manifest. Its Overview assertion counted only the original two tabs. Require all three new model tabs with the existing two, preserving the checks on every button and the original tabpanel relationships.
