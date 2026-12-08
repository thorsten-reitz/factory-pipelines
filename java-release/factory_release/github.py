"""GitHub-REST-API: Releases, Tags, Umgebungen, Pakete. Nur 404 bedeutet "gibt es nicht"."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from pathlib import Path
from typing import Any

from . import http
from .log import fail


class GitHubError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GitHub:
    def __init__(self, repo: str | None = None, token: str | None = None, api: str | None = None) -> None:
        self.repo = repo or os.environ.get("GITHUB_REPOSITORY") or fail("GITHUB_REPOSITORY ist nicht gesetzt")
        self.token = token if token is not None else os.environ.get("GITHUB_TOKEN", "")
        self.api = (api or os.environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")

    # --- Grundlagen -------------------------------------------------------------------------

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        data: bytes | None = None,
        content_type: str | None = None,
    ) -> http.Response:
        url = path if path.startswith("http") else f"{self.api}{path}"
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            data = json.dumps(body).encode()
            content_type = "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        try:
            return http.request(method, url, headers, data, timeout=120, attempts=3 if method == "GET" else 1)
        except http.HttpError as error:
            raise GitHubError(str(error)) from error

    def _expect(self, response: http.Response, what: str, ok: tuple[int, ...] = (200, 201, 204)) -> http.Response:
        if response.status not in ok:
            raise GitHubError(f"{what}: HTTP {response.status} {response.text(300)}", response.status)
        return response

    def get(self, path: str, what: str) -> Any | None:
        """JSON der Antwort, None bei 404, sonst GitHubError."""
        response = self.call("GET", path)
        if response.status == 404:
            return None
        return self._expect(response, what, (200,)).json()

    def paginate(self, path: str, what: str) -> list[Any]:
        items: list[Any] = []
        url: str | None = path
        while url:
            response = self._expect(self.call("GET", url), what, (200,))
            items += response.json() or []
            match = re.search(r'<([^>]+)>;\s*rel="next"', response.headers.get("link", ""))
            url = match.group(1) if match else None
        return items

    # --- Releases und Tags ------------------------------------------------------------------

    def release_by_tag(self, tag: str) -> dict | None:
        """Release mit diesem Tag, auch als Entwurf (Entwürfe liefert /releases/tags/ nicht)."""
        for release in self.paginate(f"/repos/{self.repo}/releases?per_page=100", "Releases lesen"):
            if release.get("tag_name") == tag:
                return release
        return None

    def published_release(self, tag: str) -> bool:
        """True, wenn ein veröffentlichtes (nicht Entwurf) Release mit diesem Tag existiert."""
        found = self.get(f"/repos/{self.repo}/releases/tags/{urllib.parse.quote(tag)}", f"Release {tag} lesen")
        return found is not None

    def create_release(self, tag: str, name: str, body: str, prerelease: bool) -> dict:
        response = self.call(
            "POST",
            f"/repos/{self.repo}/releases",
            {"tag_name": tag, "name": name, "body": body, "draft": True, "prerelease": prerelease},
        )
        return self._expect(response, f"Release {tag} anlegen", (201,)).json()

    def upload_asset(self, release: dict, path: Path) -> None:
        url = re.sub(r"\{.*\}$", "", release["upload_url"])
        query = urllib.parse.urlencode({"name": path.name})
        response = self.call("POST", f"{url}?{query}", data=path.read_bytes(), content_type="application/octet-stream")
        self._expect(response, f"{path.name} hochladen", (201,))

    def publish_draft(self, release: dict) -> dict:
        response = self.call("PATCH", f"/repos/{self.repo}/releases/{release['id']}", {"draft": False})
        return self._expect(response, f"Release {release.get('tag_name')} veröffentlichen", (200,)).json()

    def delete_release(self, release: dict) -> None:
        response = self.call("DELETE", f"/repos/{self.repo}/releases/{release['id']}")
        self._expect(response, f"Entwurf {release.get('tag_name')} löschen", (204,))

    def tag_commit(self, tag: str) -> str | None:
        """Commit, auf den der Tag zeigt (auch annotiert), None ohne Tag."""
        ref = self.get(f"/repos/{self.repo}/git/ref/tags/{urllib.parse.quote(tag)}", f"Tag {tag} lesen")
        if ref is None:
            return None
        obj = ref.get("object") or {}
        while obj.get("type") == "tag":
            tag_object = self.get(f"/repos/{self.repo}/git/tags/{obj['sha']}", f"Tag-Objekt {tag} lesen")
            if tag_object is None:
                raise GitHubError(f"Tag-Objekt von {tag} fehlt")
            obj = tag_object.get("object") or {}
        return obj.get("sha")

    # --- Umgebungen, Regeln, Pakete ----------------------------------------------------------

    def environment(self, name: str) -> dict | None:
        return self.get(f"/repos/{self.repo}/environments/{urllib.parse.quote(name)}", f"Umgebung {name} lesen")

    def rulesets(self) -> list[dict]:
        found = []
        for summary in self.paginate(f"/repos/{self.repo}/rulesets?includes_parents=true&per_page=100", "Regelsätze lesen"):
            detail = self.get(f"/repos/{self.repo}/rulesets/{summary['id']}", "Regelsatz lesen")
            if detail is not None:
                found.append(detail)
        return found

    def container_package_exists(self, owner: str, package: str) -> bool:
        """GHCR-Paket über die Paket-API: False nur, wenn Organisation und Nutzer beide 404 melden."""
        name = urllib.parse.quote(package, safe="")
        for kind in ("orgs", "users"):
            response = self.call("GET", f"/{kind}/{owner}/packages/container/{name}")
            if response.status == 200:
                return True
            if response.status != 404:
                raise GitHubError(f"Paket {owner}/{package} lesen: HTTP {response.status} {response.text(200)}", response.status)
        return False
