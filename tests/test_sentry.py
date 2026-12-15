import importlib
import sys
import threading
from http.server import BaseHTTPRequestHandler
from http.server import HTTPServer

import pytest
import requests
import sentry_sdk

from auth_client_playground import create_app
from auth_client_playground import sentry


@pytest.fixture
def sentry_client(monkeypatch):
    """Give back the Sentry client set up during the test, then remove it."""
    monkeypatch.setenv("SENTRY_AGENT_HINTS", "0")
    yield sentry_sdk.get_client
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


def test_sentry_is_off_without_dsn(sentry_client):
    """Without SENTRY_DSN, nothing is reported."""
    create_app()

    assert not sentry_client().is_active()


def test_sentry_is_on_with_a_dsn(monkeypatch, sentry_client):
    """With SENTRY_DSN, the errors are reported without the secrets."""
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.invalid/1")
    monkeypatch.delenv("SENTRY_RELEASE", raising=False)
    create_app()

    options = sentry_client().options
    assert options["release"].startswith("auth-client-playground@")
    collection = options["data_collection"]
    assert collection["user_info"] is False
    assert collection["cookies"] == {"mode": "off"}
    assert collection["http_headers"]["request"]["mode"] == "allowlist"
    assert collection["http_bodies"] == []
    assert collection["url_query_params"] == {"mode": "off"}
    assert collection["stack_frame_variables"] is False


@pytest.fixture
def header_server():
    """Run an HTTP server, and give its URL and the headers it receives."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.extend(name.lower() for name in self.headers)
            self.send_response(204)
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/", received
    server.shutdown()
    thread.join()
    server.server_close()


def test_sentry_adds_no_header_to_the_requests(
    monkeypatch, sentry_client, header_server
):
    """The requests to the provider do not carry the Sentry trace headers."""
    url, received = header_server
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.invalid/1")
    create_app()

    requests.get(url, timeout=5)

    assert sentry_client().is_active()
    assert "user-agent" in received
    assert "sentry-trace" not in received
    assert "baggage" not in received


def test_sentry_release_from_the_environment(monkeypatch, sentry_client):
    """SENTRY_RELEASE replaces the default release."""
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.invalid/1")
    monkeypatch.setenv("SENTRY_RELEASE", "custom")
    create_app()

    assert sentry_client().options["release"] == "custom"


def test_sentry_dsn_without_the_extra(monkeypatch):
    """SENTRY_DSN without sentry-sdk stops the application."""
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)
    importlib.reload(sentry)
    monkeypatch.setenv("SENTRY_DSN", "https://key@sentry.invalid/1")
    try:
        with pytest.raises(RuntimeError, match="sentry extra"):
            sentry.setup_sentry()
    finally:
        monkeypatch.undo()
        importlib.reload(sentry)
