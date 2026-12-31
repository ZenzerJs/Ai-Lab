# TSK-035 — Plan
Version three contracts as 2.0.0. Clarify frozen ready batches, live keys versus tombstones and conflict pairs. Show each behavior in visible tests and check variants with the protected graders. Resolve metadata in the campaign planner, reject stale live slots and record task version alongside existing workflow contract metadata.

Modify benchmarks/BENCH-{024,026,031}/{task.json,workspace/INSTRUCTIONS.md,workspace/tests/test_visible.py,evaluator/evaluator.py}, benchmarks/BENCH-024/reference/graph.py, benchmarks/BENCH-026/reference/{store,memtable,models}.py, tests/unit/test_benchmarks.py, scripts/{campaign,runner}.py, docs/{index.md,log.md,concepts/neon-high-review.md}. Create tests/unit/test_benchmark_versions.py, docs/concepts/benchmark-contract-audit.md and tasks/TSK-035/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. No deletions.

| Objective | Exit condition | Verification via scripts/filter_output.py |
| --- | --- | --- |
| Contracts | Planner and version guard tests pass, reference controls pass and flawed controls fail | python -m pytest tests/unit/test_benchmark_versions.py tests/unit/test_benchmarks.py |
| Audit | Review each task, run public tests on references and check representative alternate interpretations | python temporary audit script |
| Isolation | Snapshot and previous manifests unchanged and docs valid | git diff --exit-code origin/main -- dashboard/public/data.json experiments/manifests and python scripts/lint_frontmatter.py |

Reviewed and approved for offline work, including malformed frame validation in the reference and single-segment compaction to satisfy the same storage contract. Use the established PR and CI release process.
