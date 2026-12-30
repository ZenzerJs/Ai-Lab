"""Offline verifier-study manifest scaffold. No model or code execution.

This is deliberately independent of Ai-Lab's existing campaign runner/ledger.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import re
from dataclasses import dataclass
from typing import Any

SCHEMA_VERSION = 1
MAX_JSON_BYTES = 2_000_000
MAX_TASKS = 200
MAX_CANDIDATES_PER_TASK = 32
MAX_SHARED_ARTIFACTS = 200
MAX_SHARED_REASON_CHARS = 500
SHA_RE = re.compile(r"[0-9a-f]{64}")
SLUG_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
REPO_RE = re.compile(r"github[.]com/[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9][a-z0-9_.-]{0,99}")
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
SPLITS = frozenset({"dev", "heldout"})
MANIFEST_KEYS = frozenset({"schema_version", "study_id", "tasks", "shared_artifacts"})
SHARED_ARTIFACT_KEYS = frozenset({"sha256", "role", "reason"})
SHAREABLE_ROLES = frozenset({"patch", "observable_tests"})
IDENTITY_KEYS = (
    "family_id", "split", "source_repo", "base_commit",
    "contract_sha256", "observable_tests_sha256",
)
TASK_KEYS = frozenset((*IDENTITY_KEYS, "task_id", "candidates"))
CANDIDATE_KEYS = frozenset({"candidate_id", "patch_sha256"})


class ValidationError(ValueError):
    """Manifest, sidecar, or independently pinned artifact failed validation."""


@dataclass(frozen=True)
class ValidationLimits:
    """Finite limits for one validation invocation (bytes, not token counts)."""

    max_artifact_bytes: int = 2 * 1024 * 1024
    max_total_artifact_bytes: int = 64 * 1024 * 1024
    max_judge_payload_bytes: int = 512 * 1024

    def __post_init__(self) -> None:
        require_limits(self)


def require_limits(limits: ValidationLimits) -> None:
    if type(limits) is not ValidationLimits:
        raise ValidationError("invalid validation limits")
    for value, ceiling, field in (
        (limits.max_artifact_bytes, 16 * 1024 * 1024, "max_artifact_bytes"),
        (limits.max_total_artifact_bytes, 256 * 1024 * 1024, "max_total_artifact_bytes"),
        (limits.max_judge_payload_bytes, 16 * 1024 * 1024, "max_judge_payload_bytes"),
    ):
        if type(value) is not int or not 1 <= value <= ceiling:
            raise ValidationError(f"{field}: expected a bounded positive integer")


DEFAULT_LIMITS = ValidationLimits()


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

    def finite_float(value: str) -> float:
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValidationError("nonfinite JSON number")
        return parsed

    try:
        return json.loads(
            data.decode("utf-8"), object_pairs_hook=strict_dict,
            parse_constant=reject_constant, parse_float=finite_float,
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
    limits: ValidationLimits = DEFAULT_LIMITS,
) -> None:
    """Check exact artifact pool and finite byte budgets before hashing."""
    require_limits(limits)
    if (type(artifacts) is not dict or len(artifacts) != len(expected)
            or set(artifacts) != expected):
        raise ValidationError(f"{where}: artifact set differs from manifest")
    total_bytes = 0
    for expected_hash, data in artifacts.items():
        require_hash(expected_hash, where)
        if type(data) is not bytes:
            raise ValidationError(f"{where}: artifact must be immutable bytes")
        if len(data) > limits.max_artifact_bytes:
            raise ValidationError(f"{where}: per-artifact byte limit exceeded")
        total_bytes += len(data)
        if total_bytes > limits.max_total_artifact_bytes:
            raise ValidationError(f"{where}: total artifact byte limit exceeded")
    for expected_hash, data in artifacts.items():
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


def _shared_declarations(manifest: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Exact, sorted declarations of deliberate shared nonempty artifacts."""
    records = manifest["shared_artifacts"]
    if type(records) is not list or len(records) > MAX_SHARED_ARTIFACTS:
        raise ValidationError("invalid shared_artifacts list")
    declarations: dict[str, dict[str, str]] = {}
    previous_hash = ""
    for record in records:
        require_keys(record, SHARED_ARTIFACT_KEYS, "shared artifact")
        digest = require_hash(record["sha256"], "shared artifact sha256")
        if digest <= previous_hash:
            raise ValidationError("duplicate or unsorted shared artifact declaration")
        previous_hash = digest
        role = record["role"]
        if type(role) is not str or role not in SHAREABLE_ROLES:
            raise ValidationError("invalid shared artifact role")
        reason = record["reason"]
        if (
            type(reason) is not str or not 1 <= len(reason) <= MAX_SHARED_REASON_CHARS
            or not reason.isprintable() or reason.strip() != reason
        ):
            raise ValidationError("shared artifact needs a bounded nonblank reason")
        declarations[digest] = record
    return declarations


def _cross_split_report(
    manifest: dict[str, Any], artifacts: dict[str, bytes],
    declarations: dict[str, dict[str, str]],
) -> list[dict[str, str]]:
    """Audit exact byte identity; not semantic duplicate or memorization detection."""
    usage: dict[str, dict[str, set[str]]] = {}
    for task in manifest["tasks"]:
        split = task["split"]
        pairs = [
            ("contract", task["contract_sha256"]),
            ("observable_tests", task["observable_tests_sha256"]),
        ] + [("patch", c["patch_sha256"]) for c in task["candidates"]]
        for role, digest in pairs:
            usage.setdefault(digest, {}).setdefault(split, set()).add(role)
    report: list[dict[str, str]] = []
    observed_declarations: set[str] = set()
    for digest, split_roles in sorted(usage.items()):
        if len(split_roles) < 2:
            continue
        roles = set().union(*split_roles.values())
        if len(roles) != 1 or not roles.issubset(SHAREABLE_ROLES):
            raise ValidationError("cross-role or non-shareable artifact straddles splits")
        role = next(iter(roles))
        if role == "patch" and not artifacts[digest]:
            report.append({
                "sha256": digest, "role": role,
                "disposition": "empty_noop", "reason": "Common empty no-op patch bytes",
            })
            continue
        declaration = declarations.get(digest)
        if declaration is None or declaration["role"] != role:
            raise ValidationError("undeclared or mismatched nonempty shared artifact")
        observed_declarations.add(digest)
        report.append({
            "sha256": digest, "role": role,
            "disposition": "declared_nonempty", "reason": declaration["reason"],
        })
    if set(declarations) != observed_declarations:
        raise ValidationError("stale or unnecessary shared artifact declaration")
    return report


def audit_shared_artifacts(
    manifest: dict[str, Any], artifacts: dict[str, bytes],
    expected_manifest_sha256: str, limits: ValidationLimits = DEFAULT_LIMITS,
) -> list[dict[str, str]]:
    """Return deterministic disclosure records only after full validation."""
    validate_manifest(manifest, artifacts, expected_manifest_sha256, limits)
    return _cross_split_report(manifest, artifacts, _shared_declarations(manifest))


def validate_manifest(
    manifest: dict[str, Any], artifacts: dict[str, bytes],
    expected_manifest_sha256: str, limits: ValidationLimits = DEFAULT_LIMITS,
) -> str:
    """Validate against an *externally supplied* immutable digest.

    Only known public metadata and referenced bytes may enter this function.
    Family IDs come from a trusted curator; semantic alias/near-duplicate
    discovery is not implemented here.
    """
    require_limits(limits)
    require_keys(manifest, MANIFEST_KEYS, "manifest")
    require_version(manifest["schema_version"])
    study = manifest["study_id"]
    require_slug(study, "study_id")
    declarations = _shared_declarations(manifest)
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
    verify_artifacts(artifacts, expected_artifacts, "public", limits)
    if any(not artifacts[digest] for digest in must_be_nonempty):
        raise ValidationError("empty contract or observable-test artifact")
    _cross_split_report(manifest, artifacts, declarations)
    return digest


def judge_payload(
    manifest: dict[str, Any], artifacts: dict[str, bytes],
    expected_manifest_sha256: str, task_id: str, candidate_id: str,
    limits: ValidationLimits = DEFAULT_LIMITS,
) -> dict[str, Any]:
    """Build a minimal, public-only payload; never accept gold as input.

    Only the selected UTF-8 contract and patch enter the judge envelope.
    The test adapter is separate. Actual process isolation, data sanitation,
    and judge prompt injection resistance remain explicit future gates.
    """
    if type(task_id) is not str or type(candidate_id) is not str:
        raise ValidationError("judge task and candidate IDs must be exact strings")
    validate_manifest(manifest, artifacts, expected_manifest_sha256, limits)
    for task in manifest["tasks"]:
        if task["task_id"] != task_id:
            continue
        for candidate in task["candidates"]:
            if candidate["candidate_id"] != candidate_id:
                continue
            contract_bytes = artifacts[task["contract_sha256"]]
            patch_bytes = artifacts[candidate["patch_sha256"]]
            if len(contract_bytes) + len(patch_bytes) > limits.max_judge_payload_bytes:
                raise ValidationError("raw judge text byte limit exceeded")
            try:
                contract = contract_bytes.decode("utf-8")
                patch = patch_bytes.decode("utf-8")
            except UnicodeError as exc:
                raise ValidationError("judge text must be UTF-8") from exc
            payload = {
                "schema_version": SCHEMA_VERSION,
                "task_id": task["task_id"], "candidate_id": candidate["candidate_id"],
                "contract_text": contract, "patch_text": patch,
            }
            if len(canonical_bytes(payload)) > limits.max_judge_payload_bytes:
                raise ValidationError("serialized judge payload byte limit exceeded")
            return payload
    raise ValidationError("unknown task/candidate pair")
