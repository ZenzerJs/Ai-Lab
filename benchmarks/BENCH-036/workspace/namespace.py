class NamespaceController:
    def __init__(self, l1, l2, tags) -> None:
        self.l1 = l1
        self.l2 = l2
        self.tags = tags

    def clear(self, ns: str) -> int:
        prefix = f"{ns}:"
        self.l1.clear_prefix(prefix)
        removed = self.l2.clear_prefix(prefix)
        # Bug: forgets to clean tag index for cleared keys
        return len(removed)
