# TSK-036 — Verification

All local test and build commands used scripts/filter_output.py with Git Bash on the Windows test path. The filtered summaries limited output. Exact assistant token usage was unavailable.

- Tier 1 unit, integration, snapshot and workflow checks passed. After integrating fc1ed32, the changed cost-review, hydration, snapshot, workflow and benchmark version tests passed again.
- All six sets of starter, reference, flawed and workspace controls passed. Twelve deliberately wrong fixtures across the nine revised benchmarks failed both public and protected checks. The corrected 022 reference passes with Rule defined only in models.
- Checked the 40 installed task versions and verified that only the version field changed in the six metadata files. The six grader files changed. Snapshot counts remained 97 passes, 89 failures and six ungraded attempts for these tasks.
- Calibration manifest, Ruff, frontmatter, workflow, wrapper, pre-commit and dashboard test and build checks passed. No changes to the published snapshot or historical manifests. No model execution.
