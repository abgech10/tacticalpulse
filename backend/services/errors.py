"""Service-layer errors; backend/main.py maps each to an HTTP status."""


class NotFound(Exception):        # 404
    pass


class Conflict(Exception):        # 409: the request clashes with the current state
    pass


class Unauthorized(Exception):    # 401: not signed in / wrong password
    pass


class Forbidden(Exception):       # 403: signed in but not allowed
    pass


class TooManyRequests(Exception):  # 429: a daily limit is reached (v6-C7d: friendlies)
    pass
