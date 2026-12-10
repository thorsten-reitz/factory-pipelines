#!/usr/bin/env bash
# Tabelle "Zeiten" für den Job "Checks, Image, Test-Umgebung" in delivery.yml: die Zeilen beider Teile (Jobs
# ci-checks und ci-image) in einer Tabelle, je Teil die Zeit und als Gesamt die Zeit vom Start des ersten bis zum
# Ende des letzten Teils. Ausgelassene Teile stehen mit Grund darin. Schreibt nach stdout und, wenn gesetzt, in
# $GITHUB_STEP_SUMMARY. Endet immer mit 0: Die Zeiten ändern das Ergebnis nicht.
#
# Umgebung:
#   SKIPPED, REASON, PUSH_IMAGE   Entscheidung aus setup (docs-only | verified | leer), ihr Grund, Push ja/nein
#   CHECKS, IMAGE                 Ergebnisse der Jobs (success | failure | cancelled | skipped)
#   CHECKS_PART, IMAGE_PART       Teil-Objekte der Jobs (actions/lib/timings.sh export), leer, wenn sie fehlen
set -uo pipefail
L="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/timings.sh"

# Name, Ergebnis des Jobs, Teil-Objekt, Grund, wenn der Teil zu Recht ausgelassen wurde
part() {
  local name=$1 result=$2 json=$3 skip=$4
  if [ "$result" = skipped ] && [ -n "$skip" ]; then
    jq -nc --arg name "$name" --arg skip "$skip" '{name: $name, skip: $skip}'
  elif [ -n "$json" ] && jq -e 'type == "object"' <<<"$json" >/dev/null 2>&1; then
    jq -c --arg name "$name" --arg result "$result" \
      '. + {name: $name} + (if (.outcome // "") == "" then {outcome: $result} else {} end)' <<<"$json"
  else
    jq -nc --arg name "$name" --arg result "$result" '{name: $name, outcome: $result}'
  fi
}

reason=${REASON:-${SKIPPED:-}}
checks_skip="" image_skip=""
if [ -n "${SKIPPED:-}" ]; then checks_skip=$reason; fi
case "${SKIPPED:-}" in
  docs-only) image_skip=$reason ;;
  verified) [ "${PUSH_IMAGE:-}" = true ] || image_skip="$reason; ohne Deploy wird kein Image gebaut" ;;
esac

{
  parts=$(jq -sc . <(part "Install und Checks" "${CHECKS:-}" "${CHECKS_PART:-}" "$checks_skip") \
    <(part "Image, Test-Umgebung, E2E" "${IMAGE:-}" "${IMAGE_PART:-}" "$image_skip"))
  table=$(bash "$L" render "Checks, Image, Test-Umgebung" <<<"$parts")
  printf '%s\n' "$table"
  if [ -n "${GITHUB_STEP_SUMMARY:-}" ] && [ -n "$table" ]; then printf '%s\n' "$table" >>"$GITHUB_STEP_SUMMARY"; fi
} 2>/dev/null
exit 0
