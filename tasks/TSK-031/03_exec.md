# TSK-031 — Execution

Extract plot rendering and label placement from IterationLineage. Reuse the cohort, frontier and model-selection code. Rework Analytics and extend the secondary pages with scoped elements and a shared stylesheet. Use only targeted range edits in existing sources followed by the repository formatter. No source overwrites or new runtime dependency.

- IterationLineage replaces fixed plot geometry and the static takeaway with ParetoPlot, a model selector and an axis-specific comparison. ResizeObserver measures the plot. Version links are opt-in.
- Analytics uses EffectPlot and computes intervals for the current page after scope-level FDR adjustment. Chart and table reuse the same rows. Pagination, sorting and filtering preserve underlying pairs.
- Evidence adds snapshot ratios and filtered counts. Experiments aligns variable arm counts. Simulator shares a spend scale. Workbench adds SVG identifiers. main imports research.css last.
- Reduced the dashboard frontier dash motion and retained the existing reduced motion override. Added render tests and updated frontend-workspace and log. Prettier normalized touched files.
