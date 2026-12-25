from typing import Dict, List, Optional
from models import ProviderSpec


def select_fallback(specs: List[ProviderSpec], breakers: Dict, now: float) -> Optional[ProviderSpec]:
    for s in sorted(specs, key=lambda x: x.priority):
        if s.healthy and breakers[s.name].allow(now):
            return s
    return None
