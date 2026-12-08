"""Kleiner HTTP-Client auf urllib.

Header-Namen sind in HTTP unabhängig von Groß- und Kleinschreibung, und GitHub und GHCR schicken sie
klein (link, www-authenticate). Antworten kommen deshalb mit klein geschriebenen Header-Namen zurück;
Aufrufer fragen nur nach klein geschriebenen Namen. Netzwerkfehler werden zu HttpError, nie zu
"nicht gefunden".
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any


class HttpError(Exception):
    """Keine HTTP-Antwort (Netzwerk, Zeitüberschreitung)."""


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict[str, str]

    def json(self) -> Any:
        try:
            return json.loads(self.body or b"null")
        except ValueError as error:
            raise HttpError(f"Antwort ist kein JSON: {error}") from error

    def text(self, limit: int = 500) -> str:
        return self.body.decode("utf-8", "replace").strip()[:limit]


def lower_headers(message) -> dict[str, str]:
    return {name.lower(): value for name, value in message.items()}


def request(
    method: str,
    url: str,
    headers: dict[str, str] | None = None,
    data: bytes | None = None,
    timeout: float = 60,
    attempts: int = 1,
) -> Response:
    """Eine Anfrage; jede HTTP-Antwort (auch 4xx/5xx) kommt als Response zurück.

    attempts > 1 wiederholt nur bei Netzwerkfehlern und 502/503/504, mit kurzer Pause.
    """
    last: Exception | None = None
    delay = float(os.environ.get("FACTORY_RELEASE_RETRY_DELAY", "2"))
    for attempt in range(attempts):
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as answer:
                return Response(answer.status, answer.read(), lower_headers(answer.headers))
        except urllib.error.HTTPError as error:
            with error:
                response = Response(error.code, error.read(), lower_headers(error.headers or {}))
            if response.status in (502, 503, 504) and attempt + 1 < attempts:
                time.sleep(delay * (attempt + 1))
                continue
            return response
        except (urllib.error.URLError, OSError) as error:
            last = error
            if attempt + 1 < attempts:
                time.sleep(delay * (attempt + 1))
    raise HttpError(f"{method} {url.split('?')[0]}: {last}")
