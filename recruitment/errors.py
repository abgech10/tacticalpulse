"""Errors of the recruitment service; recruitment/app.py maps each to an HTTP status."""


class NotFound(Exception):        # 404
    pass


class Unavailable(Exception):     # 503: the web app could not be reached, or refused this service's signature
    pass


UNAVAILABLE_MESSAGE = "Recruitment is temporarily unavailable"
