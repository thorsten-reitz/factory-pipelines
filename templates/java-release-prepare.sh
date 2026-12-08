#!/usr/bin/env bash
# scripts/release/prepare X.Y.Z [--date YYYY-MM-DD]: Release vorbereiten, auf einem Branch.
# Aus "## [Unreleased]" in CHANGELOG.md wird "## [X.Y.Z] - <Datum>", alle POMs bekommen X.Y.Z und
# project.build.outputTimestamp das Datum. Danach committen, PR öffnen, mergen, den Merge-Commit taggen.
#
# Nimmt die Release-Komponente in genau der Version, die .github/workflows/release.yml aufruft.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
workflow="$root/.github/workflows/release.yml"
ref=$(grep -oE 'factory-pipelines/\.github/workflows/java-release(-build)?\.yml@[^[:space:]]+' "$workflow" | head -1 | cut -d@ -f2)
[ -n "$ref" ] || { echo "kein Aufruf von java-release.yml in $workflow" >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
curl -fsSL "https://github.com/thorsten-reitz/factory-pipelines/archive/$ref.tar.gz" | tar -xz -C "$work" --strip-components=1
python3 "$work/java-release/release.py" --project "$root" prepare-version "$@"
