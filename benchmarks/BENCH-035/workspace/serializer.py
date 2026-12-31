import json
from typing import Dict, Any


def encode_payload(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True)


def decode_payload(raw: str) -> Dict[str, Any]:
    return json.loads(raw)
