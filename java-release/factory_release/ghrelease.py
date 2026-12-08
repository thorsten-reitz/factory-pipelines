"""GitHub Release anlegen, wiederholbar.

- Veröffentlichtes Release mit dem Tag vorhanden: nichts tun (Wiederholung nach einem späteren Fehler).
- Entwurf mit dem Tag vorhanden (abgebrochener früherer Versuch): Entwurf löschen, neu anlegen.
- Der Tag muss existieren und auf den gebauten Commit zeigen; Tags legt die Komponente nie an.
"""

from __future__ import annotations

from pathlib import Path

from .github import GitHub
from .log import fail, info, notice


def publish(gh: GitHub, tag: str, commit: str, title: str, notes: str, assets: list[Path], prerelease: bool) -> str:
    """Gibt 'created' oder 'exists' zurück."""
    tagged = gh.tag_commit(tag)
    if tagged is None:
        fail(f"Tag {tag} gibt es nicht; die Komponente legt keine Tags an")
    if tagged != commit:
        fail(f"Tag {tag} zeigt auf {tagged}, gebaut wurde {commit}. Tags werden nie verschoben: neue Version taggen")
    existing = gh.release_by_tag(tag)
    if existing is not None and not existing.get("draft"):
        notice(f"GitHub Release {tag} gibt es schon ({existing.get('html_url')}); nicht neu angelegt")
        return "exists"
    if existing is not None:
        info(f"Entwurf {tag} aus einem abgebrochenen Versuch wird gelöscht (der Tag bleibt)")
        gh.delete_release(existing)
    release = gh.create_release(tag, title, notes, prerelease)
    for path in assets:
        info(f"lade {path.name} hoch")
        gh.upload_asset(release, path)
    published = gh.publish_draft(release)
    info(f"GitHub Release {tag}: {published.get('html_url')}")
    return "created"
