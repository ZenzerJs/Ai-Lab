from aggregator import group_sum


def test_group_sum_basic():
    rows = [{"k": "a", "v": 2}, {"k": "a", "v": 3}]
    assert group_sum(rows, "k", "v") == {"a": 5}
