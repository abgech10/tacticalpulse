"""
Request signing between the two TacticalPulse services (v6-C8). The only code both services import.

The browser only ever talks to the web app. When the web app forwards a Recruitment request, and when the
recruitment service asks the web app for a squad, a sign-up or the player catalogue, the request carries:

    X-TFA-User       the manager's user id, or "service" for a call made by a service itself
    X-TFA-Time       Unix time in seconds when the request was signed
    X-TFA-Signature  HMAC-SHA256, in hex, of the five lines below, keyed with TFA_INTERNAL_SECRET

    <user>\\n<time>\\n<METHOD>\\n<path>[?<query>]\\n<sha256 of the body, hex>

So the signature covers who the request is for, when it was made, what it asks for and every byte of its body:
changing any of them, or replaying it more than MAX_SKEW_S seconds later, makes it invalid. The secret comes from
the environment only; it is never written to a file, a database, a log or a response.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from typing import Mapping, Optional

USER_HEADER = "X-TFA-User"
TIME_HEADER = "X-TFA-Time"
SIGNATURE_HEADER = "X-TFA-Signature"
SERVICE_USER = "service"            # a call made by a service on its own behalf (catalogue, the one-time copy)
SECRET_ENV = "TFA_INTERNAL_SECRET"
MIN_SECRET_LENGTH = 16              # GUESS: shorter secrets are refused (treated as not set)
MAX_SKEW_S = 300                    # GUESS: a signature is valid this long either side of the receiver's clock
MAX_USER_DIGITS = 12

log = logging.getLogger("tfa.signing")


def secret_from_env(env: Optional[Mapping[str, str]] = None) -> Optional[bytes]:
    """The shared secret as bytes, or None when it is not set or too short (then every signed call is refused).
    Only the variable's name is ever logged, never its value."""
    value = (env if env is not None else os.environ).get(SECRET_ENV, "").strip()
    if not value:
        return None
    if len(value) < MIN_SECRET_LENGTH:
        log.warning("%s is shorter than %d characters and is ignored: service-to-service calls are refused",
                    SECRET_ENV, MIN_SECRET_LENGTH)
        return None
    return value.encode("utf-8")


def target(path: str, query: bytes | str = b"") -> str:
    """The signed request target: the path, plus '?' and the raw query string when there is one."""
    q = query.decode("latin-1") if isinstance(query, bytes) else (query or "")
    return f"{path}?{q}" if q else path


def canonical(user: str, timestamp: str, method: str, request_target: str, body: bytes) -> bytes:
    return "\n".join((user, timestamp, method.upper(), request_target,
                      hashlib.sha256(body or b"").hexdigest())).encode("utf-8")


def _mac(secret: bytes, user: str, timestamp: str, method: str, request_target: str, body: bytes) -> str:
    return hmac.new(secret, canonical(user, timestamp, method, request_target, body), hashlib.sha256).hexdigest()


def valid_user(user: str) -> bool:
    return user == SERVICE_USER or (user.isdigit() and len(user) <= MAX_USER_DIGITS and int(user) > 0)


def sign(secret: bytes, user: str, method: str, request_target: str, body: bytes = b"",
         now: Optional[float] = None) -> dict:
    """The three headers for one request. `request_target` is target(path, query) of the request as sent."""
    if not secret:
        raise ValueError(f"{SECRET_ENV} is not set")
    if not valid_user(str(user)):
        raise ValueError("The user must be a positive user id or 'service'")
    timestamp = str(int(time.time() if now is None else now))
    return {USER_HEADER: str(user), TIME_HEADER: timestamp,
            SIGNATURE_HEADER: _mac(secret, str(user), timestamp, method, request_target, body)}


def verify(secret: Optional[bytes], headers: Mapping[str, str], method: str, request_target: str, body: bytes = b"",
           now: Optional[float] = None, max_skew: float = MAX_SKEW_S) -> Optional[str]:
    """The signed user ("service" or a user id as text), or None when the signature is missing, malformed, too old
    or wrong, or when no secret is configured. Comparison in constant time."""
    if not secret:
        return None
    user = (headers.get(USER_HEADER) or "").strip()
    timestamp = (headers.get(TIME_HEADER) or "").strip()
    signature = (headers.get(SIGNATURE_HEADER) or "").strip().lower()
    if not user or not timestamp or not signature or not valid_user(user):
        return None
    if not timestamp.isdigit() or len(timestamp) > 12:
        return None
    current = time.time() if now is None else now
    if abs(current - int(timestamp)) > max_skew:
        return None
    expected = _mac(secret, user, timestamp, method, request_target, body)
    return user if hmac.compare_digest(expected, signature) else None
