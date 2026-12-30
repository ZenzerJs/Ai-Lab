# Offline verifier-calibration scaffold (design-only)

This scaffold is isolated from the existing Ai-Lab campaign runner, ledger,
benchmarks and dashboard. It exercises manifest and reference-sidecar validation
only. It is **not** the verifier policy Jayden will implement, nor a benchmark
run, a provider adapter, or evidence that a patch is correct.

## Run

From the repository root, after applying the accompanying new-file-only diff:

    python3 -B -m unittest discover -s experiments/verifier-calibration/scaffold -p 'test_manifest.py' -v

Only the Python standard library is used. All fixture bytes, repository names,
commit IDs, patch strings and review records are invented synthetic values.
No patch code is executed, no file/network/provider operation occurs in the
validator or tests, and no existing run records are changed.

## Schema and identity

Public manifest v1 is strict JSON:
- root: schema_version (integer 1), study_id (short lowercase slug), tasks
- task: task_id, family_id, split (dev or heldout), source_repo (canonical
  lowercase github.com/owner/repository), pinned 40-hex base_commit,
  contract_sha256, observable_tests_sha256, candidates
- candidate: candidate_id, patch_sha256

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
The manifest forbids a family, repository, or exact contract digest from
straddling development and held-out splits. It detects duplicate task
identity/signature and malformed inputs, but not semantic near duplicates,
fork/rename relationships, or mislabeled repository families. The curator
must establish those independently. Full 24-task study quotas are a later
freeze gate; these scaffold fixtures intentionally have only two tasks.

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
referenced public byte pool, plus one task/candidate pair. It exports five
allowlisted keys: schema_version, task_id, candidate_id, contract_text,
patch_text. It never receives the private sidecar, gold evidence, other
candidate metadata, observable tests, repo URL or full manifest. A test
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
