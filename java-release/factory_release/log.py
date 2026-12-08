"""Meldungen, Annotationen und Ergebnisse.

Regel aus dem ersten Release von off-catalogue: stdout gehört in GitHub Actions niemandem. Ergebnisse
gehen nach $GITHUB_OUTPUT, Meldungen und Annotationen (::error::, ::warning::) auf stderr. Der Runner
liest Workflow-Befehle auch auf stderr. Ein Workflow, der stdout eines Befehls auffängt
(x=$(...)), bekommt so nie eine Annotation in sein Ergebnis.
"""

from __future__ import annotations

import contextlib
import os
import sys
import uuid
from typing import Iterator, NoReturn


class Failure(Exception):
    """Ein Fehler mit einer Meldung für Menschen; die CLI macht daraus ::error:: und Exit 1."""


def in_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def _escape(message: str) -> str:
    # Workflow-Befehle sind einzeilig: Zeilenumbrüche würden die Meldung in der Zusammenfassung abschneiden
    return message.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def info(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def notice(message: str) -> None:
    print(f"HINWEIS: {message}", file=sys.stderr, flush=True)
    if in_actions():
        print(f"::notice::{_escape(message)}", file=sys.stderr, flush=True)


def warn(message: str) -> None:
    print(f"WARNUNG: {message}", file=sys.stderr, flush=True)
    if in_actions():
        print(f"::warning::{_escape(message)}", file=sys.stderr, flush=True)


def error(message: str) -> None:
    print(f"FEHLER: {message}", file=sys.stderr, flush=True)
    if in_actions():
        print(f"::error::{_escape(message)}", file=sys.stderr, flush=True)


def fail(message: str) -> NoReturn:
    raise Failure(message)


def fail_all(problems: list[str], headline: str) -> None:
    """Bricht mit allen Problemen auf einmal ab, falls es welche gibt."""
    if problems:
        fail(f"{headline} ({len(problems)}):\n  - " + "\n  - ".join(problems))


@contextlib.contextmanager
def group(title: str) -> Iterator[None]:
    if in_actions():
        print(f"::group::{_escape(title)}", file=sys.stderr, flush=True)
    else:
        print(f"== {title}", file=sys.stderr, flush=True)
    try:
        yield
    finally:
        if in_actions():
            print("::endgroup::", file=sys.stderr, flush=True)


def write_outputs(values: dict[str, str]) -> None:
    """Schritt-Ausgaben: an $GITHUB_OUTPUT angehängt, außerhalb von GitHub Actions auf stdout.

    Mehrzeilige Werte bekommen die Heredoc-Form mit zufälligem Begrenzer.
    """
    lines = []
    for key, value in values.items():
        value = str(value)
        if "\n" in value:
            delimiter = f"EOF_{uuid.uuid4().hex}"
            lines.append(f"{key}<<{delimiter}\n{value}\n{delimiter}\n")
        else:
            lines.append(f"{key}={value}\n")
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as out:
            out.write("".join(lines))
    else:
        sys.stdout.write("".join(lines))
        sys.stdout.flush()


def summary(markdown: str) -> None:
    """Abschnitt für die Zusammenfassung des Laufs ($GITHUB_STEP_SUMMARY), sonst auf stderr."""
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    text = markdown.rstrip("\n") + "\n\n"
    if target:
        with open(target, "a", encoding="utf-8") as out:
            out.write(text)
    else:
        sys.stderr.write(text)
