---
type: concept
title: Benchmark contract audit
description: Offline review of 40 task contracts, grader risks in historical results and all nine 2.0.0 revisions.
status: active
verified: agent-reviewed
sources:
  - /concepts/neon-high-review.md
  - /concepts/measurement-layer.md
---

# Benchmark contract audit

For comparisons of model ability, set aside the original BENCH-024, BENCH-026 and BENCH-031 results. One task directly contradicted its instructions and two required undocumented choices. Retain the original measurements for cost, operational history and reproduction. The available records cannot establish how many individual attempts were incorrectly failed.

## Impact of the first three tasks on the December 31 snapshot

The snapshot contains 1,602 records. Counting each graded attempt once gives 1,558 passes or failures and excludes 44 ungraded records. This includes imported evidence and repeated attempts. Task coverage differs by model.

| Population | All graded attempts | Excluding the three task IDs | Difference |
| --- | ---: | ---: | ---: |
| All models | 1,207 / 1,558 (77.47%) | 1,204 / 1,424 (84.55%) | +7.08 percentage points |
| Gemini 4 Neon High | 113 / 143 (79.02%) | 113 / 123 (91.87%) | +12.85 percentage points |

The three task IDs account for 131 of 351 failures (37.3%) and 20 of Neon High's 30 failures. Removing them changes the mix of tasks. These figures measure sensitivity to that choice. They cannot predict scores under the revised graders or establish a model ranking.

To reproduce the calculation, group `dashboard/public/data.json` runs by `verification_status` in {passed, failed}, optionally filter `model` to `gemini-4-neon-high`, then exclude the three IDs and recalculate. All recorded outcomes and original cost values remain unchanged in the immutable snapshot and its provisional-cost archive. The active historical-cost review separately excludes the 221 provisional observations from cost comparisons pending original-ledger reconciliation; these task-level accuracy sensitivity counts still use every recorded graded outcome.

## First three corrections

| Task | Historical passes | Graded attempts matching the reviewed grader | Revision 2.0.0 |
| --- | ---: | ---: | --- |
| BENCH-024 | 0/56 | 53 | Drain a fixed ready batch before allowing newly unlocked tasks to compete. Both graph entry points report unknown dependencies as DependencyError and real cycles as CycleError. |
| BENCH-026 | 0/43 | 40 | Count live keys only. Keep tombstones for lookup and iteration, persist deletion-only batches, truncate the log and drop tombstones during compaction. Reject malformed frames consistently. |
| BENCH-031 | 3/35 | 29 | Report ordered pairs of conflicting strings, with internal LF separators and empty text for deletion. Repository merges report sorted paths. |

The runner hashes relative file names and bytes. Hashing the pre-change evaluator directories from commit `0e28124` with both LF and CRLF line endings accounts for 122 of these 134 graded attempts, including all 20 for Neon High. The other 12 have different hashes. Matching the grader identifies exposure to a rule. The original assertion and complete submission are unavailable for diagnosis. See [Neon High grading review](/concepts/neon-high-review.md) for the retained evidence.

## Six additional corrections in 2.0.0

The original public tests accepted eight implementations that the protected grader rejected across these six tasks. The revised public and protected tests now reject all eight. In a separate case, a valid implementation failed public test collection because the test imported Rule from the wrong module. The reference now passes without that incidental import.

| Task | Historical passes | Original ambiguity and revised contract |
| --- | ---: | --- |
| BENCH-013 | 1/23 | Converting clock readings to integers silently accepted invalid values. Return integer readings unchanged, including zero. Raise ValueError for booleans and all other non-integer readings. |
| BENCH-016 | 5/31 | The grader rejected empty schema names and empty dead-letter errors. Require nonempty strings for field names and error messages while allowing empty string data. Raw records can omit the error. Strip surrounding whitespace before parsing integer strings. |
| BENCH-022 | 0/17 | Distinguish an invalid request (ConfigError for n < 1) from insufficient tokens (False). Reject empty quota iterables with ValueError, including generators. Validate window lengths and refill rates. The visible test now imports Rule from models. |
| BENCH-023 | 10/32 | An immediate heartbeat exposed a new commit too soon for the grader. All sends and retries in a replication call advertise the starting commit index. Followers learn the new commit on a later append. |
| BENCH-030 | 47/49 | Raising ConflictError and releasing locks left the state unspecified. A conflict aborts the transaction, publishes no writes and prevents a second commit. |
| BENCH-040 | 34/34 | A complete join with reversed rows failed grading. Emit matching pairs in left input order, preserving right input order within each match. Keep duplicates and let right values win on shared fields. |

The historical column includes every grader hash for each task. These 186 graded attempts (97 passes and 89 failures) predate the revisions. The audit cannot identify which failures, if any, came from these ambiguities. The other 31 tasks showed no comparable issue in the review.

## Coverage and future comparisons

Reviewed the instructions, visible tests and grader expectations for BENCH-001 through BENCH-040. The regression suite checks each starter, reference, flawed solution and isolated workspace. The reference must pass both public and protected checks. The intentionally broken and flawed controls must fail. Public flag-evaluation code in BENCH-037 is checked against its starter to avoid confusing it with the grader.

New campaign plans use the installed task version. Execution rejects stale versions before dispatch. Campaign pairs require the same revision. Legacy records without a version default to 1.0.0. The task version is distinct from the workflow contract version. Historical dashboards grouped by task ID alone can span revisions, so use versioned campaign records for future comparisons.

Only offline fixtures were evaluated. No provider calls, new scores or retroactive passes were added.
