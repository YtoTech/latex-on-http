"""
tests.test_api_caches_auth
~~~~~~~~~~~~~~~~~~~~~~~~~
Unit tests for optional basic auth on cache administration endpoints.

:copyright: (c) 2026 Yoan Tournade.
:license: AGPL, see LICENSE for more details.
"""

import base64

import pytest
from flask import Flask

from latexonhttp.api import caches
from latexonhttp.utils.auth import BASIC_AUTH_CHALLENGE

CACHE_METADATA = {"cached_resources": {}, "total_size": 0}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("ADMIN_BASIC_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_BASIC_AUTH_PASSWORD", raising=False)
    monkeypatch.setattr(
        caches, "get_cache_metadata_snapshot", lambda: (True, CACHE_METADATA)
    )
    monkeypatch.setattr(caches, "reset_cache", lambda: (True, None))
    monkeypatch.setattr(
        caches,
        "are_resources_in_cache",
        lambda resources: (
            True,
            [{**resource, "hit": True} for resource in resources],
        ),
    )
    app = Flask(__name__)
    app.register_blueprint(caches.caches_app, url_prefix="/caches")
    return app.test_client()


def configure_auth(monkeypatch, username="cache-admin", password="secret"):
    monkeypatch.setenv("ADMIN_BASIC_AUTH_USERNAME", username)
    monkeypatch.setenv("ADMIN_BASIC_AUTH_PASSWORD", password)


def basic_auth_header(username="cache-admin", password="secret"):
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode(
        "ascii"
    )
    return {"Authorization": f"Basic {credentials}"}


@pytest.mark.parametrize(("method", "expected_status"), [("get", 200), ("delete", 204)])
def test_cache_admin_endpoints_stay_public_without_configuration(
    client, method, expected_status
):
    response = getattr(client, method)("/caches/resources")

    assert response.status_code == expected_status


@pytest.mark.parametrize("configured_variable", ["username", "password"])
def test_cache_admin_endpoints_stay_public_with_partial_configuration(
    client, monkeypatch, configured_variable
):
    variable = (
        "ADMIN_BASIC_AUTH_USERNAME"
        if configured_variable == "username"
        else "ADMIN_BASIC_AUTH_PASSWORD"
    )
    monkeypatch.setenv(variable, "configured")

    assert client.get("/caches/resources").status_code == 200
    assert client.delete("/caches/resources").status_code == 204


@pytest.mark.parametrize("method", ["get", "delete"])
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-basic-auth"},
        basic_auth_header(username="wrong-user"),
        basic_auth_header(password="wrong-password"),
    ],
)
def test_cache_admin_endpoints_reject_invalid_credentials(
    client, monkeypatch, method, headers
):
    configure_auth(monkeypatch)

    response = getattr(client, method)("/caches/resources", headers=headers)

    assert response.status_code == 401
    assert response.get_json() == {
        "error": "UNAUTHORIZED",
        "message": "Valid basic auth credentials are required.",
    }
    assert response.headers["WWW-Authenticate"] == BASIC_AUTH_CHALLENGE


@pytest.mark.parametrize(("method", "expected_status"), [("get", 200), ("delete", 204)])
def test_cache_admin_endpoints_accept_valid_credentials(
    client, monkeypatch, method, expected_status
):
    configure_auth(monkeypatch)

    response = getattr(client, method)("/caches/resources", headers=basic_auth_header())

    assert response.status_code == expected_status


def test_cache_admin_auth_supports_non_ascii_credentials(client, monkeypatch):
    configure_auth(monkeypatch, username="administrateur", password="mot-de-passe-é")

    response = client.get(
        "/caches/resources",
        headers=basic_auth_header(username="administrateur", password="mot-de-passe-é"),
    )

    assert response.status_code == 200


def test_check_cached_stays_public_when_auth_is_configured(client, monkeypatch):
    configure_auth(monkeypatch)

    response = client.post(
        "/caches/resources/check_cached",
        json={"resources": [{"hash": "sha256:test"}]},
    )

    assert response.status_code == 200
    assert response.get_json() == {"resources": {"sha256:test": {"hit": True}}}
