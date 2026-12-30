from typing import Dict, List


class SchemaState:
    def __init__(self) -> None:
        self.applied: List[str] = []
        self.checksums: Dict[str, str] = {}
        self.cursors: Dict[str, int] = {}
        self.data: Dict[str, list] = {}
