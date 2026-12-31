---
type: concept
title: Neon High grading review
description: Evidence and limits of the December 2026 investigation into three zero-pass benchmark groups.
status: active
verified: agent-reviewed
sources:
  - /concepts/measurement-layer.md
  - /concepts/frontend-workspace.md
---

# Neon High grading review

This review describes the original contracts. The [benchmark contract audit](/concepts/benchmark-contract-audit.md) covers the three 2.0.0 revisions and the effects of excluding the original tasks from comparisons.

The December 31 snapshot records 20 completed Gemini 4 Neon High attempts across these three tasks with provisional historical numerical cost estimates, excluded from current cost comparisons pending original-ledger reconciliation. Each has a recorded protected-evaluator failure. All 20 transcripts show passing visible tests. Some shell commands failed before a successful retry. The final records show no timeouts or evaluator hash mismatches. Baseline, ICM-Lite, ICM v3 and ICM Staged all failed. The strongest evidence points to inconsistent requirements on BENCH-026.

| Task | Neon High passes | All models, graded attempts | Main finding |
| --- | ---: | ---: | --- |
| BENCH-024 | 0/8 | 0/56 | The grader requires scheduling in batches. The starter code rechecks readiness after each task. |
| BENCH-026 | 0/8 | 0/43 | The written contract counts live keys. The grader counts a deletion marker as a key. |
| BENCH-031 | 0/4 | 3/35 | Several different failures share one reason code. The exact failing check is unresolved. |

The all-model column excludes an ungraded BENCH-024 attempt. All three BENCH-031 passes used the earlier Gemini 4 Neon model. Those passes share the same evaluator hash as the four Neon High attempts. The broader all-model totals span multiple evaluator hashes.

## What the evidence establishes

The audit joined snapshot run IDs to the corresponding local CLI transcripts, including both stages of split runs. The recorded evaluator directory hashes match the checked-out evaluators. The runner captures detailed output during grading, but the retained run records identify a broad reason for each task. The transcripts contain tool calls and final responses. They lack the full submitted file contents and the protected grader's assertion details. A model's description of its work is supporting evidence, not proof of the exact patch.

For each task, the original reference passed the protected evaluator and the supplied flawed fixture failed. In separate temporary copies, changing one behavior in the reference produced the same broad failure category while still passing the visible smoke tests. The examples below are controlled reproductions. They do not establish which assertion fired first in any original run.

## BENCH-024 · Scheduling order

The written rule prioritizes ready work by descending priority and ascending ID. The starter scheduler rebuilds the queue after every completion. The reference drains each batch before admitting newly eligible tasks. When a high-priority task unlocks medium-priority work, the two interpretations disagree about whether that work should run before an already queued low-priority task. Rebuilding after each completion reproduces a failure in `scheduler_checks`. The visible priority test only compares two tasks that are already ready.

Both staged plans (runs 1498 and 1587) explicitly enqueue newly eligible dependents immediately after completing each task. That policy fails the ordering check. This is strong evidence for the two staged attempts. The other six final responses do not establish the queue refresh policy. The general scheduling reason also covers validation, dependency and resource errors. Specify the refresh policy and add a visible test for a dependency becoming ready mid-batch.

## BENCH-026 · Live keys and deletion markers

The instructions say that `len()` counts live keys. All eight final responses describe counting only live entries. The evaluator inserts three keys, deletes one and overwrites another. It expects length three. The reference retains the deleted key's tombstone and counts it. Counting only live keys returns two and reproduces a failure in `memtable_checks`.

Resolve the contract before rerunning. If length counts live keys, flushing still needs to persist a buffer containing only tombstones. If length counts stored entries, document that explicitly. Exercise both cases in visible tests.

## BENCH-031 · Conflict reporting

The broad DAG reason also covers object storage, trees, merge reporting and repository behavior. The four responses describe implementing conflict reporting. The staged plan (run 1567) even proposes a pair of chunks, but does not establish the final types or newline handling. The prompt requires a conflict list but leaves its item format unspecified. Returning records with named fields instead of the reference's pairs of strings fails `merge3_checks` even with identical merged text. The flawed fixture fails a different check for the merge base and receives the same reason. Neither observation identifies the exact error in the Neon High patches.

Specify the conflict item format and test it visibly. Before attributing these failures to graph reasoning, retain the first failing check name and a sanitized error class in local evaluation records. If submissions are retained for replay, keep them private and separate from public dashboard data.

## Scope and follow-up

The reviewed campaigns end in 404 and 506 for BENCH-024 and BENCH-026, and 505 for BENCH-031. Use the December campaign IDs in Deep analytics to inspect counts. For the first two tasks the same failures repeat across two attempts per workflow. BENCH-031 has only one per workflow.

Keep the historical scores. Version any changed task contract or evaluator, rerun the reference and flawed controls, and compare fresh attempts under the same model and budget. Do not count a grader clarification as a model improvement.
