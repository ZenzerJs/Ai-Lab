class MigrationLock:
    def __init__(self) -> None:
        self.held = False

    def acquire(self) -> None:
        if self.held:
            raise RuntimeError("migration lock already held")
        self.held = True

    def release(self) -> None:
        self.held = False
