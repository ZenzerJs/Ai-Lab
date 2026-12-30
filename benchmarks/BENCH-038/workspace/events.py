class EventLog:
    def __init__(self) -> None:
        self.records = []

    def emit(self, kind: str, detail: str) -> None:
        self.records.append((kind, detail))
