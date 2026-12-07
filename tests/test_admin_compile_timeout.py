"""
tests.test_admin_compile_timeout
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Admin basic auth selects the compilation timeout on /builds/sync.

:copyright: (c) 2026 Yoan Tournade.
:license: AGPL, see LICENSE for more details.
"""

import base64

import pytest
from flask import Flask

from latexonhttp.api import builds
from latexonhttp.docs import docs_app

SUCCESS_OUTPUT = {
    "status": "ok",
    "error": None,
    "pdf": b"%PDF-test",
    "log_files": {},
    "output_path": "output.pdf",
    "duration": 0.25,
    "logs": "",
    "commands": [],
    "is_timeout": False,
}


@pytest.fixture
def compile_client(monkeypatch, tmp_path):
    monkeypatch.delenv("ADMIN_BASIC_AUTH_USERNAME", raising=False)
    monkeypatch.delenv("ADMIN_BASIC_AUTH_PASSWORD", raising=False)
    monkeypatch.setattr(builds, "DEFAULT_COMPILE_TIMEOUT", 30)
    monkeypatch.setattr(builds, "ADMIN_COMPILE_TIMEOUT", 600)
    monkeypatch.setattr(builds, "create_job", lambda _metadata: None)
    monkeypatch.setattr(builds, "update_job", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        builds, "forward_resource_to_cache", lambda _resource, _data: (True, None)
    )
    monkeypatch.setattr(
        "latexonhttp.workspaces.filesystem.WORKSPACE_DIRECTORY", str(tmp_path)
    )
    received = {}

    def fake_latex_to_pdf(*_args, **kwargs):
        received.update(kwargs)
        return SUCCESS_OUTPUT

    monkeypatch.setattr(builds, "latexToPdf", fake_latex_to_pdf)
    app = Flask(__name__)
    app.register_blueprint(builds.builds_app, url_prefix="/builds")
    app.register_blueprint(docs_app)
    return app.test_client(), received


def configure_auth(monkeypatch):
    monkeypatch.setenv("ADMIN_BASIC_AUTH_USERNAME", "cache-admin")
    monkeypatch.setenv("ADMIN_BASIC_AUTH_PASSWORD", "secret")


def basic_auth_header(username="cache-admin", password="secret"):
    credentials = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode(
        "ascii"
    )
    return {"Authorization": f"Basic {credentials}"}


def post_compilation(client, headers=None):
    return client.post(
        "/builds/sync",
        json={"resources": [{"main": True, "content": "private TeX"}]},
        headers=headers or {},
    )


def test_valid_admin_auth_uses_admin_compile_timeout(compile_client, monkeypatch):
    client, received = compile_client
    configure_auth(monkeypatch)

    response = post_compilation(client, basic_auth_header())

    assert response.status_code == 201
    assert received["timeout"] == 600


def test_admin_timeout_can_be_unlimited(compile_client, monkeypatch):
    client, received = compile_client
    configure_auth(monkeypatch)
    monkeypatch.setattr(builds, "ADMIN_COMPILE_TIMEOUT", None)

    response = post_compilation(client, basic_auth_header())

    assert response.status_code == 201
    assert received["timeout"] is None


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer not-basic-auth"},
        basic_auth_header(username="wrong-user"),
        basic_auth_header(password="wrong-password"),
    ],
)
def test_missing_or_invalid_admin_auth_keeps_default_timeout(
    compile_client, monkeypatch, headers
):
    client, received = compile_client
    configure_auth(monkeypatch)

    response = post_compilation(client, headers)

    assert response.status_code == 201
    assert received["timeout"] == 30


def test_admin_auth_header_has_no_effect_without_configuration(compile_client):
    client, received = compile_client

    response = post_compilation(client, basic_auth_header())

    assert response.status_code == 201
    assert received["timeout"] == 30
