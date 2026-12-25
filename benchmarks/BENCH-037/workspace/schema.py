from typing import Dict, Iterable


def require_keys(cfg: Dict, keys: Iterable[str]) -> None:
    missing = [k for k in keys if k not in cfg]
    if missing:
        raise KeyError(f"Missing keys: {missing}")
