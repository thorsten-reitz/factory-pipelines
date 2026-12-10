#!/usr/bin/env bash
# Gesamtergebnis des Jobs "Checks, Image, Test-Umgebung" in delivery.yml. Die Checks und das Image mit
# Test-Umgebung und E2E laufen als eigene Jobs gleichzeitig; dieser Job trägt den Namen, den Projekte als
# Pflicht-Check eingetragen haben, und ist nur grün, wenn jeder Teil, der laufen musste, grün ist.
#
# Ein übersprungener Job meldet sich bei GitHub als "Success", auch als Pflicht-Check. Deshalb prüft dieses Skript
# nicht nur, dass kein Teil rot ist, sondern dass jeder Teil, der laufen musste, auch gelaufen ist.
#
# Umgebung:
#   SETUP       Ergebnis des Jobs setup (success | failure | cancelled | skipped)
#   SKIPPED     Entscheidung aus setup: leer (alles läuft) | docs-only | verified
#   PUSH_IMAGE  "true", wenn das Image gepusht werden soll (dann wird es auch bei verified gebaut)
#   CHECKS      Ergebnis des Jobs mit den Checks
#   IMAGE       Ergebnis des Jobs mit Image, Test-Umgebung und E2E
# Exit 0: alles grün bzw. zu Recht ausgelassen. Exit 1 sonst, mit einer Fehlermeldung je Teil.
set -uo pipefail

SETUP=${SETUP:-} SKIPPED=${SKIPPED:-} PUSH_IMAGE=${PUSH_IMAGE:-} CHECKS=${CHECKS:-} IMAGE=${IMAGE:-}
FAILED=0

if [ "$SETUP" != success ]; then
  echo "::error::Konfiguration: ${SETUP:-kein Ergebnis}. Ohne sie gilt nichts als geprüft."
  exit 1
fi

case "$SKIPPED" in
  "") need_checks=true need_image=true ;;
  docs-only) need_checks=false need_image=false ;;
  verified) need_checks=false; if [ "$PUSH_IMAGE" = true ]; then need_image=true; else need_image=false; fi ;;
  *) echo "::error::Unbekannte Entscheidung '$SKIPPED'"; exit 1 ;;
esac

check() { # Name, muss laufen (true/false), Ergebnis
  if [ "$2" = true ]; then
    if [ "$3" = success ]; then echo "✓ $1: grün"
    else echo "::error::$1: ${3:-kein Ergebnis}"; FAILED=1; fi
  else
    case "$3" in
      skipped | success) echo "✓ $1: entfällt ($SKIPPED)" ;;
      *) echo "::error::$1: ${3:-kein Ergebnis}"; FAILED=1 ;;
    esac
  fi
}

check "Checks" "$need_checks" "$CHECKS"
check "Image, Test-Umgebung, E2E" "$need_image" "$IMAGE"
exit $FAILED
