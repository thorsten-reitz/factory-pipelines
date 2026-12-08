"""Lädt .factory/release.json, prüft sie gegen schema/release.schema.json und setzt Standardwerte.

Der Prüfer versteht nur die Teilmenge von JSON Schema, die das Schema benutzt (type, properties,
required, additionalProperties, items, enum, pattern, minLength, minItems, uniqueItems, default,
$ref auf $defs). So bleibt das Schema die einzige Quelle für Struktur und Standardwerte, ohne
Zusatzpakete.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from .log import fail

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schema" / "release.schema.json"

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "integer": int,
}


def load_schema() -> dict:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _resolve(schema: dict, root: dict) -> dict:
    ref = schema.get("$ref")
    if ref is None:
        return schema
    if not ref.startswith("#/$defs/"):
        raise ValueError(f"nicht unterstützte Referenz {ref}")
    return root["$defs"][ref.removeprefix("#/$defs/")]


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected in ("object", "array", "string"):
        return isinstance(value, _TYPES[expected])
    if expected == "boolean":
        return isinstance(value, bool)
    raise ValueError(f"nicht unterstützter Typ {expected}")


def validate(value: Any, schema: dict, root: dict | None = None, path: str = "") -> list[str]:
    """Alle Abweichungen vom Schema als lesbare Meldungen (leer: gültig). Ändert value nicht."""
    root = root or schema
    schema = _resolve(schema, root)
    where = path or "(Wurzel)"
    problems: list[str] = []
    expected = schema.get("type")
    if expected is not None and not _type_ok(value, expected):
        return [f"{where}: erwartet {expected}, gefunden {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{where}: {value!r} ist keiner von {schema['enum']}"]
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            problems.append(f"{where}: darf nicht leer sein")
        pattern = schema.get("pattern")
        if pattern and not re.search(pattern, value):
            problems.append(f"{where}: {value!r} passt nicht auf {pattern}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            problems.append(f"{where}: braucht mindestens {schema['minItems']} Einträge")
        if schema.get("uniqueItems"):
            seen = [json.dumps(item, sort_keys=True) for item in value]
            if len(seen) != len(set(seen)):
                problems.append(f"{where}: Einträge doppelt")
        if "items" in schema:
            for index, item in enumerate(value):
                problems += validate(item, schema["items"], root, f"{path}[{index}]")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in value:
                problems.append(f"{where}: \"{name}\" fehlt")
        for name, item in value.items():
            child = f"{path}.{name}" if path else name
            if name in properties:
                problems += validate(item, properties[name], root, child)
            elif schema.get("additionalProperties") is False:
                known = ", ".join(sorted(properties)) or "keine"
                problems.append(f"{where}: unbekannter Schlüssel \"{name}\" (erlaubt: {known})")
    return problems


def apply_defaults(value: Any, schema: dict, root: dict | None = None) -> Any:
    """Kopie von value mit den Standardwerten des Schemas (auch in Listen-Einträgen)."""
    root = root or schema
    schema = _resolve(schema, root)
    value = copy.deepcopy(value)
    if isinstance(value, dict):
        for name, child in schema.get("properties", {}).items():
            child_schema = _resolve(child, root)
            if name not in value and "default" in child_schema:
                value[name] = copy.deepcopy(child_schema["default"])
            if name in value:
                value[name] = apply_defaults(value[name], child_schema, root)
    elif isinstance(value, list) and "items" in schema:
        value = [apply_defaults(item, schema["items"], root) for item in value]
    return value


def _semantic_problems(config: dict) -> list[str]:
    problems = []
    if not any(key in config for key in ("central", "image", "jar")):
        problems.append("nichts zu veröffentlichen: mindestens einer von \"central\", \"image\" oder \"jar\" ist nötig")
    central = config.get("central")
    if central:
        ids = [module["artifactId"] for module in central["modules"]]
        if len(ids) != len(set(ids)):
            problems.append("central.modules: artifactId doppelt")
    image = config.get("image")
    if image and image.get("rehearsal") == image["name"]:
        problems.append("image.rehearsal muss sich von image.name unterscheiden (der Probelauf darf das echte Image nie berühren)")
    return problems


def normalize(config: dict) -> dict:
    """Standardwerte, die sich aus anderen Feldern ergeben (Modulpfade, Probelauf-Image)."""
    central = config.get("central")
    if central:
        for module in central["modules"]:
            # Standard: das Wurzel-POM für packaging pom, sonst der Ordner mit dem Namen des Moduls
            module.setdefault("path", "." if module["packaging"] == "pom" else module["artifactId"])
    image = config.get("image")
    if image:
        image.setdefault("rehearsal", image["name"] + "-rehearsal")
    return config


def parse(raw: Any, source: str = "release.json") -> dict:
    schema = load_schema()
    problems = validate(raw, schema)
    if problems:
        fail(f"{source} passt nicht zum Schema ({len(problems)}):\n  - " + "\n  - ".join(problems))
    config = normalize(apply_defaults(raw, schema))
    problems = _semantic_problems(config)
    if problems:
        fail(f"{source} ist nicht stimmig ({len(problems)}):\n  - " + "\n  - ".join(problems))
    return config


def load(path: Path) -> dict:
    if not path.is_file():
        fail(f"{path}: Konfiguration fehlt (Vorlage: templates/release.example.json in factory-pipelines)")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        fail(f"{path}: kein gültiges JSON: {error}")
    return parse(raw, str(path))
