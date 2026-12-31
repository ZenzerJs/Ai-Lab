# TSK-035 — Execution

- Applied targeted search/replace edits to 024 graph validation and scheduler instructions, 026 live count, flush, compaction and frame checks, and 031 conflict reporting. Set task_version to 2.0.0 in each task. Added public examples and protected checks.
- Added runner.benchmark_version. Updated plan_campaign, execute_campaign_batch, ledger notes, recovery, reconciliation and pair grouping. Old unversioned receipts use the original revision. Legacy synthetic manifests also use "1".
- Extended test_benchmarks to 040. The public evaluator_engine.py in 037 is checked against starter and grader bytes. Added version, pairing and negative controls in test_benchmark_versions.
- Reviewed all 40 tasks. Probed nine interpretations in temporary copies of six additional task references. Published the findings and exposure analysis in the benchmark contract audit.
- No full-file replacements, provider calls, scoring changes or historical data edits.
