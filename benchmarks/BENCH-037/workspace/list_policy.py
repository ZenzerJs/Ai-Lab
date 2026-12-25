from typing import List


def merge_lists(base: List, override: List, mode: str = "replace") -> List:
    # Bug: always appends instead of honoring replace mode
    return list(base) + list(override)
