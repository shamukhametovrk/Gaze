"""Gaze HTTP API client (stdlib only)."""
from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit


API_VERSION = 1


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never forward passwords or bearer tokens to a redirect target."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass
class ApiError(Exception):
    status: int
    body: dict[str, Any]

    @property
    def code(self) -> str:
        return str(self.body.get("code", ""))


class GazeApi:
    def __init__(self, base_url: str, timeout: float = 5):
        self.base_url = base_url
        self.timeout = timeout
        self.token: str | None = None
        self.connected: bool | None = None
        self.interval_revisions = False
        self.collector_name: str | None = None
        self.collector_name_prompt = False
        self._opener = urllib.request.build_opener(_NoRedirect())

    @property
    def base_url(self) -> str:
        return self._base_url

    @base_url.setter
    def base_url(self, value: str) -> None:
        self._base_url = self._normalize_base_url(value)
        self.api_url = self._base_url + "/api"

    @staticmethod
    def _normalize_base_url(value: str) -> str:
        """Validate and normalize a user's instance URL (never an API path)."""
        raw = str(value).strip()
        if not raw or any(c.isspace() or c in "\\?#" for c in raw):
            raise ValueError("Invalid Gaze server address")
        if "://" not in raw:
            if raw.lower().startswith(("http:", "https:")):
                raise ValueError("Invalid Gaze server address")
            raw = "https://" + raw
        try:
            parts = urlsplit(raw)
            port = parts.port  # force validation of malformed ports
        except ValueError as exc:
            raise ValueError("Invalid Gaze server address") from exc
        host = (parts.hostname or "").lower()
        if parts.scheme not in ("https", "http") or not host or port == 0 or parts.netloc.endswith(":"):
            raise ValueError("Enter a complete HTTPS Gaze server address")
        local_http = parts.scheme == "http" and host in ("localhost", "127.0.0.1")
        if parts.scheme != "https" and not local_http:
            raise ValueError("HTTP is allowed only for localhost or 127.0.0.1")
        if parts.username is not None or parts.password is not None:
            raise ValueError("Credentials must not be included in the server address")
        path = parts.path.rstrip("/")
        # Older saved configurations used to ask for the API URL. Accept that
        # exact suffix while keeping and displaying the instance base address.
        if path.endswith("/api/v1"):
            path = path[:-7].rstrip("/")
        elif path.endswith("/api"):
            path = path[:-4].rstrip("/")
        if path and any(segment in (".", "..", "api") or not re.fullmatch(r"[A-Za-z0-9._~-]+", segment)
                        for segment in path[1:].split("/")):
            raise ValueError("Invalid Gaze server path")
        netloc = parts.netloc
        normalized = urlunsplit((parts.scheme.lower(), netloc, path, "", ""))
        return normalized.rstrip("/")

    def check_api_version(self) -> int:
        """Fetch public health metadata before any credential can be sent."""
        self.api_url = self._base_url + "/api"
        try:
            _, result = self._request("GET", "/health", authenticated=False)
        except ApiError as exc:
            if exc.status != 404:
                raise
            self.api_url = self._base_url + "/api/v1"
            _, result = self._request("GET", "/health", authenticated=False)
        version = result.get("api_version")
        if type(version) is not int:
            raise ApiError(0, {"code": "api_version_missing"})
        if version != API_VERSION:
            raise ApiError(0, {"code": "api_version_unsupported", "api_version": version})
        self.interval_revisions = result.get("interval_revisions") is True
        self.connected = True
        return version

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None,
                 authenticated: bool = True):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if authenticated and self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.api_url + path, data=data, headers=headers, method=method)
        # Queue senders receive a session-specific cancellation event. Check
        # it at the network boundary, after request construction.
        cancel = getattr(self, "_send_cancel", None)
        if cancel is not None and cancel.is_set():
            raise OSError("Activity request cancelled")
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as response:
                raw = response.read()
                result = json.loads(raw) if raw else {}
                self.connected = True
                return response.status, result
        except urllib.error.HTTPError as error:
            self.connected = True
            raw = error.read()
            try:
                detail = json.loads(raw) if raw else {}
            except ValueError:
                detail = {}
            raise ApiError(error.code, detail) from error
        except OSError:
            self.connected = False
            raise

    def login(self, password: str, collector_id: str) -> str:
        self.check_api_version()
        _, result = self._request("POST", "/auth/sessions", {
            "password": password,
            "client_type": "windows_agent",
            "collector_id": collector_id,
        })
        self.token = result["session_token"]
        self.collector_name = result.get("collector_name")
        self.collector_name_prompt = bool(result.get("collector_name_prompt"))
        return result["session_id"]

    def rename_collector(self, collector_id: str, name: str) -> None:
        _, result = self._request("PUT", "/auth/collectors/" + str(collector_id), {"name": name})
        self.collector_name = result["name"]
        self.collector_name_prompt = False

    def send(self, events: list[dict[str, Any]], timeout: float | None = None) -> None:
        self._request("POST", "/activity-intervals/batch", {"events": events}, timeout=timeout)

    def logout(self, timeout: float = 3) -> bool:
        if not self.token:
            return True
        try:
            self._request("DELETE", "/auth/sessions/current", timeout=timeout)
            return True
        except ApiError as exc:
            return exc.status == 401 and exc.code == "session_invalid"
        except OSError:
            return False
        finally:
            self.token = None
