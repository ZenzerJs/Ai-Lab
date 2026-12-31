# TSK-028 — Compare each workflow with its own baseline

Combine the duplicate introductions. Put snapshot provenance and counts beside the five-stage orbit. Replace fixed recommendations with paired bars and explicit values, using one metric control across the three distinct cohorts. Defer the hidden model table until requested.

Retain MASTER.md typography (Bricolage Grotesque, Manrope and IBM Plex Mono), paper #FFFFFF, ink #192238, iris #6955D8, sea #126959 and canvas #F5F6FA via semantic tokens. Keep the dark equivalents. Stack at narrow widths.

    Snapshot, scope, actions       | Orbit
    Matched comparisons            | Metric
    Lite + baseline | v3 + baseline | Staged + baseline

## Manifest

- Create tasks/TSK-028/{01_intake,02_plan,03_exec,04_verify,05_retro}.md and dashboard/src/components/workspace/WorkflowComparison.tsx.
- Edit dashboard/src/components/workspace/Overview.tsx, dashboard/src/workspace-enhancements.css, docs/concepts/frontend-workspace.md and docs/log.md. Create dashboard/tests/overview.test.cjs to avoid reformatting the unrelated segmented tabs suite. No deletions.
- Reviewed verification amendment approved for dashboard/tests/control-border-contrast.test.cjs. Normalize Windows line endings before matching multiline selectors. Preserve every contrast assertion and verify with the same dashboard test command.
- Reopened after Tier 1 exposed duplicate JSON decoding. Reviewed and approved a single call-site edit in scripts/runner.py. Pass existing dictionaries to the model resolver, which already supports them. Leave raw output and evidence hashing intact.

## OKR acceptance matrix

Every command below runs through `python scripts/filter_output.py --`.

| Objective | Key result | Command |
| --- | --- | --- |
| Compare workflows | Three matched pairs, five metric choices, missing values and provenance covered | npm --prefix dashboard test |
| Reduce initial work | Model panel remains accessible with no initial model aggregation or table | npm --prefix dashboard test |
| Preserve dashboard | Strict type and lint checks, production bundle succeed | npm --prefix dashboard run lint / npm --prefix dashboard run build |
| Protect evidence | Snapshot unchanged and workflow tests pass | python -m pytest tests/browser/test_dashboard_production.py::TestSnapshotIntegrity tests/browser/test_dashboard_production.py::TestPagesWorkflowRegression -q |
| Preserve OKF | Valid concept and log references | python scripts/lint_frontmatter.py |
| Avoid duplicate telemetry parsing | Normal, malformed, semantic-error and Codex cases pass the existing decode-count assertions, Gemini and resolution tests pass | python -m pytest tests/unit/test_telemetry.py tests/unit/test_campaign_recovery.py tests/unit/test_gemini_adapter.py -q |

Also check desktop and mobile in Chromium, keyboard switching, tab restoration and dark mode. Run Tier 1 unit and integration suites.

Reviewed and approved by implementing agent under the requested UI and optimization scope, following TSK-022. Existing computeIdealZoneMetrics supplies all five measures. The matrix requires no schema, computation or deployment change.
