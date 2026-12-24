from typing import Dict


def diff_configs(before: Dict, after: Dict) -> Dict:
    added = {k: v for k, v in after.items() if k not in before}
    removed = {k: v for k, v in before.items() if k not in after}
    changed = {k: (before[k], after[k]) for k in after if k in before and before[k] != after[k]}
    return {"added": added, "removed": removed, "changed": changed}
