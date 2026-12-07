"""
tests.test_auth
~~~~~~~~~~~~~~~
Unit tests for shared admin basic auth checks.

:copyright: (c) 2026 Yoan Tournade.
:license: AGPL, see LICENSE for more details.
"""

import base64

import pytest
from flask import Flask

from latexonhttp.utils.auth import (
    has_valid_admin_basic_auth,
    is_admin_basic_auth_configured,
)


@pytest.fixture(autouse=True)
def clear_admin_auth(monkeypatch):
    monkeypatch.delenv("ADMIN_BASIC_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_BASIC_AUTH_PASSWORD", raising=False)


def configure_auth(monkeypatch, username="cache-admin", password="secret"):
    monkeypatch.setenv("ADMIN_BASIC_AUTH_USERNAME", username)
    monkeypatch.setenv("ADMIN_BASIC_AUTH_PASSWORD", password)


def basic_auth_header(username="cache-admin", password="secret"):
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode(
        "ascii"
    )
    return {"Authorization": f"Basic {credentials}"}


def request_has_valid_auth(headers=None):
    app = Flask(__name__)
    with app.test_request_context("/", headers=headers or {}):
        return has_valid_admin_basic_auth()


@pytest.mark.parametrize(
    ("username", "password", "expected"),
    [
        (None, None, False),
        ("cache-admin", None, False),
        (None, "secret", False),
        ("cache-admin", "secret", True),
    ],
)
def test_admin_auth_requires_both_credentials(
    monkeypatch, username, password, expected
):
    if username is not None:
        monkeypatch.setenv("ADMIN_BASIC_AUTH_USERNAME", username)
    if password is not None:
        monkeypatch.setenv("ADMIN_BASIC_AUTH_PASSWORD", password)

    assert is_admin_basic_auth_configured() is expected


def test_admin_auth_check_is_false_without_configuration():
    assert request_has_valid_auth(basic_auth_header()) is False


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, False),
        ({"Authorization": "Bearer not-basic-auth"}, False),
        (basic_auth_header(username="wrong-user"), False),
        (basic_auth_header(password="wrong-password"), False),
        (basic_auth_header(), True),
    ],
)
def test_admin_auth_check_validates_request_credentials(monkeypatch, headers, expected):
    configure_auth(monkeypatch)

    assert request_has_valid_auth(headers) is expected


def test_admin_auth_check_supports_non_ascii_credentials(monkeypatch):
    configure_auth(monkeypatch, username="administrateur", password="mot-de-passe-é")

    assert (
        request_has_valid_auth(
            basic_auth_header(username="administrateur", password="mot-de-passe-é")
        )
        is True
    )
