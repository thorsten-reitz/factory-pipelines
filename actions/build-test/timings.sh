#!/usr/bin/env bash
# Zeilen der Tabelle "Zeiten" für build-test: aus den Ergebnissen der Schritte (outcome), den Zeitmarken zwischen
# ihnen und den Zeilen, die test-env.sh selbst geschrieben hat. Schreibt das Teil-Objekt nach
# $RUNNER_TEMP/factory-timings/build-test/part.json und mit SUMMARY=true die Tabelle in die Zusammenfassung.
# Endet immer mit 0: Die Zeiten ändern das Ergebnis nicht.
#   Umgebung: BUILD, SCAN, TESTENV, PUSH (outcome des Schritts), SCAN_ON, TESTENV_ON, E2E_ON, PUSH_ON, SUMMARY
set -uo pipefail
L="$(cd "$(dirname "${BASH_SOURCE[0]}")/../lib" && pwd)/timings.sh"
D="$RUNNER_TEMP/factory-timings/build-test"

mark() { local v; v=$(cat "$D/$1" 2>/dev/null) || return 0; [[ $v =~ ^[0-9]+$ ]] && echo "$v"; }
span() { if [ -n "${1:-}" ] && [ -n "${2:-}" ]; then echo $(($2 - $1)); fi; }
res() { case "$1" in success) echo ok ;; failure | cancelled) echo failed ;; *) echo not-run ;; esac; }
ran() { [ "$1" = success ] || [ "$1" = failure ]; }
row() { bash "$L" row "$D" "$@"; }

START=$(mark start) BUILT=$(mark build.end) SCANNED=$(mark scan.end)
rm -f "$D/rows.jsonl"

if ran "${BUILD:-}"; then row "Image bauen" "$(span "$START" "$BUILT")" "$(res "$BUILD")"
else row "Image bauen" "" "$(res "${BUILD:-}")"; fi

if [ "${SCAN_ON:-}" != true ]; then row "Sicherheits-Scan" "" skipped "image.scan ist aus"
elif ran "${SCAN:-}"; then row "Sicherheits-Scan" "$(span "$BUILT" "$SCANNED")" "$(res "$SCAN")"
else row "Sicherheits-Scan" "" not-run; fi

if [ "${TESTENV_ON:-}" != true ]; then
  for s in Test-Umgebung E2E; do row "$s" "" skipped "Code-Stand schon geprüft, das Image wird nur gebaut und gepusht"; done
elif [ "${E2E_ON:-}" != true ]; then
  for s in Test-Umgebung E2E; do row "$s" "" skipped "environments.test.e2e ist aus"; done
elif ! ran "${TESTENV:-}"; then
  for s in Test-Umgebung E2E; do row "$s" "" not-run; done
elif [ -s "$D/testenv/rows.jsonl" ]; then
  cat "$D/testenv/rows.jsonl" >>"$D/rows.jsonl"
else
  row "Test-Umgebung und E2E" "$(span "$SCANNED" "$(date +%s)")" "$(res "$TESTENV")"
fi

if [ "${PUSH_ON:-}" = true ]; then
  if [ "${PUSH:-}" = success ]; then row Push "$(mark push.s)" ok
  else row Push "" "$(res "${PUSH:-}")"; fi
fi

part=$(bash "$L" part "$D" "Image, Test-Umgebung, E2E")
if [ "${SUMMARY:-}" = true ] && [ -n "$part" ] && [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  printf '[%s]' "$part" | bash "$L" render "Image, Test-Umgebung, E2E" >>"$GITHUB_STEP_SUMMARY" 2>/dev/null
fi
exit 0
