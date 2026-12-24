from typing import Dict, List
from merge import deep_merge


class ConfigCascade:
    def __init__(self, layers: List[Dict]) -> None:
        self.layers = layers

    def resolve(self) -> Dict:
        out: Dict = {}
        for layer in self.layers:
            out = deep_merge(out, layer)
        return out
