class GatewayError(Exception):
    pass


class RateLimitExceeded(GatewayError):
    pass


class CircuitOpenError(GatewayError):
    pass
