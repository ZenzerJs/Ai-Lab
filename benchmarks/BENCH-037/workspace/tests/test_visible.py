from merge import deep_merge


def test_merge_override():
    res = deep_merge({"a": 1, "b": {"x": 1}}, {"b": {"y": 2}})
    assert res == {"a": 1, "b": {"x": 1, "y": 2}}
