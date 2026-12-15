class UnusedError(Exception):
    pass


class WebError(UnusedError):
    pass


class LoginError(WebError):
    pass


class QuotaError(WebError):
    pass


class BlockedError(WebError):
    pass
