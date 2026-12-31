import sys

def fail(name, err):
    print("REASON: query_pipeline_violation")
    print(f"{name}: {err}")
    sys.exit(1)

try:
    from aggregator import group_sum
    from joiner import inner_join
    from planner import optimize_steps
    from serializer import serialize_rows
    from window import sliding_mean

    # 1. Filter pushdown keeps filters ahead of non-filters in original order
    steps = [{"op": "map", "id": 1}, {"op": "filter", "id": 2}, {"op": "sort", "id": 3}, {"op": "filter", "id": 4}]
    assert [s["id"] for s in optimize_steps(steps)] == [2, 4, 1, 3]

    # 2. Group sum ignores None values
    rows = [{"k": "a", "v": 2}, {"k": "a", "v": None}, {"k": "b", "v": 5}]
    assert group_sum(rows, "k", "v") == {"a": 2, "b": 5}

    # 3. Sliding mean divides by actual window length
    assert sliding_mean([10.0, 20.0, 30.0], 2) == [10.0, 15.0, 25.0]

    # 4. Inner join emits full Cartesian match for duplicate keys
    joined = inner_join(
        [{"id": 1, "l": "x"}],
        [{"id": 1, "r": 10}, {"id": 1, "r": 20}, {"id": 2, "r": 30}],
        "id",
    )
    assert len(joined) == 2 and [r["r"] for r in joined] == [10, 20]

    # 5. Canonical sorted compact JSON serialization
    assert serialize_rows({"b": 1, "a": 2}) == '{"a":2,"b":1}'
except Exception as exc:
    fail("check", exc)
print("OK")
