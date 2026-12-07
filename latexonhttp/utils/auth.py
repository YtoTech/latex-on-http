"""
latexonhttp.utils.auth
~~~~~~~~~~~~~~~~~~~~~
HTTP authentication utilities.

:copyright: (c) 2026 Yoan Tournade.
:license: AGPL, see LICENSE for more details.
"""

import functools
import hmac
import os

from flask import request

BASIC_AUTH_CHALLENGE = 'Basic realm="LaTeX-On-HTTP caches", charset="UTF-8"'


def is_admin_basic_auth_configured():
    """Whether both admin basic auth credentials are configured."""
    return bool(os.getenv("ADMIN_BASIC_AUTH_USERNAME")) and bool(
        os.getenv("ADMIN_BASIC_AUTH_PASSWORD")
    )


def has_valid_admin_basic_auth():
    """Whether the current request supplies valid admin basic auth credentials."""
    username = os.getenv("ADMIN_BASIC_AUTH_USERNAME") or ""
    password = os.getenv("ADMIN_BASIC_AUTH_PASSWORD") or ""
    if not username or not password:
        return False

    authorization = request.authorization
    authorization_type = ""
    supplied_username = ""
    supplied_password = ""
    if authorization is not None:
        authorization_type = (authorization.type or "").lower()
        supplied_username = authorization.username or ""
        supplied_password = authorization.password or ""
    # Always compare both values, without revealing which one mismatched.
    username_matches = hmac.compare_digest(
        supplied_username.encode("utf-8"), username.encode("utf-8")
    )
    password_matches = hmac.compare_digest(
        supplied_password.encode("utf-8"), password.encode("utf-8")
    )
    return authorization_type == "basic" and username_matches and password_matches


def require_basic_auth(endpoint):
    """Protect an administration endpoint when credentials are configured."""

    @functools.wraps(endpoint)
    def protected_endpoint(*args, **kwargs):
        if not is_admin_basic_auth_configured():
            return endpoint(*args, **kwargs)
        if not has_valid_admin_basic_auth():
            return (
                {
                    "error": "UNAUTHORIZED",
                    "message": "Valid basic auth credentials are required.",
                },
                401,
                {"WWW-Authenticate": BASIC_AUTH_CHALLENGE},
            )
        return endpoint(*args, **kwargs)

    return protected_endpoint
