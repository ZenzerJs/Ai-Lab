from aggregator import group_sum
from joiner import inner_join


def test_join_preserves_left_then_right_input_order():
    left = [{"k": 2, "l": "b"}, {"k": 1, "l": "a"}, {"k": 2, "l": "c"}]
    right = [{"k": 2, "r": 9}, {"k": 1, "r": 4}, {"k": 2, "r": 3}]
    pairs = inner_join(left, right, "k")
    assert [(row["l"], row["r"]) for row in pairs] == [
        ("b", 9), ("b", 3), ("a", 4), ("c", 9), ("c", 3),
    ]


def test_group_sum_basic():
    rows = [{"k": "a", "v": 2}, {"k": "a", "v": 3}]
    assert group_sum(rows, "k", "v") == {"a": 5}
