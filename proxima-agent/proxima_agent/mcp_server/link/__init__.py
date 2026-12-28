"""Makes the local agent reachable at a private HTTPS link."""


class PortMapError(Exception):
    """The router refused or did not answer a port-forwarding request."""


class LinkError(Exception):
    """`code` is a key the Proxima app maps to a message."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail
