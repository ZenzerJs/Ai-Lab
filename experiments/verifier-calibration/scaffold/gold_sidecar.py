"""Private reference-label sidecar validation, separate from judge input."""

from __future__ import annotations

from typing import Any

from manifest import (
    DEFAULT_LIMITS, ValidationError, ValidationLimits, require_hash, require_keys, require_version,
    validate_manifest, verify_artifacts, verify_frozen_digest,
)

LABELS = frozenset({"PASS", "FAIL", "UNDETERMINED"})
SIDECAR_KEYS = frozenset({"schema_version", "manifest_sha256", "labels"})
LABEL_KEYS = frozenset({"task_id", "candidate_id", "label", "evidence_sha256"})


def validate_gold_sidecar(
    sidecar: dict[str, Any], manifest: dict[str, Any],
    public_artifacts: dict[str, bytes], private_evidence: dict[str, bytes],
    expected_manifest_sha256: str, expected_sidecar_sha256: str,
    limits: ValidationLimits = DEFAULT_LIMITS,
) -> str:
    """Private-only validation, never imported by the judge process.

    Evidence bytes bind an independently produced review record. This function
    cannot establish the correctness, authorship, or independence of that
    record. Adjudication and filesystem isolation remain external.
    """
    manifest_digest = validate_manifest(
        manifest, public_artifacts, expected_manifest_sha256, limits,
    )
    require_keys(sidecar, SIDECAR_KEYS, "gold sidecar")
    require_version(sidecar["schema_version"])
    if require_hash(sidecar["manifest_sha256"], "sidecar manifest") != manifest_digest:
        raise ValidationError("sidecar is bound to a different manifest")
    labels = sidecar["labels"]
    expected_pairs = {
        (task["task_id"], candidate["candidate_id"])
        for task in manifest["tasks"] for candidate in task["candidates"]
    }
    if type(labels) is not list or len(labels) != len(expected_pairs):
        raise ValidationError("sidecar must label every candidate exactly once")
    label_pairs: set[tuple[str, str]] = set()
    expected_evidence: set[str] = set()
    previous_pair = ("", "")
    for entry in labels:
        require_keys(entry, LABEL_KEYS, "label")
        task_id, candidate_id = entry["task_id"], entry["candidate_id"]
        if type(task_id) is not str or type(candidate_id) is not str:
            raise ValidationError("invalid label identity")
        pair = (task_id, candidate_id)
        if (
            pair not in expected_pairs or pair in label_pairs
            or pair <= previous_pair
        ):
            raise ValidationError("unknown, duplicate or unsorted label identity")
        previous_pair = pair
        label_pairs.add(pair)
        label = entry["label"]
        if type(label) is not str or label not in LABELS:
            raise ValidationError("invalid reference label")
        evidence = require_hash(entry["evidence_sha256"], "evidence_sha256")
        expected_evidence.add(evidence)
    if label_pairs != expected_pairs:
        raise ValidationError("incomplete label coverage")
    if expected_evidence.intersection(public_artifacts):
        raise ValidationError("private evidence overlaps public artifact bytes")
    # Verify a curator-supplied digest distinct from public manifest digest.
    digest = verify_frozen_digest(sidecar, expected_sidecar_sha256, "gold sidecar")
    verify_artifacts(private_evidence, expected_evidence, "private", limits)
    if any(not value for value in private_evidence.values()):
        raise ValidationError("empty private evidence")
    return digest
