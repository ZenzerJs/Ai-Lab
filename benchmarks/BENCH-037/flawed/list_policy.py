from typing import List


def merge_lists(base: List, override: List, mode: str = "replace") -> List:
    if mode == "replace":
        return list(override)
    if mode == "append":
        return list(base) + list(override)
    raise ValueError(f"Unknown list merge mode: {mode}")
