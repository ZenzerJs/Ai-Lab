"""Offline verifier-study manifest scaffold. No model or code execution.

This is deliberately independent of Ai-Lab's existing campaign runner/ledger.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import Any

SCHEMA_VERSION = 1
MAX_JSON_BYTES = 2_000_000
MAX_TASKS = 200
MAX_CANDIDATES_PER_TASK = 32
SHA_RE = re.compile(r"[0-9a-f]{64}")
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
REPO_RE = re.compile(r"github[.]com/[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9][a-z0-9_.-]{0,99}")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
SPLITS = frozenset({"dev", "heldout"})
MANIFEST_KEYS = frozenset({"schema_version", "study_id", "tasks"})
IDENTITY_KEYS = (
    "family_id", "split", "source_repo", "base_commit",
    "contract_sha256", "observable_tests_sha256",
)
TASK_KEYS = frozenset((*IDENTITY_KEYS, "task_id", "candidates"))
CANDIDATE_KEYS = frozenset({"candidate_id", "patch_sha256"})


class ValidationError(ValueError):
    """Manifest, sidecar, or independently pinned artifact failed validation."""


def canonical_bytes(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_json(obj: Any) -> str:
    return sha256(canonical_bytes(obj))


def load_json(data: bytes) -> Any:
    """Reject duplicate object keys, nonstandard constants and malformed UTF-8."""
    if type(data) is not bytes or len(data) > MAX_JSON_BYTES:
        raise ValidationError("invalid JSON bytes or size")

    def strict_dict(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValidationError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject_constant(value: str) -> None:
        raise ValidationError(f"nonstandard JSON constant: {value}")

    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=strict_dict,
            parse_constant=reject_constant,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        if isinstance(exc, ValidationError):
            raise
        raise ValidationError("malformed JSON") from exc


def require_keys(obj: Any, keys: frozenset[str], where: str) -> None:
    if type(obj) is not dict or frozenset(obj) != keys:
        raise ValidationError(f"{where}: unexpected or missing fields")


def require_version(value: Any) -> None:
    if type(value) is not int or value != SCHEMA_VERSION:
        raise ValidationError("schema_version: expected integer 1")


def require_hash(value: Any, where: str) -> str:
    if type(value) is not str or SHA_RE.fullmatch(value) is None:
        raise ValidationError(f"{where}: invalid SHA-256")
    return value


def require_slug(value: Any, where: str) -> None:
    if type(value) is not str or SLUG_RE.fullmatch(value) is None:
        raise ValidationError(f"{where}: invalid identifier")


def verify_artifacts(
    artifacts: dict[str, bytes], expected: set[str], where: str,
) -> None:
    """Fail on missing/extraneous bytes or digest mismatch; no paths accepted."""
    if type(artifacts) is not dict or set(artifacts) != expected:
        raise ValidationError(f"{where}: artifact set differs from manifest")
    for expected_hash, data in artifacts.items():
        require_hash(expected_hash, where)
        if type(data) is not bytes:
            raise ValidationError(f"{where}: artifact must be immutable bytes")
        if not hmac.compare_digest(sha256(data), expected_hash):
            raise ValidationError(f"{where}: artifact hash mismatch")


def task_id_for(study_id: str, task: dict[str, Any]) -> str:
    """Stable across candidate additions, which instead change manifest digest."""
    identity = {key: task[key] for key in IDENTITY_KEYS}
    return "task_" + digest_json({
        "schema_version": SCHEMA_VERSION, "study_id": study_id, **identity,
    })


def candidate_id_for(task_id: str, patch_sha256: str) -> str:
    return "patch_" + digest_json({
        "schema_version": SCHEMA_VERSION, "task_id": task_id,
        "patch_sha256": patch_sha256,
    })


def verify_frozen_digest(obj: Any, expected: str, where: str) -> str:
    require_hash(expected, where)
    digest = digest_json(obj)
    if not hmac.compare_digest(digest, expected):
        raise ValidationError(f"{where}: frozen digest mismatch")
    return digest


def validate_manifest(
    manifest: dict[str, Any], artifacts: dict[str, bytes],
    expected_manifest_sha256: str,
) -> str:
    """Validate against an *externally supplied* immutable digest.

    Only known public metadata and referenced bytes may enter this function.
    Family IDs come from a trusted curator; semantic alias/near-duplicate
    discovery is not implemented here.
    """
    require_keys(manifest, MANIFEST_KEYS, "manifest")
    require_version(manifest["schema_version"])
    study = manifest["study_id"]
    require_slug(study, "study_id")
    tasks = manifest["tasks"]
    if type(tasks) is not list or not 1 <= len(tasks) <= MAX_TASKS:
        raise ValidationError("invalid task list")
    family_splits: dict[str, str] = {}
    repo_splits: dict[str, str] = {}
    contract_splits: dict[str, str] = {}
    used_task_ids: set[str] = set()
    task_signatures: set[tuple[str, str, str]] = set()
    expected_artifacts: set[str] = set()
    must_be_nonempty: set[str] = set()
    previous_task_id = ""
    for task in tasks:
        require_keys(task, TASK_KEYS, "task")
        family = task["family_id"]
        require_slug(family, "family_id")
        split = task["split"]
        if type(split) is not str or split not in SPLITS:
            raise ValidationError("invalid split")
        repo = task["source_repo"]
        if (
            type(repo) is not str or REPO_RE.fullmatch(repo) is None
            or repo.endswith(".git") or any(
                component in {".", ".."} for component in repo.split("/")
            )
        ):
            raise ValidationError("source_repo: expected canonical GitHub slug")
        base = task["base_commit"]
        if type(base) is not str or COMMIT_RE.fullmatch(base) is None:
            raise ValidationError("invalid pinned base commit")
        contract = require_hash(task["contract_sha256"], "contract_sha256")
        tests = require_hash(task["observable_tests_sha256"], "observable_tests_sha256")
        for key, lookup, kind in (
            (family, family_splits, "family"),
            (repo, repo_splits, "repository"),
            (contract, contract_splits, "identical contract"),
        ):
            if lookup.setdefault(key, split) != split:
                raise ValidationError(f"{kind} straddles dev and heldout")
        signature = (repo, base, contract)
        if signature in task_signatures:
            raise ValidationError("duplicate task signature")
        task_signatures.add(signature)
        task_id = task["task_id"]
        if type(task_id) is not str or task_id != task_id_for(study, task):
            raise ValidationError("task_id does not match immutable identity")
        if task_id <= previous_task_id or task_id in used_task_ids:
            raise ValidationError("duplicate or unsorted task ID")
        previous_task_id = task_id
        used_task_ids.add(task_id)
        expected_artifacts.update((contract, tests))
        must_be_nonempty.update((contract, tests))
        candidates = task["candidates"]
        if (
            type(candidates) is not list
            or not 1 <= len(candidates) <= MAX_CANDIDATES_PER_TASK
        ):
            raise ValidationError("invalid candidate list")
        previous_candidate_id = ""
        for candidate in candidates:
            require_keys(candidate, CANDIDATE_KEYS, "candidate")
            patch = require_hash(candidate["patch_sha256"], "patch_sha256")
            candidate_id = candidate["candidate_id"]
            if (
                type(candidate_id) is not str
                or candidate_id != candidate_id_for(task_id, patch)
            ):
                raise ValidationError("candidate_id does not match patch identity")
            if candidate_id <= previous_candidate_id:
                raise ValidationError("duplicate or unsorted candidate ID")
            previous_candidate_id = candidate_id
            expected_artifacts.add(patch)
    digest = verify_frozen_digest(
        manifest, expected_manifest_sha256, "manifest",
    )
    verify_artifacts(artifacts, expected_artifacts, "public")
    if any(not artifacts[digest] for digest in must_be_nonempty):
        raise ValidationError("empty contract or observable-test artifact")
    return digest


def judge_payload(
    manifest: dict[str, Any], artifacts: dict[str, bytes],
    expected_manifest_sha256: str, task_id: str, candidate_id: str,
) -> dict[str, Any]:
    """Build a minimal, public-only payload; never accept gold as input.

    Only the selected UTF-8 contract and patch enter the judge envelope.
    The test adapter is separate. Actual process isolation, data sanitation,
    and judge prompt injection resistance remain explicit future gates.
    """
    validate_manifest(manifest, artifacts, expected_manifest_sha256)
    for task in manifest["tasks"]:
        if task["task_id"] != task_id:
            continue
        for candidate in task["candidates"]:
            if candidate["candidate_id"] != candidate_id:
                continue
            try:
                contract = artifacts[task["contract_sha256"]].decode("utf-8")
                patch = artifacts[candidate["patch_sha256"]].decode("utf-8")
            except UnicodeError as exc:
                raise ValidationError("judge text must be UTF-8") from exc
            return {
                "schema_version": SCHEMA_VERSION,
                "task_id": task_id, "candidate_id": candidate_id,
                "contract_text": contract, "patch_text": patch,
            }
    raise ValidationError("unknown task/candidate pair")
