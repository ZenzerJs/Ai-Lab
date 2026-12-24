from typing import Dict


def deep_merge(base: Dict, override: Dict) -> Dict:
    # Bug: mutates base in place
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = deep_merge(base[k], v)
        else:
            base[k] = v
    return base
