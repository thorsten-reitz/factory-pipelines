#!/usr/bin/env bash
# JDK-Versionen für die Checks-Jobs, als JSON-Liste für eine Matrix (Ausgabe java=…, für $GITHUB_OUTPUT).
#   jdk-matrix.sh all   "<versionen>" <projektordner>   checks.yml: ein Job je Version
#   jdk-matrix.sh extra "<versionen>" <projektordner>   delivery.yml: alle außer der Version des Projekts
#                                                       (.java-version, sonst 21), die schon der Job ci prüft
# Versionen durch Leerzeichen oder Komma getrennt, z. B. "21 25"; doppelte zählen einmal. Ohne Versionen gibt
# "all" [""] aus (ein Job mit dem JDK aus .java-version bzw. 21, bei anderen Projekten ohne JDK), "extra" [].
# Ist der Projektordner kein Java-Projekt (pom.xml, build.gradle, build.gradle.kts), gelten die Versionen nicht.
set -euo pipefail
MODE=${1:?Aufruf: jdk-matrix.sh all|extra "<versionen>" <projektordner>}
LIST=${2:-}
DIR=${3:-.}
read -ra VERSIONS <<<"${LIST//,/ }"
for v in "${VERSIONS[@]}"; do
  [[ $v =~ ^[0-9][0-9A-Za-z.+_-]*$ ]] || { echo "::error::java_versions: ungültige Version '$v'" >&2; exit 1; }
done

java=false
for f in pom.xml build.gradle build.gradle.kts; do
  if [ -f "$DIR/$f" ]; then java=true; fi
done
if [ "${#VERSIONS[@]}" -gt 0 ] && [ "$java" = false ]; then
  echo "::warning::java_versions ist gesetzt, aber $DIR ist kein Java-Projekt: keine Jobs je JDK-Version" >&2
  VERSIONS=()
fi

PRIMARY=21
if [ -f "$DIR/.java-version" ]; then PRIMARY=$(tr -d '[:space:]' <"$DIR/.java-version"); fi

case "$MODE" in
  all) [ "${#VERSIONS[@]}" -gt 0 ] || VERSIONS=("") ;;
  extra) ;;
  *) echo "Modus all oder extra, nicht '$MODE'" >&2; exit 2 ;;
esac
if [ "${#VERSIONS[@]}" -eq 0 ]; then echo "java=[]"; exit 0; fi
printf '%s\n' "${VERSIONS[@]}" | jq -Rrn --arg mode "$MODE" --arg primary "$PRIMARY" '
  reduce inputs as $v ([]; if any(.[]; . == $v) then . else . + [$v] end)
  | if $mode == "extra" then map(select(. != $primary)) else . end
  | "java=\(tojson)"'
