class QueueError(Exception):
    pass


class CycleError(QueueError):
    pass


class LeaseExpiredError(QueueError):
    pass
