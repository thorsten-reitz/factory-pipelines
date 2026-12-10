#!/usr/bin/env bash
# Führt "install" und alle "checks" aus .factory/setup.json aus. Ein fehlgeschlagener Check bricht
# nicht sofort ab: alle laufen, der Exit-Code ist 1, wenn einer rot ist.
# Mit FACTORY_TIMINGS (Ordner) schreibt es je Schritt eine Zeile mit Dauer und Ergebnis (actions/lib/timings.sh):
# "Install", dann "Check `name`" je Check. Scheitert install, stehen die Checks als nicht gelaufen darin.
# Ein Fehler beim Schreiben der Zeiten ändert das Ergebnis nicht.
set -uo pipefail
SETUP=.factory/setup.json
TIMINGS_LIB="$(cd "$(dirname "${BASH_SOURCE[0]}")/../lib" 2>/dev/null && pwd)/timings.sh"
timing() { [ -n "${FACTORY_TIMINGS:-}" ] || return 0; bash "$TIMINGS_LIB" row "$FACTORY_TIMINGS" "$@" >/dev/null 2>&1 || true; }
not_run() { # Checks, die nicht mehr laufen
  local name
  while IFS=$'\t' read -r name _; do
    [ -n "$name" ] && timing "Check \`$(base64 -d <<<"$name")\`" "" not-run
  done <<< "$CHECKS"
}

[ -f "$SETUP" ] || { echo "::error::$SETUP fehlt. Ohne Checks gilt nichts als geprüft."; exit 1; }
CHECKS=$(jq -er '.checks | select(type == "object") | to_entries | map(select((.value | type) == "string" and (.value | length) > 0)) | select(length > 0) | .[] | [.key, .value] | map(@base64) | join("\t")' "$SETUP") \
  || { echo "::error::$SETUP enthält keine Checks (\"checks\": {\"name\": \"befehl\"})."; exit 1; }
# Name und Befehl stehen base64-kodiert in CHECKS: @tsv würde Backslashes verdoppeln und Zeilenumbrüche
# als \n schreiben, der Befehl käme verändert bei bash an. COMMANDS ist der Klartext für uses().
COMMANDS=$(jq -r '.checks[] | strings' "$SETUP")

# Werkzeuge der Plattform-Checks (conventions/README.md der Factory) sind auf den Runnern nicht
# vorinstalliert. Installiert wird nur, was ein Check tatsächlich verwendet, in festen Versionen.
T0=$(date +%s)
TOOLS="${RUNNER_TEMP:-/tmp}/factory-tools"
mkdir -p "$TOOLS"; export PATH="$TOOLS:$PATH"; [ -n "${GITHUB_PATH:-}" ] && echo "$TOOLS" >> "$GITHUB_PATH"
uses() { grep -q "$1" <<<"$COMMANDS" && ! command -v "$1" >/dev/null; }
if uses actionlint; then
  echo "▶ actionlint 1.7.7 installieren"
  ( cd "$TOOLS" && bash <(curl -fsSL https://raw.githubusercontent.com/rhysd/actionlint/v1.7.7/scripts/download-actionlint.bash) 1.7.7 >/dev/null )
fi
if uses check-jsonschema; then
  echo "▶ check-jsonschema 0.33.0 installieren"
  pipx install -q "check-jsonschema==0.33.0" >/dev/null
fi
if uses hadolint; then
  echo "▶ hadolint 2.12.0 installieren"
  curl -fsSL -o "$TOOLS/hadolint" https://github.com/hadolint/hadolint/releases/download/v2.12.0/hadolint-Linux-x86_64 && chmod +x "$TOOLS/hadolint"
fi

INSTALL=$(jq -r '.install // empty' "$SETUP")
if [ -n "$INSTALL" ]; then
  echo "▶ install: $INSTALL"
  bash -c "$INSTALL"; CODE=$?
  if [ "$CODE" -ne 0 ]; then
    echo "::error::install fehlgeschlagen: $INSTALL"
    timing Install "$(( $(date +%s) - T0 ))" failed "Exit $CODE"
    not_run
    exit 1
  fi
  timing Install "$(( $(date +%s) - T0 ))" ok
else
  timing Install "$(( $(date +%s) - T0 ))" skipped "kein install in $SETUP"
fi

FAILED=0
while IFS=$'\t' read -r NAME CMD; do
  [ -z "$NAME" ] && continue
  NAME=$(base64 -d <<<"$NAME"); CMD=$(base64 -d <<<"$CMD")
  echo "::group::$NAME: $CMD"
  START=$(date +%s)
  if bash -c "$CMD" </dev/null; then RESULT=ok NOTE=""; else CODE=$?; RESULT=failed NOTE="Exit $CODE"; FAILED=1; echo "::error::Check '$NAME' fehlgeschlagen"; fi
  echo "::endgroup::"
  timing "Check \`$NAME\`" "$(( $(date +%s) - START ))" "$RESULT" "$NOTE"
done <<< "$CHECKS"
exit $FAILED
