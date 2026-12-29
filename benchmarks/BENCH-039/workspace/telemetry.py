class TraceBuffer:
    def __init__(self) -> None:
        self.events = []

    def log(self, provider: str, outcome: str) -> None:
        self.events.append((provider, outcome))
