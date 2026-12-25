from typing import Dict


def matches_attrs(user_attrs: Dict[str, object], rule_attrs: Dict[str, object]) -> bool:
    return all(user_attrs.get(k) == v for k, v in rule_attrs.items())
