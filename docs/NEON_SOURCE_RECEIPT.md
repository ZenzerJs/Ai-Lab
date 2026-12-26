---
type: guide
title: Neon original-source receipt
description: Offline reconciliation of the original measurement ledger against the pinned candidate snapshot.
status: active
---

# PR #105 Neon source receipt (offline, no reruns)

This verifier compares the original snapshot-time measurement SQLite ledger
against the 373 Neon rows in the 1,381-record candidate dashboard publication.
It is pinned to PR head `3b634087a23c8151a4dcaeaa88a1ecd06d5b03ae`; it does
not use the current dashboard on the code-only review branch.

## Run on the original work machine

Use a trusted, separate checkout of the pinned PR head with its Python
dependencies installed. Identify the **original** measurement `usage.db`
from the corresponding snapshot-time run, not a database created later by
`hydrate_db.py` from the dashboard. If available, the checkout should also
contain its historical separate `data/ops_exp005.db` for full re-export.
Use a verified original snapshot-time backup if the live ledger has newer runs.
Never truncate the current ledger to force the receipt to pass.

Run the verifier from the code-only branch, supplying the pinned checkout and
original ledger as path arguments:

```sh
python scripts/verify_neon_source_receipt.py PATH_TO_PINNED_CHECKOUT PATH_TO_ORIGINAL_USAGE_DB --attest-original > original-source-receipt.json
```

Run with `--control` rather than `--attest-original` for a reconstructed DB
or fixture. This opens the source SQLite read-only, includes committed WAL
via SQLite's backup API, re-exports only a private temporary copy, and prints
aggregate comparisons, not raw rows or paths. No model/provider invocation,
benchmark rerun, database publication, or output snapshot overwrite occurs.
Send only the aggregate JSON receipt to the reviewer, not the database.

Exit status:

- 0: expected Neon slot identities, row fields, and evidence digests match;
  the official export also matches every nonvolatile section, including all
  individual rows. This confirms consistency, not historical provenance.
- 1: at least one offline comparison failed. Inspect the aggregate fields;
  an absent historical ops DB or derived campaign eligibility-reason drift
  can cause a nonvolatile-section difference even when all Neon rows agree.
  Missing, duplicate, extra Neon slots, missing/incorrect hashes, different
  grades or evaluator digests also fail. Line-ending-equivalent evidence
  digests are distinguished from exact byte matches.
- 2: the pinned input or command could not be read/validated/completed.
  Inspect the checkout path, revision, installed dependencies, DB existence,
  and permissions locally. Error messages redact source contents and paths.

A hydrated control may reproduce all 1,381 rows and all 373 raw evidence
hashes: the hydrator starts from the published candidate and is circular as
source provenance. It must never qualify for `data-publish`. The operator's
provenance attestation is separate from automatic comparisons. The report
cannot certify when the original database was generated, whether its grader
run was correct, or what the provider billed. Historical charges for unknown
timeouts remain unknown. Source receipt and publication authorization require
review even if all comparisons pass.
