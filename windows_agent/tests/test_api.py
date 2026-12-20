import json
import io
import urllib.error

import pytest

from windows_agent.api import ApiError, GazeApi, _NoRedirect


class Response:
    status = 200

    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.value).encode()


class Opener:
    def __init__(self, values):
        self.values = iter(values)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        return Response(next(self.values))


@pytest.mark.parametrize("url", [
    "https://gaze.example",
    "https://gaze.example/",
    "https://gaze.example/api/v1",  # old saved config
    "http://localhost",
    "http://127.0.0.1:8080",
])
def test_base_address_validation_and_normalization(url):
    api = GazeApi(url)
    assert api.api_url == api.base_url + "/api"
    assert "/api/v1" not in api.base_url


@pytest.mark.parametrize("url", [
    "http://gaze.example",
    "http://localhost.example",
    "https://gaze.example/api/v2",
    "https://user:pass@gaze.example",
    "https://gaze.example?next=x",
    "gaze.example/gaze/../other",
    "gaze.example/gaze?next=x",
    "gaze.example/gaze#token",
    "user:pass@gaze.example/gaze",
    "http://gaze.example/gaze",
    "https:/gaze.example",
    "bad host/gaze",
    "",
])
def test_rejects_insecure_or_non_base_urls(url):
    with pytest.raises(ValueError):
        GazeApi(url)


@pytest.mark.parametrize(("address", "base"), [
    ("https://gaze.example", "https://gaze.example"),
    ("gaze.example", "https://gaze.example"),
    ("gaze.example/gaze", "https://gaze.example/gaze"),
    ("gaze.example:8443/gaze/", "https://gaze.example:8443/gaze"),
    ("https://gaze.example/gaze/api/v1", "https://gaze.example/gaze"),
])
def test_login_checks_api_version_without_auth_before_sending_password(address, base):
    api = GazeApi(address)
    assert api.base_url == base
    opener = Opener([{"status": "ok", "api_version": 1}, {"session_token": "secret", "session_id": "id"}])
    api._opener = opener
    api.login("password", "collector")
    health, login = opener.requests
    assert health.full_url == base + "/api/health"
    assert health.get_header("Authorization") is None
    assert login.full_url == base + "/api/auth/sessions"
    assert api.token == "secret"


@pytest.mark.parametrize("health", [{"status": "ok"}, {"api_version": "1"}, {"api_version": 2}])
def test_incompatible_api_stops_before_password_request(health):
    api = GazeApi("https://gaze.example")
    opener = Opener([health])
    api._opener = opener
    with pytest.raises(ApiError):
        api.login("password", "collector")
    assert len(opener.requests) == 1
    assert opener.requests[0].full_url.endswith("/health")


def test_redirects_are_not_followed():
    handler = _NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://other.example") is None


def test_legacy_server_fallback_checks_health_before_password():
    api = GazeApi("https://gaze.example")

    class LegacyOpener(Opener):
        def open(self, request, timeout):
            if request.full_url.endswith("/api/health"):
                self.requests.append(request)
                raise urllib.error.HTTPError(request.full_url, 404, "Not found", {}, io.BytesIO(b"{}"))
            return super().open(request, timeout)

    opener = LegacyOpener([{"api_version": 1}, {"session_token": "secret", "session_id": "id"}])
    api._opener = opener
    api.login("password", "collector")
    assert [r.full_url for r in opener.requests] == [
        "https://gaze.example/api/health",
        "https://gaze.example/api/v1/health",
        "https://gaze.example/api/v1/auth/sessions",
    ]
