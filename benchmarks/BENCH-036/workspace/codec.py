import json
from typing import Any


def dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


def loads(raw: str) -> Any:
    return json.loads(raw)
