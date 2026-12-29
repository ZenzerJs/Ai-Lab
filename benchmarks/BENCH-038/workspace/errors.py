class MigrationError(Exception):
    pass


class ChecksumMismatchError(MigrationError):
    pass
