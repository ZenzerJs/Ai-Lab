---
type: concept
title: Benchmark contract audit
description: Offline review of 40 task contracts, grader risks in historical results and the three 2.0.0 revisions.
status: active
verified: agent-reviewed
sources:
  - /concepts/neon-high-review.md
  - /concepts/measurement-layer.md
---

# Benchmark contract audit

For comparisons of model ability, set aside the original BENCH-024, BENCH-026 and BENCH-031 results. One task directly contradicted its instructions and two required undocumented choices. Retain the original measurements for cost, operational history and reproduction. The available records cannot establish how many individual attempts were incorrectly failed.

## Impact on the December 31 snapshot

The snapshot contains 1,602 records. Counting each graded attempt once gives 1,558 passes or failures and excludes 44 ungraded records. This includes imported evidence and repeated attempts. Task coverage differs by model.

| Population | All graded attempts | Excluding the three task IDs | Difference |
| --- | ---: | ---: | ---: |
| All models | 1,207 / 1,558 (77.47%) | 1,204 / 1,424 (84.55%) | +7.08 percentage points |
| Gemini 4 Neon High | 113 / 143 (79.02%) | 113 / 123 (91.87%) | +12.85 percentage points |

The three task IDs account for 131 of 351 failures (37.3%) and 20 of Neon High's 30 failures. Removing them changes the mix of tasks. These figures measure sensitivity to that choice. They cannot predict scores under the revised graders or establish a model ranking.

To reproduce the calculation, group `dashboard/public/data.json` runs by `verification_status` in {passed, failed}, optionally filter `model` to `gemini-4-neon-high`, then exclude the three IDs and recalculate. All recorded outcomes and original cost values remain unchanged in the immutable snapshot and its provisional-cost archive. The active historical-cost review separately excludes the 221 provisional observations from cost comparisons pending original-ledger reconciliation; these task-level accuracy sensitivity counts still use every recorded graded outcome.

## Corrected tasks

| Task | Historical passes | Graded attempts matching the reviewed grader | Revision 2.0.0 |
| --- | ---: | ---: | --- |
| BENCH-024 | 0/56 | 53 | Drain a fixed ready batch before allowing newly unlocked tasks to compete. Both graph entry points report unknown dependencies as DependencyError and real cycles as CycleError. |
| BENCH-026 | 0/43 | 40 | Count live keys only. Keep tombstones for lookup and iteration, persist deletion-only batches, truncate the log and drop tombstones during compaction. Reject malformed frames consistently. |
| BENCH-031 | 3/35 | 29 | Report ordered pairs of conflicting strings, with internal LF separators and empty text for deletion. Repository merges report sorted paths. |

The runner hashes relative file names and bytes. Hashing the pre-change evaluator directories from commit `0e28124` with both LF and CRLF line endings accounts for 122 of these 134 graded attempts, including all 20 for Neon High. The other 12 have different hashes. Matching the grader identifies exposure to a rule. The original assertion and complete submission are unavailable for diagnosis. See [Neon High grading review](/concepts/neon-high-review.md) for the retained evidence.

## Six further tasks to review

Each row describes a small change to an otherwise passing reference in a disposable workspace. Each change passed public tests and failed the named protected check unless stated otherwise. These are examples of ambiguous requirements. None proves why a historical submission failed. The historical column includes all grader hashes for the task.

| Task | Historical passes | Reproduced behavior and recommended clarification |
| --- | ---: | --- |
| BENCH-022 | 0/17 | Returning false for a nonpositive token request failed `bucket_checks`, which requires ConfigError. Allowing zero quotas failed `limiter_checks`, which requires ValueError. State both error types. Separately, removing the unused Rule import from chain passed the grader but broke public test collection. Import Rule from models in the public test. |
| BENCH-013 | 1/23 | Converting the clock reading to int failed `clock_checks`. Require ValueError for bool and float readings, including when coercion would succeed. |
| BENCH-016 | 5/31 | Allowing an empty schema field name failed `transformer_checks`. Allowing empty DeadLetter error text failed `model_checks`. Specify nonempty strings in both places. |
| BENCH-023 | 10/32 | Sending an immediate heartbeat with the new commit index failed `replication_checks`. Specify that followers learn the commit on a subsequent append. |
| BENCH-030 | 47/49 | Releasing locks and raising ConflictError while leaving the transaction open failed `conflict_checks`. Require transition to aborted. |
| BENCH-040 | 34/34 | Reversing the complete list of matching pairs failed `check`. Specify stable join order or accept equivalent permutations. No graded failure appears in this snapshot. |

Prioritize BENCH-022, BENCH-013 and BENCH-016 for clarification. The six tasks retain their existing contracts. The other 31 tasks showed no comparable issue in this review. Further examples could expose additional gaps.

## Coverage and future comparisons

Reviewed the instructions, visible tests and grader expectations for BENCH-001 through BENCH-040. The regression suite checks each starter, reference, flawed solution and isolated workspace. The reference must pass both public and protected checks. The intentionally broken and flawed controls must fail. Public flag-evaluation code in BENCH-037 is checked against its starter to avoid confusing it with the grader.

New campaign plans use the installed task version. Execution rejects stale versions before dispatch. Campaign pairs require the same revision. Legacy records without a version default to 1.0.0. The task version is distinct from the workflow contract version. Historical dashboards grouped by task ID alone can span revisions, so use versioned campaign records for future comparisons.

Only offline fixtures were evaluated. No provider calls, new scores or retroactive passes were added.
