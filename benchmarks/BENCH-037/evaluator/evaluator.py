import hashlib
import sys

def fail(name, err):
    print("REASON: config_propagation_error")
    print(f"{name}: {err}")
    sys.exit(1)

try:
    from bucketing import bucket_for
    from diff import diff_configs
    from errors import FlagCycleError
    from evaluator_engine import FlagEvaluator
    from list_policy import merge_lists
    from merge import deep_merge
    from models import FlagRule

    # 1. Non-mutating deep merge
    base = {"nested": {"a": 1, "items": [1]}}
    merged = deep_merge(base, {"nested": {"b": 2}})
    assert "b" not in base["nested"]
    assert merged["nested"]["a"] == 1 and merged["nested"]["b"] == 2

    # 2. List override semantics
    assert merge_lists([1, 2], [3], mode="replace") == [3]
    assert merge_lists([1, 2], [3], mode="append") == [1, 2, 3]

    # 3. Deterministic SHA-256 bucketing
    expected = int.from_bytes(hashlib.sha256(b"feat:u42").digest()[:8], "big") % 100
    assert bucket_for("feat", "u42") == expected

    # 4. Prereq cycle detection
    fe = FlagEvaluator({
        "a": FlagRule("a", 100, prereqs=("b",)),
        "b": FlagRule("b", 100, prereqs=("a",)),
    })
    try:
        fe.is_enabled("a", "u1")
        fail("prereqs", "expected FlagCycleError")
    except FlagCycleError:
        pass

    # 5. Audit diff includes removed keys
    d = diff_configs({"a": 1, "b": 2}, {"b": 3, "c": 4})
    assert d["added"] == {"c": 4}
    assert d["removed"] == {"a": 1}
    assert d["changed"] == {"b": (2, 3)}
except Exception as exc:
    fail("check", exc)
print("OK")
