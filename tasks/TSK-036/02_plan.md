# TSK-036 — Plan

Make the expected behavior public for clock inputs, schema and dead-letter validation, quota configuration and token requests, follower commit timing, transaction aborts and stable join ordering. Keep the intended semantics of the existing graders. Use task_version 2.0.0.

Modify benchmarks/BENCH-{013,016,022,023,030,040}/{task.json,workspace/INSTRUCTIONS.md,workspace/tests/test_visible.py,evaluator/evaluator.py}, corresponding reference files if required by these cases, tests/unit/test_benchmark_versions.py, docs/{concepts/benchmark-contract-audit.md,index.md,log.md}. Add tasks/TSK-036/{01_intake,02_plan,03_exec,04_verify,05_retro}.md. No deletions.

| Objective | Acceptance | Command via scripts/filter_output.py |
| --- | --- | --- |
| Versioning | All nine v2 plans reject stale receipts or dispatch, legacy tasks unchanged | python -m pytest tests/unit/test_benchmark_versions.py |
| Behavior | References pass, incorrect interpretations fail, broken and flawed fixtures rejected | python -m pytest tests/unit/test_benchmarks.py tests/unit/test_benchmark_versions.py |
| Isolation | No data changes, docs valid | git diff --exit-code origin/main -- dashboard/public/data.json experiments/manifests and python scripts/lint_frontmatter.py |

Reviewed and approved for execution under the user's six-task request and established CI release process.
