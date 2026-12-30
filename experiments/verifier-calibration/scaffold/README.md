# Offline verifier-calibration scaffold (design-only)

This scaffold is isolated from the existing Ai-Lab campaign runner, ledger,
benchmarks and dashboard. It exercises manifest and reference-sidecar validation
only. It is **not** the verifier policy Jayden will implement, nor a benchmark
run, a provider adapter, or evidence that a patch is correct.

## Run

From the repository root, after applying the accompanying new-file-only diff:

    python3 -B -m unittest discover -s experiments/verifier-calibration/scaffold -p 'test_manifest.py' -v

The same explicit unittest discovery command also runs in GitHub CI, as a
separate offline step. Only the Python standard library is used. All fixture bytes, repository names,
commit IDs, patch strings and review records are invented synthetic values.
No patch code is executed, no file/network/provider operation occurs in the
validator or tests, and no existing run records are changed.

## Schema and identity

Public manifest v1 is strict JSON:
- root: schema_version (integer 1), study_id (short lowercase slug), tasks,
  shared_artifacts (sorted explicit overlap declarations; [] if none)
- task: task_id, family_id, split (dev or heldout), source_repo (canonical
  lowercase github.com/owner/repository), pinned 40-hex base_commit,
  contract_sha256, observable_tests_sha256, candidates
- candidate: candidate_id, patch_sha256
- shared_artifacts record: sha256, role (patch or observable_tests), reason
  (nonblank printable text up to 500 characters); no labels or outcomes

Opaque task ID is task_ plus SHA-256 of canonical JSON over schema version,
study ID, and immutable task identity (all identity fields except candidates).
Opaque candidate ID is patch_ plus SHA-256 over version, task ID, patch SHA-256.
Adding candidates retains task identity but changes the frozen manifest digest.
Tasks and candidates must be sorted by their derived IDs with no duplicates.
Canonical JSON uses sorted keys, ASCII escaping and compact separators. The
caller supplies a separately trusted expected_manifest_sha256, not a digest
computed from the untrusted submission itself. Content-addressed artifact
maps must match the manifest's exact set of public SHA-256 references and
each byte payload must match its expected digest. Empty patch bytes are valid
for no-op; contracts and observable-test artifacts cannot be empty.
Duplicate JSON keys, malformed UTF-8, nonstandard constants (NaN/Infinity)
and numeric overflow to Infinity are rejected. The validator checks exactly
typed schema values without relying on truthiness or implicit conversion.

The manifest forbids a family, repository, or exact contract digest from
straddling development and held-out splits. It detects duplicate task
identity/signature and malformed inputs. The exact-byte overlap audit also
rejects nonempty patch or observable-test bytes present across development and
held-out splits unless the frozen shared_artifacts list explicitly declares
that digest, its one shared role and a reason. Cross-role overlaps (including
contract bytes) are rejected even with a declaration. Stale declarations,
undeclared overlap, and role mismatches fail closed. Empty no-op patch bytes
are legitimately shared and are automatically disclosed without a declaration.
Use audit_shared_artifacts(manifest, artifacts, expected_manifest_sha256) to
return deterministic disclosure records after validation. A declared overlap
is not evidence of independence; report it in the study. This audit cannot
detect semantic near duplicates, paraphrases, fork/rename relationships,
mislabeled repository families, or model training memorization. The curator
must establish known family relations independently. Full 24-task study quotas
are a later freeze gate; these scaffold fixtures intentionally have only two
tasks.

## Finite byte budgets

ValidationLimits configures positive integer byte caps; bool, zero, floats
and values above hard ceilings are rejected. Defaults and hard ceilings:
- per artifact: 2 MiB default, 16 MiB hard ceiling;
- each public or private artifact pool total: 64 MiB default, 256 MiB hard
  ceiling (separate per pool, not combined);
- canonical serialized judge payload: 512 KiB default, 16 MiB hard ceiling.

Artifact sizes are checked before hashing. Judge payload construction checks
both raw selected UTF-8 byte length and actual canonical JSON byte length
(including escaping and envelope fields). These are byte caps on an
in-memory input, not filesystem, token, spend, or provider limits. JSON input
parsing has a separate fixed 2,000,000-byte ceiling. To configure, pass the same
ValidationLimits instance to manifest validation, gold sidecar validation,
audit and judge payload functions; never expose relaxed limits to untrusted
patch or model content.

## Private gold sidecar

Strict schema: schema_version, manifest_sha256, labels; each label record:
task_id, candidate_id, label (PASS, FAIL, UNDETERMINED), evidence_sha256.
Every candidate must have exactly one reference label in canonical pair
order. The curator separately supplies trusted expected_sidecar_sha256 and
private evidence bytes. The sidecar binds to the public manifest digest,
verifies exact label coverage and the corresponding evidence hashes, and
rejects any gold evidence digest shared with public artifact bytes.
A digest proves byte identity only, not correctness, authorship or independent
review. Adjudication and deciding labels remain separate work.

The judge payload builder accepts only the validated public manifest and its
referenced public byte pool, plus one task/candidate pair. Both requested IDs
must be exact strings (not subclasses or objects with custom comparisons); the
returned IDs are the matched manifest values. It exports five
allowlisted keys: schema_version, task_id, candidate_id, contract_text,
patch_text. It never receives the private sidecar, gold evidence, other
candidate metadata, observable tests, repo URL, shared-artifact disclosure reasons or full manifest. A test
adapter can later provide bounded structured observable evidence to a
separate hybrid interface. This is structural separation, not an OS sandbox,
proof against textual leakage in a candidate/contract, or protection against
model memorization of public source. Before real evaluation, isolate gold
artifacts and judges in separate execution contexts and review all text and
provenance; use fixed accepted evidence grammar and fail-closed budgets. Do
not publish private manifests, adjudication, or protected tests.

## Stop gate

This is one independently replayable scaffold only. Do not integrate it
into production runtime, reuse historical labels, run external benchmarks,
or invoke provider APIs before protocol review and explicit approval.
