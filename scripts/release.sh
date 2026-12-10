#!/usr/bin/env bash
# Startet den Workflow release.yml auf main (Release in einem Lauf, README Abschnitt Versionen):
#   scripts/release.sh vX.Y.Z               Release
#   scripts/release.sh vX.Y.Z --probelauf   alles außer Push von Commit und Tags und dem Release
# Die Regeln (Version, Tag, Upgrade-Schritte) prüft der Workflow mit scripts/release-version.sh.
set -euo pipefail
V="${1:?Aufruf: scripts/release.sh vX.Y.Z [--probelauf]}"
[[ "$V" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Version im Format vX.Y.Z angeben" >&2; exit 2; }
REHEARSAL=false
case "${2:-}" in
  "") ;;
  --probelauf) REHEARSAL=true ;;
  *) echo "Unbekannte Option: $2" >&2; exit 2 ;;
esac
REPO="${RELEASE_REPO:-thorsten-reitz/factory-pipelines}"
gh workflow run release.yml -R "$REPO" --ref main -f version="$V" -f rehearsal="$REHEARSAL"
echo "Gestartet: release $V$([ "$REHEARSAL" = true ] && echo ' (Probelauf)'). Verfolgen: gh run watch -R $REPO \$(gh run list -R $REPO --workflow release.yml --limit 1 --json databaseId --jq '.[0].databaseId')"
