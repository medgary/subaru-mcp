class TransportError(Exception):
    """Base transport failure."""


class TransportTimeout(TransportError):
    pass


class TransportDisconnected(TransportError):
    pass
