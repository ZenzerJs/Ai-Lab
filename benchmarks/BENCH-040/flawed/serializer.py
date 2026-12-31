import json


def serialize_rows(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))
