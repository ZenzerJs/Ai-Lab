from typing import Dict, List, Optional
from models import ProviderSpec


def select_fallback(specs: List[ProviderSpec], breakers: Dict, now: float) -> Optional[ProviderSpec]:
    # Bug: picks lowest priority instead of highest healthy allowed provider
    for s in sorted(specs, key=lambda x: x.priority, reverse=True):
        if s.healthy and breakers[s.name].allow(now):
            return s
    return None
