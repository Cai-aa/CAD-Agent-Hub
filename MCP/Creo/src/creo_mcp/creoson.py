"""Local, serialized CREOSON JSON API client."""

from __future__ import annotations

import json
from contextlib import suppress
from http.client import HTTPConnection, HTTPException
from threading import RLock
from urllib.parse import urlsplit


class CreosonError(RuntimeError):
    """A CREOSON transport, protocol, or application error."""

    def __init__(self, message: str, **details):
        super().__init__(message)
        self.details = details


class CreosonTransportError(CreosonError):
    """The response did not establish whether CREOSON completed a request."""


class CreosonClient:
    def __init__(self, url: str, timeout: float = 60, creo_version: int | None = None):
        endpoint = urlsplit(url)
        if (
            endpoint.scheme != "http"
            or endpoint.hostname not in {"127.0.0.1", "::1"}
            or endpoint.username is not None
            or endpoint.query
            or endpoint.fragment
            or not endpoint.path
        ):
            raise ValueError("Use a local CREOSON HTTP URL, e.g. http://127.0.0.1:9056/creoson.")
        self.host = endpoint.hostname
        self.port = endpoint.port or 80
        self.path = endpoint.path
        self.timeout = timeout
        self.creo_version = creo_version
        self._session_id = ""
        self._version_configured = False
        self.transaction = RLock()

    def _request(
        self, command: str, function: str, data: dict | None = None, *, timeout: float | None = None
    ) -> dict:
        request = {
            "sessionId": self._session_id,
            "command": command,
            "function": function,
            "data": data,
        }
        body = json.dumps(request, allow_nan=False)
        connection = HTTPConnection(self.host, self.port, timeout=timeout or self.timeout)
        try:
            connection.request("POST", self.path, body, {"Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                raise CreosonTransportError(
                    f"CREOSON {command}:{function} returned HTTP {response.status}."
                )
            result = json.loads(response.read())
        except (OSError, HTTPException) as error:
            raise CreosonTransportError(
                f"CREOSON transport error for {command}:{function} at {self.host}:{self.port}: {error}"
            ) from error
        except ValueError as error:
            raise CreosonTransportError(f"Invalid JSON from CREOSON {command}:{function}.") from error
        finally:
            connection.close()

        status = result.get("status") if isinstance(result, dict) else None
        if not isinstance(status, dict) or not isinstance(status.get("error"), bool):
            raise CreosonTransportError(f"Invalid status from CREOSON {command}:{function}.")
        if status["error"]:
            raise CreosonError(f"CREOSON {command}:{function}: {status.get('message', 'failed')}")
        return result

    def _ensure_session(self) -> None:
        if not self._session_id:
            session_id = self._request("connection", "connect").get("sessionId")
            if not isinstance(session_id, str) or not session_id:
                raise CreosonError("CREOSON did not return a session ID.")
            self._session_id = session_id
            self._version_configured = False

    def call(
        self, command: str, function: str, data: dict | None = None,
        *, write: bool = False, version_sensitive: bool = False, redact_error: bool = False,
    ) -> dict:
        with self.transaction:
            if version_sensitive and self.creo_version is None:
                raise CreosonError(
                    "This operation needs the connected Creo major version. "
                    "Start the MCP with --creo-version, for example --creo-version 13."
                )
            self._ensure_session()
            if version_sensitive and self.creo_version >= 7 and not self._version_configured:
                self._request("creo", "set_creo_version", {"version": self.creo_version})
                self._version_configured = True

            try:
                result = self._request(command, function, data).get("data")
            except CreosonTransportError as error:
                if write:
                    raise CreosonError(str(error), write_outcome="unknown") from error
                raise
            except CreosonError:
                if redact_error:
                    raise CreosonError(f"CREOSON {command}:{function} rejected the request.") from None
                raise
            if result is None and write:
                return {"write_accepted": True}
            if not isinstance(result, dict):
                details = {"write_accepted": True} if write else {}
                raise CreosonError(f"No data object from CREOSON {command}:{function}.", **details)
            if write:
                return {**result, "write_accepted": True}
            return result

    def is_creo_running(self) -> bool:
        with self.transaction:
            result = self._request("connection", "is_creo_running", timeout=min(5, self.timeout)).get("data")
            if not isinstance(result, dict) or not isinstance(result.get("running"), bool):
                raise CreosonError("CREOSON did not report its Creo connection state.")
            return result["running"]

    def close(self) -> None:
        with self.transaction:
            if self._session_id:
                try:
                    with suppress(CreosonError):
                        self._request("connection", "disconnect", timeout=min(5, self.timeout))
                finally:
                    self._session_id = ""
                    self._version_configured = False
