"""Original byte-only synthetic fixtures; never run patch code or model calls."""
from copy import deepcopy
import json
import unittest

from manifest import (
    ValidationError, ValidationLimits, audit_shared_artifacts, canonical_bytes,
    candidate_id_for, digest_json, judge_payload,
    load_json, sha256, task_id_for, validate_manifest,
)
from gold_sidecar import validate_gold_sidecar


def build_fixture():
    """Invented repo/commit IDs; no real project data."""
    manifest = {"schema_version": 1, "study_id": "synthetic-pilot", "tasks": [], "shared_artifacts": []}
    public = {}
    private = {}
    labels = []

    def put(pool, data):
        digest = sha256(data)
        pool[digest] = data
        return digest

    for split, suffix, letter in (("dev", "a", "a"), ("heldout", "b", "b")):
        task = {
            "family_id": "family-" + suffix, "split": split,
            "source_repo": "github.com/example/library" + suffix,
            "base_commit": letter * 40,
            "contract_sha256": put(public, ("Synthetic contract " + suffix).encode()),
            "observable_tests_sha256": put(public, ("Synthetic tests " + suffix).encode()),
            "candidates": [],
        }
        task["task_id"] = task_id_for(manifest["study_id"], task)
        for patch, label in ((b"", "FAIL"), (("Synthetic patch " + suffix).encode(),
                                                "PASS" if split == "dev" else "UNDETERMINED")):
            patch_digest = put(public, patch)
            candidate_id = candidate_id_for(task["task_id"], patch_digest)
            task["candidates"].append({
                "candidate_id": candidate_id, "patch_sha256": patch_digest,
            })
            labels.append({
                "task_id": task["task_id"], "candidate_id": candidate_id,
                "label": label,
                "evidence_sha256": put(private, ("Private review " + candidate_id).encode()),
            })
        task["candidates"].sort(key=lambda candidate: candidate["candidate_id"])
        manifest["tasks"].append(task)
    manifest["tasks"].sort(key=lambda task: task["task_id"])
    sidecar = {
        "schema_version": 1, "manifest_sha256": digest_json(manifest),
        "labels": sorted(labels, key=lambda entry: (entry["task_id"], entry["candidate_id"])),
    }
    return manifest, public, sidecar, private


def rekey(manifest):
    """Reseal derived IDs after deliberately mutating identity for tests."""
    for task in manifest["tasks"]:
        task["task_id"] = task_id_for(manifest["study_id"], task)
        for candidate in task["candidates"]:
            candidate["candidate_id"] = candidate_id_for(task["task_id"], candidate["patch_sha256"])
        task["candidates"].sort(key=lambda candidate: candidate["candidate_id"])
    manifest["tasks"].sort(key=lambda task: task["task_id"])
    return manifest


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.manifest, self.public, self.sidecar, self.private = build_fixture()
        self.manifest_hash = digest_json(self.manifest)
        self.sidecar_hash = digest_json(self.sidecar)

    def valid(self, manifest=None, public=None):
        manifest = self.manifest if manifest is None else manifest
        public = self.public if public is None else public
        return validate_manifest(manifest, public, digest_json(manifest))

    def valid_gold(self, sidecar=None, private=None):
        sidecar = self.sidecar if sidecar is None else sidecar
        private = self.private if private is None else private
        return validate_gold_sidecar(
            sidecar, self.manifest, self.public, private, self.manifest_hash,
            digest_json(sidecar),
        )

    def test_stable_replay_and_noop_digest_distinct_identity(self):
        first = self.valid()
        second = self.valid(load_json(json.dumps(self.manifest, indent=2).encode()))
        self.assertEqual(first, self.manifest_hash)
        self.assertEqual(first, second)
        self.assertEqual(self.valid_gold(), self.sidecar_hash)
        self.assertEqual(canonical_bytes(self.manifest), canonical_bytes(build_fixture()[0]))
        common = [
            c["candidate_id"] for t in self.manifest["tasks"]
            for c in t["candidates"] if c["patch_sha256"] == sha256(b"")
        ]
        self.assertEqual(len(common), 2)
        self.assertEqual(len(set(common)), 2)

    def test_task_identity_stable_when_candidate_set_changes(self):
        changed = deepcopy(self.manifest)
        task = changed["tasks"][0]
        original_id = task["task_id"]
        patch = b"An additional synthetic candidate"
        digest = sha256(patch)
        task["candidates"].append({
            "candidate_id": candidate_id_for(original_id, digest), "patch_sha256": digest,
        })
        rekey(changed)
        self.assertEqual(task["task_id"], original_id)
        self.assertNotEqual(digest_json(changed), self.manifest_hash)
        self.assertEqual(self.valid(changed, {**self.public, digest: patch}), digest_json(changed))
        with self.assertRaisesRegex(ValidationError, "frozen digest"):
            validate_manifest(changed, {**self.public, digest: patch}, self.manifest_hash)

    def test_mutated_task_identity_refused(self):
        malformed = deepcopy(self.manifest)
        malformed["tasks"][0]["base_commit"] = "f" * 40
        with self.assertRaisesRegex(ValidationError, "task_id"):
            self.valid(malformed)

    def test_mutated_patch_identity_refused(self):
        malformed = deepcopy(self.manifest)
        malformed["tasks"][0]["candidates"][0]["candidate_id"] = "patch_" + "f" * 64
        with self.assertRaisesRegex(ValidationError, "candidate_id"):
            self.valid(malformed)

    def test_family_cross_split_refused_even_when_rekeyed(self):
        split = deepcopy(self.manifest)
        split["tasks"][1]["family_id"] = split["tasks"][0]["family_id"]
        rekey(split)
        with self.assertRaisesRegex(ValidationError, "family straddles"):
            self.valid(split)

    def test_repo_cross_split_alias_family_refused(self):
        split = deepcopy(self.manifest)
        split["tasks"][1]["source_repo"] = split["tasks"][0]["source_repo"]
        rekey(split)
        with self.assertRaisesRegex(ValidationError, "repository straddles"):
            self.valid(split)

    def test_identical_contract_cross_split_refused(self):
        split = deepcopy(self.manifest)
        split["tasks"][1]["contract_sha256"] = split["tasks"][0]["contract_sha256"]
        rekey(split)
        with self.assertRaisesRegex(ValidationError, "identical contract straddles"):
            self.valid(split)

    def test_uppercase_repo_alias_and_git_suffix_refused(self):
        for alias in ("github.com/Example/Librarya", "github.com/example/librarya.git"):
            with self.subTest(alias=alias):
                malformed = deepcopy(self.manifest)
                malformed["tasks"][0]["source_repo"] = alias
                rekey(malformed)
                with self.assertRaisesRegex(ValidationError, "canonical"):
                    self.valid(malformed)

    def test_duplicate_task_refused(self):
        malformed = deepcopy(self.manifest)
        malformed["tasks"].insert(0, deepcopy(malformed["tasks"][0]))
        with self.assertRaisesRegex(ValidationError, "duplicate task"):
            self.valid(malformed)

    def test_duplicate_candidate_refused(self):
        malformed = deepcopy(self.manifest)
        candidates = malformed["tasks"][0]["candidates"]
        candidates.insert(0, deepcopy(candidates[0]))
        with self.assertRaisesRegex(ValidationError, "duplicate or unsorted candidate"):
            self.valid(malformed)

    def test_order_frozen_in_lists(self):
        malformed = deepcopy(self.manifest)
        malformed["tasks"].reverse()
        with self.assertRaisesRegex(ValidationError, "unsorted task"):
            self.valid(malformed)
        malformed = deepcopy(self.manifest)
        malformed["tasks"][0]["candidates"].reverse()
        with self.assertRaisesRegex(ValidationError, "unsorted candidate"):
            self.valid(malformed)

    def test_no_gold_metadata_in_public_schema(self):
        for level in ("manifest", "task", "candidate"):
            with self.subTest(level=level):
                malformed = deepcopy(self.manifest)
                target = ({
                    "manifest": malformed, "task": malformed["tasks"][0],
                    "candidate": malformed["tasks"][0]["candidates"][0],
                }[level])
                target["gold_label"] = "PASS"
                with self.assertRaisesRegex(ValidationError, "unexpected or missing"):
                    self.valid(malformed)

    def test_duplicate_json_keys_and_invalid_json(self):
        for payload in (b'{"task":{"id":"x","id":"y"}}', b'{"a":NaN}', b'{"a":Infinity}',
                        b'{"a":-Infinity}', b'{"a":1e400}', b'{"a":-1e400}', b'{', b'\xff'):
            with self.subTest(payload=payload):
                with self.assertRaises(ValidationError):
                    load_json(payload)

    def test_wrong_version_split_and_hash_refused(self):
        for key, value in (("schema_version", True), ("schema_version", 2)):
            malformed = deepcopy(self.manifest)
            malformed[key] = value
            with self.assertRaisesRegex(ValidationError, "schema_version"):
                self.valid(malformed)
        malformed = deepcopy(self.manifest)
        malformed["tasks"][0]["split"] = "test"
        with self.assertRaisesRegex(ValidationError, "invalid split"):
            self.valid(malformed)
        malformed = deepcopy(self.manifest)
        malformed["tasks"][0]["contract_sha256"] = "z" * 64
        with self.assertRaisesRegex(ValidationError, "invalid SHA-256"):
            self.valid(malformed)

    def test_missing_extra_mutable_tampered_artifacts_refused(self):
        digest = next(iter(self.public))
        missing = dict(self.public)
        missing.pop(digest)
        extra = {**self.public, sha256(b"extra"): b"extra"}
        mutable = {**self.public, digest: bytearray(self.public[digest])}
        tampered = {**self.public, digest: b"tampered"}
        for pool in (missing, extra, mutable, tampered):
            with self.subTest(pool_type=str(type(pool.get(digest)))):
                with self.assertRaises(ValidationError):
                    self.valid(public=pool)

    def test_empty_contract_refused(self):
        malformed = deepcopy(self.manifest)
        task = malformed["tasks"][0]
        public = dict(self.public)
        public.pop(task["contract_sha256"])
        task["contract_sha256"] = sha256(b"")
        rekey(malformed)
        with self.assertRaisesRegex(ValidationError, "empty contract"):
            self.valid(malformed, public)

    def test_source_manifest_digest_binding(self):
        changed = deepcopy(self.manifest)
        changed["study_id"] = "new-study"
        rekey(changed)
        with self.assertRaisesRegex(ValidationError, "frozen digest mismatch"):
            validate_manifest(changed, self.public, self.manifest_hash)

    def test_gold_sidecar_not_judge_input(self):
        task = self.manifest["tasks"][0]
        candidate = task["candidates"][0]
        payload = judge_payload(
            self.manifest, self.public, self.manifest_hash,
            task["task_id"], candidate["candidate_id"],
        )
        self.assertEqual(set(payload), {
            "schema_version", "task_id", "candidate_id", "contract_text", "patch_text",
        })
        self.assertEqual(payload["contract_text"], self.public[task["contract_sha256"]].decode())
        self.assertEqual(payload["patch_text"], self.public[candidate["patch_sha256"]].decode())
        serialized = canonical_bytes(payload)
        self.assertNotIn(b"Private review", serialized)
        self.assertNotIn(b"gold_label", serialized)
        self.assertNotIn(b"observable_tests_sha256", serialized)
        self.assertNotIn(b"github.com/example", serialized)
        self.assertEqual(payload, judge_payload(
            self.manifest, dict(self.public), self.manifest_hash,
            task["task_id"], candidate["candidate_id"],
        ))
        with self.assertRaisesRegex(ValidationError, "artifact set differs"):
            judge_payload(self.manifest, {**self.public, **self.private}, self.manifest_hash,
                          task["task_id"], candidate["candidate_id"])

    def test_judge_unknown_candidate_and_non_utf8_refused(self):
        task = self.manifest["tasks"][0]
        other_candidate = self.manifest["tasks"][1]["candidates"][0]["candidate_id"]
        with self.assertRaisesRegex(ValidationError, "unknown task/candidate"):
            judge_payload(self.manifest, self.public, self.manifest_hash,
                          task["task_id"], other_candidate)
        malformed = deepcopy(self.manifest)
        target = malformed["tasks"][0]
        digest = sha256(b"\xff")
        target["candidates"].append({
            "candidate_id": candidate_id_for(target["task_id"], digest),
            "patch_sha256": digest,
        })
        rekey(malformed)
        with self.assertRaisesRegex(ValidationError, "must be UTF-8"):
            judge_payload(malformed, {**self.public, digest: b"\xff"}, digest_json(malformed),
                          target["task_id"], candidate_id_for(target["task_id"], digest))

    def test_sidecar_wrong_manifest_malformed_label_and_missing_extra(self):
        malformed = deepcopy(self.sidecar)
        malformed["manifest_sha256"] = "f" * 64
        with self.assertRaisesRegex(ValidationError, "different manifest"):
            self.valid_gold(malformed)
        malformed = deepcopy(self.sidecar)
        malformed["labels"][0]["label"] = "INCONCLUSIVE"
        with self.assertRaisesRegex(ValidationError, "invalid reference label"):
            self.valid_gold(malformed)
        malformed = deepcopy(self.sidecar)
        malformed["labels"].pop()
        with self.assertRaisesRegex(ValidationError, "exactly once"):
            self.valid_gold(malformed)
        malformed = deepcopy(self.sidecar)
        malformed["labels"][0]["judge_verdict"] = "PASS"
        with self.assertRaisesRegex(ValidationError, "unexpected or missing"):
            self.valid_gold(malformed)

    def test_sidecar_duplicate_unknown_pair_and_order_refused(self):
        malformed = deepcopy(self.sidecar)
        malformed["labels"][1] = deepcopy(malformed["labels"][0])
        with self.assertRaisesRegex(ValidationError, "duplicate"):
            self.valid_gold(malformed)
        malformed = deepcopy(self.sidecar)
        malformed["labels"][0]["candidate_id"] = "patch_" + "f" * 64
        with self.assertRaisesRegex(ValidationError, "unknown"):
            self.valid_gold(malformed)
        malformed = deepcopy(self.sidecar)
        malformed["labels"].reverse()
        with self.assertRaisesRegex(ValidationError, "unsorted"):
            self.valid_gold(malformed)

    def test_gold_digest_and_evidence_tampering_refused(self):
        changed = deepcopy(self.sidecar)
        changed["labels"][0]["label"] = (
            "PASS" if changed["labels"][0]["label"] != "PASS" else "FAIL"
        )
        with self.assertRaisesRegex(ValidationError, "frozen digest mismatch"):
            validate_gold_sidecar(changed, self.manifest, self.public, self.private,
                                  self.manifest_hash, self.sidecar_hash)
        digest = next(iter(self.private))
        with self.assertRaisesRegex(ValidationError, "artifact hash mismatch"):
            self.valid_gold(private={**self.private, digest: b"tampered"})

    def test_gold_public_evidence_overlap_refused(self):
        malformed = deepcopy(self.sidecar)
        malformed["labels"][0]["evidence_sha256"] = next(iter(self.public))
        with self.assertRaisesRegex(ValidationError, "overlaps public"):
            self.valid_gold(malformed)

    def test_gold_evidence_exact_private_pool_required(self):
        missing = dict(self.private)
        missing.pop(next(iter(missing)))
        extra = {**self.private, sha256(b"unrelated"): b"unrelated"}
        for pool in (missing, extra):
            with self.subTest(length=len(pool)):
                with self.assertRaisesRegex(ValidationError, "artifact set differs"):
                    self.valid_gold(private=pool)

    def test_judge_requires_exact_string_ids_and_returns_matched_str(self):
        class EqualityTrap:
            equality_calls = 0

            def __eq__(self, other):
                self.equality_calls += 1
                return True

        class StrSubclass(str):
            pass

        task = self.manifest["tasks"][0]
        tid = task["task_id"]
        cid = task["candidates"][0]["candidate_id"]
        trap = EqualityTrap()
        for bad in (trap, StrSubclass(tid), 1, None, b"task"):
            with self.subTest(type=type(bad)):
                with self.assertRaisesRegex(ValidationError, "exact strings"):
                    judge_payload(self.manifest, self.public, self.manifest_hash, bad, cid)
                with self.assertRaisesRegex(ValidationError, "exact strings"):
                    judge_payload(self.manifest, self.public, self.manifest_hash, tid, bad)
        self.assertEqual(trap.equality_calls, 0)
        payload = judge_payload(self.manifest, self.public, self.manifest_hash, tid, cid)
        self.assertIs(type(payload["task_id"]), str)
        self.assertIs(type(payload["candidate_id"]), str)
        self.assertEqual((payload["task_id"], payload["candidate_id"]), (tid, cid))

    def test_finite_byte_limits_configured_and_exact_bounds(self):
        largest = max(map(len, self.public.values()))
        total = sum(map(len, self.public.values()))
        limits = ValidationLimits(max_artifact_bytes=largest, max_total_artifact_bytes=total)
        self.assertEqual(validate_manifest(self.manifest, self.public, self.manifest_hash, limits),
                         self.manifest_hash)
        with self.assertRaisesRegex(ValidationError, "per-artifact byte limit"):
            validate_manifest(self.manifest, self.public, self.manifest_hash,
                              ValidationLimits(max_artifact_bytes=largest - 1))
        with self.assertRaisesRegex(ValidationError, "total artifact byte limit"):
            validate_manifest(self.manifest, self.public, self.manifest_hash,
                              ValidationLimits(max_total_artifact_bytes=total - 1))
        for key, value in (("max_artifact_bytes", True), ("max_artifact_bytes", 0),
                           ("max_artifact_bytes", 16 * 1024 * 1024 + 1),
                           ("max_total_artifact_bytes", 256 * 1024 * 1024 + 1),
                           ("max_judge_payload_bytes", float("inf")),
                           ("max_judge_payload_bytes", 16 * 1024 * 1024 + 1)):
            with self.subTest(key=key, value=value):
                with self.assertRaisesRegex(ValidationError, "bounded positive integer"):
                    ValidationLimits(**{key: value})
        with self.assertRaisesRegex(ValidationError, "invalid validation limits"):
            validate_manifest(self.manifest, self.public, self.manifest_hash, None)

    def test_private_artifact_byte_limits(self):
        # Public bytes are short; private review records are deliberately longer.
        public_max = max(map(len, self.public.values()))
        self.assertGreater(max(map(len, self.private.values())), public_max)
        with self.assertRaisesRegex(ValidationError, "private: per-artifact byte limit"):
            validate_gold_sidecar(self.sidecar, self.manifest, self.public, self.private,
                                  self.manifest_hash, self.sidecar_hash,
                                  ValidationLimits(max_artifact_bytes=public_max))
        public_total = sum(map(len, self.public.values()))
        self.assertGreater(sum(map(len, self.private.values())), public_total)
        with self.assertRaisesRegex(ValidationError, "private: total artifact byte limit"):
            validate_gold_sidecar(self.sidecar, self.manifest, self.public, self.private,
                                  self.manifest_hash, self.sidecar_hash,
                                  ValidationLimits(max_total_artifact_bytes=public_total))

    def test_judge_payload_cap_counts_actual_serialized_bytes(self):
        task = self.manifest["tasks"][0]
        candidate = task["candidates"][0]
        tid, cid = task["task_id"], candidate["candidate_id"]
        payload = judge_payload(self.manifest, self.public, self.manifest_hash, tid, cid)
        exact = len(canonical_bytes(payload))
        raw = len(self.public[task["contract_sha256"]]) + len(self.public[candidate["patch_sha256"]])
        self.assertGreater(exact, raw)
        self.assertEqual(judge_payload(self.manifest, self.public, self.manifest_hash, tid, cid,
                                       ValidationLimits(max_judge_payload_bytes=exact)), payload)
        with self.assertRaisesRegex(ValidationError, "serialized judge payload byte limit"):
            judge_payload(self.manifest, self.public, self.manifest_hash, tid, cid,
                          ValidationLimits(max_judge_payload_bytes=exact - 1))
        with self.assertRaisesRegex(ValidationError, "raw judge text byte limit"):
            judge_payload(self.manifest, self.public, self.manifest_hash, tid, cid,
                          ValidationLimits(max_judge_payload_bytes=raw - 1))

    def test_judge_unicode_payload_byte_limit(self):
        manifest = deepcopy(self.manifest)
        task = manifest["tasks"][0]
        patch = ("\u2603" * 30).encode("utf-8")
        digest = sha256(patch)
        cid = candidate_id_for(task["task_id"], digest)
        task["candidates"].append({"candidate_id": cid, "patch_sha256": digest})
        rekey(manifest)
        public = {**self.public, digest: patch}
        frozen = digest_json(manifest)
        payload = judge_payload(manifest, public, frozen, task["task_id"], cid)
        raw = len(public[task["contract_sha256"]]) + len(patch)
        non_ascii_json_length = len(json.dumps(payload, sort_keys=True, separators=(",", ":"),
                                              ensure_ascii=False).encode("utf-8"))
        exact = len(canonical_bytes(payload))
        self.assertGreater(exact, non_ascii_json_length)
        self.assertGreater(non_ascii_json_length, raw)
        with self.assertRaisesRegex(ValidationError, "serialized judge payload byte limit"):
            judge_payload(manifest, public, frozen, task["task_id"], cid,
                          ValidationLimits(max_judge_payload_bytes=non_ascii_json_length))
        self.assertEqual(judge_payload(manifest, public, frozen, task["task_id"], cid,
                                       ValidationLimits(max_judge_payload_bytes=exact)), payload)

    def _overlap(self, role):
        manifest = deepcopy(self.manifest)
        dev = next(task for task in manifest["tasks"] if task["split"] == "dev")
        held = next(task for task in manifest["tasks"] if task["split"] == "heldout")
        if role == "observable_tests":
            old = held["observable_tests_sha256"]
            digest = dev["observable_tests_sha256"]
            held["observable_tests_sha256"] = digest
        else:
            orig = next(c for c in dev["candidates"] if c["patch_sha256"] != sha256(b""))
            target = next(c for c in held["candidates"] if c["patch_sha256"] != sha256(b""))
            old, digest = target["patch_sha256"], orig["patch_sha256"]
            target["patch_sha256"] = digest
        public = dict(self.public)
        public.pop(old)
        return rekey(manifest), public, digest

    def test_empty_noop_overlap_automatically_disclosed(self):
        self.assertEqual(audit_shared_artifacts(self.manifest, self.public, self.manifest_hash), [{
            "sha256": sha256(b""), "role": "patch", "disposition": "empty_noop",
            "reason": "Common empty no-op patch bytes",
        }])

    def test_nonempty_patch_and_observable_test_overlap_require_declaration(self):
        for role in ("patch", "observable_tests"):
            with self.subTest(role=role):
                manifest, public, digest = self._overlap(role)
                with self.assertRaisesRegex(ValidationError, "undeclared"):
                    self.valid(manifest, public)
                manifest["shared_artifacts"] = [{
                    "sha256": digest, "role": role, "reason": "Deliberate synthetic common artifact",
                }]
                frozen = digest_json(manifest)
                self.assertEqual(self.valid(manifest, public), frozen)
                report = audit_shared_artifacts(manifest, public, frozen)
                self.assertEqual([row for row in report if row["disposition"] == "declared_nonempty"], [{
                    "sha256": digest, "role": role, "disposition": "declared_nonempty",
                    "reason": "Deliberate synthetic common artifact",
                }])
                changed = deepcopy(manifest)
                changed["shared_artifacts"][0]["reason"] = "Changed declaration"
                with self.assertRaisesRegex(ValidationError, "frozen digest mismatch"):
                    validate_manifest(changed, public, frozen)
                declared_wrong_role = deepcopy(manifest)
                declared_wrong_role["shared_artifacts"][0]["role"] = (
                    "patch" if role == "observable_tests" else "observable_tests"
                )
                with self.assertRaisesRegex(ValidationError, "mismatched"):
                    self.valid(declared_wrong_role, public)

    def test_cross_role_overlap_refused_even_if_declared(self):
        manifest = deepcopy(self.manifest)
        dev = next(task for task in manifest["tasks"] if task["split"] == "dev")
        held = next(task for task in manifest["tasks"] if task["split"] == "heldout")
        old = held["observable_tests_sha256"]
        digest = dev["contract_sha256"]
        held["observable_tests_sha256"] = digest
        public = dict(self.public)
        public.pop(old)
        manifest["shared_artifacts"] = [{
            "sha256": digest, "role": "observable_tests", "reason": "Misleading declaration",
        }]
        rekey(manifest)
        with self.assertRaisesRegex(ValidationError, "cross-role"):
            self.valid(manifest, public)

    def test_stale_empty_and_malformed_declarations_refused(self):
        manifest = deepcopy(self.manifest)
        for digest in (sha256(b""), manifest["tasks"][0]["contract_sha256"], "f" * 64):
            with self.subTest(digest=digest):
                manifest["shared_artifacts"] = [{
                    "sha256": digest, "role": "patch", "reason": "Unnecessary declaration",
                }]
                with self.assertRaisesRegex(ValidationError, "stale or unnecessary"):
                    self.valid(manifest)
        manifest, public, digest = self._overlap("patch")
        for reason in ("", " ", "trailing ", "line\nbreak", "a" * 501, False):
            with self.subTest(reason=reason):
                manifest["shared_artifacts"] = [{"sha256": digest, "role": "patch", "reason": reason}]
                with self.assertRaisesRegex(ValidationError, "bounded nonblank reason"):
                    self.valid(manifest, public)
        manifest["shared_artifacts"] = [
            {"sha256": digest, "role": "patch", "reason": "One"},
            {"sha256": digest, "role": "patch", "reason": "Two"},
        ]
        with self.assertRaisesRegex(ValidationError, "duplicate or unsorted"):
            self.valid(manifest, public)

    def test_declarations_and_private_evidence_do_not_enter_judge_payload(self):
        manifest, public, digest = self._overlap("patch")
        manifest["shared_artifacts"] = [{
            "sha256": digest, "role": "patch", "reason": "Synthetic disclosure reason",
        }]
        task = manifest["tasks"][0]
        candidate = task["candidates"][0]
        payload = judge_payload(manifest, public, digest_json(manifest),
                                task["task_id"], candidate["candidate_id"])
        self.assertNotIn(b"shared_artifacts", canonical_bytes(payload))
        self.assertNotIn(b"Synthetic disclosure reason", canonical_bytes(payload))


if __name__ == "__main__":
    unittest.main()
