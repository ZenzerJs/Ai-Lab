# TSK-028 — Verification

Completed with a Windows platform caveat. The full Windows unit run initially passed 586 of 591. The extra NDJSON decode was corrected. The telemetry, campaign recovery, Gemini adapter, infrastructure retry and rollback tests passed on rerun, as did Ruff for scripts/runner.py. Integration, snapshot integrity and Pages workflow regression checks passed.

Four filesystem tests still require symlink privileges or POSIX ownership and mode semantics absent on this Windows host. All five initial failures passed together under Ubuntu 24.04 in WSL with Linux dependencies installed in a temporary target. No tests skipped or permissions changed. The entire suite was not repeated after the targeted fix.

## Token ledger

Measured authored artifacts with cl100k_base at the first verification checkpoint. Intake 94, plan 526, execution 5,675 including added dashboard lines, verification 262, retrospective 362 including added docs. Excludes later verification amendments and tool input. Session billing telemetry unavailable.

All test and build invocations use scripts/filter_output.py. The locked npm install restored the missing ESLint and Prettier packages. Dashboard lint, changed-file formatting (FORMAT_BASE=HEAD), unit tests, typecheck and production build passed. The updated regression test guards against touching model tool-error telemetry from the initial cost tab.

Chrome tested the production bundle at 320, 390, 600, 768, 820, 961, 1080 and 1440 CSS pixels for all five metrics. Verified no page overflow, working keyboard controls, mobile disclosure, reduced motion, dark theme, model panel navigation, hash return with metric retained and a no-pricing response. A bar inherited the count margin during development. Scoping the margin to .pair-count fixed the overflow.

With VITE_BASE_PATH=/Ai-Lab/, an independent browser check against public/data.json confirmed task/model pair counts, both values and signed differences for all 15 combinations of workflow and metric. A local server-render comparison with HEAD counted 2,742 reads of tool_errors_count before and zero after on initial render. All 10 model rows were identical when selected. This measures property reads only. OKF lint, git diff --check and the unchanged snapshot assertion passed.
