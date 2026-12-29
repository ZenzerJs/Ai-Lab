import json


def serialize_rows(obj):
    # Bug: non-deterministic key order
    return json.dumps(obj, sort_keys=False)
