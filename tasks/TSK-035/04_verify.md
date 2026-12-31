# TSK-035 — Verification

Checks used scripts/filter_output.py on Windows.

- Tier 1 unit, integration, snapshot and Pages workflow suites passed. Rechecked the changed workflow tests from f393b07 with Git Bash ahead of the unavailable WSL shell. Rechecked all nine version tests, including the legacy receipt test.
- All 40 starter, reference, flawed and isolation cases passed. The first pass identified the public BENCH-037 module and legacy revision spelling. An interim 026 hash mismatch during edits cleared on a stable checkout.
- Temporary fixture probes produced eight protected failures after passing public tests, plus one public import failure with a protected pass. No paid or live model execution.
- Calibration manifest tests, workflow lint, Ruff, OKF, pre-commit, wrapper exit codes, dashboard unit tests, data build and Vite build passed. No changes to historical manifests or dashboard/public/data.json.
- Token telemetry used filtered success summaries and focused diagnostics. Exact assistant token usage was unavailable.
