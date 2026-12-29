from typing import Dict


def parse_env(pairs: Dict[str, str], prefix: str = "APP_") -> Dict[str, str]:
    return {k[len(prefix):].lower(): v for k, v in pairs.items() if k.startswith(prefix)}
