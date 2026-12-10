#!/usr/bin/env bash
# Regeln für ein Release von factory-pipelines. Der Workflow release.yml ruft das Skript auf, die bats-Tests
# (tests/release.bats) prüfen es ohne Netz. Es pusht nichts und spricht nicht mit GitHub.
#
#   scripts/release-version.sh check vX.Y.Z   prüfen, bevor etwas geändert wird: Format, Branch main, sauberer
#                                             Stand, Tag noch nicht vergeben, höher als die letzte Version,
#                                             Upgrade-Schritte vorhanden und in der festen Form, keine Version
#                                             in .github/workflows/
#   scripts/release-version.sh bump vX.Y.Z    Stellen, die die Version nennen, umstellen und
#                                             upgrade/unreleased.md in upgrade/vX.Y.Z.md umbenennen; ein Commit,
#                                             wenn sich etwas ändert. Nennt schon alles vX.Y.Z (zweiter Start
#                                             nach einem Fehler), bleibt HEAD, wie er ist.
#   scripts/release-version.sh notes vX.Y.Z   Abschnitt "## Upgrade steps" für die Release-Notes ausgeben
#   scripts/release-version.sh lint FILE      eine Datei mit Upgrade-Schritten prüfen
#
# Exit 2: Aufruf oder Format der Version falsch, 1: Regel verletzt.
set -euo pipefail

die() { echo "$*" >&2; exit 1; }

# Feste Form der Upgrade-Schritte (upgrade/*.md):
#   - entweder genau eine Zeile "none"
#   - oder Schritte als Checkliste, je Schritt eine Zeile "- [ ] `Datei`: was sich ändert"; Folgezeilen eines
#     Schritts sind mit mindestens zwei Leerzeichen eingerückt
#   - danach optional Hinweise ohne Pflicht, jede Zeile beginnt mit "> "
#   - Leerzeilen sind erlaubt, sonst nichts
lint_upgrade() {
  local f="$1" line n=0 steps=0 none=0 notes=0 prev=""
  local step_re='^- \[ \] `[^`]+`: [^[:space:]]' cont_re='^  +[^[:space:]]'
  [ -f "$f" ] || die "$f fehlt"
  while IFS= read -r line || [ -n "$line" ]; do
    n=$((n + 1))
    line="${line%$'\r'}"
    if [ -z "$line" ]; then
      prev=blank
    elif [ "$line" = none ]; then
      [ "$steps$none$notes" = 000 ] || die "$f:$n: \"none\" steht allein und vor den Hinweisen"
      none=1; prev=none
    elif [[ "$line" =~ $step_re ]]; then
      [ "$none$notes" = 00 ] || die "$f:$n: Schritte stehen vor den Hinweisen und nicht neben \"none\""
      steps=$((steps + 1)); prev=step
    elif [[ "$line" =~ $cont_re ]]; then
      [ "$prev" = step ] || [ "$prev" = cont ] || die "$f:$n: eingerückte Zeile gehört zu keinem Schritt"
      prev=cont
    elif [[ "$line" == '> '* || "$line" == '>' ]]; then
      [ "$steps$none" != 00 ] || die "$f:$n: Hinweise erst nach den Schritten oder \"none\""
      notes=1; prev=note
    else
      die "$f:$n: unerwartete Zeile; erlaubt sind \"none\", \"- [ ] \`Datei\`: …\", eingerückte Folgezeilen und \"> \"-Hinweise"
    fi
  done < "$f"
  [ "$steps$none" != 00 ] || die "$f: weder Schritte noch \"none\""
}

[ $# -eq 2 ] || { echo "Aufruf: $0 check|bump|notes vX.Y.Z  oder  $0 lint DATEI" >&2; exit 2; }
CMD="$1"
if [ "$CMD" = lint ]; then lint_upgrade "$2"; exit 0; fi

V="$2"
[[ "$V" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "Version im Format vX.Y.Z angeben" >&2; exit 2; }
cd "$(git rev-parse --show-toplevel)"

# Upgrade-Schritte: upgrade/vX.Y.Z.md, sonst upgrade/unreleased.md (die Datei für noch nicht veröffentlichte
# Änderungen; der Versions-Commit benennt sie um)
UNRELEASED=upgrade/unreleased.md
upgrade_file() {
  if [ -f "upgrade/$V.md" ]; then
    [ ! -e "$UNRELEASED" ] || die "upgrade/$V.md und $UNRELEASED gibt es beide; bitte zu einer Datei zusammenführen"
    echo "upgrade/$V.md"
  elif [ -f "$UNRELEASED" ]; then
    echo "$UNRELEASED"
  else
    die "Upgrade-Schritte fehlen: $UNRELEASED (oder upgrade/$V.md) anlegen, mit den Schritten oder \"none\" (README, Abschnitt Versionen)"
  fi
}

# Stellen, an denen die Version steht: Aufrufe der Workflows (…/.github/workflows/<name>.yml@vX.Y.Z) in den
# Vorlagen (templates/*.yml) und in jedem README.md, dazu Archiv und Ordner der Host-Skripte im README. Andere
# Dokumente, etwa eine Migrationsanleitung für eine bestimmte Version, bleiben, wie sie sind. Die Workflows
# selbst (.github/workflows/) nennen keine Version, nur den Platzhalter @vX.Y.Z: Das Token des Release-Workflows
# darf dort nichts ändern.
WF='factory-pipelines/\.github/workflows/[A-Za-z0-9_-]+\.yml@'
VRE="${V//./\\.}"
CALLS=()
list_calls() {
  mapfile -t CALLS < <(git ls-files -z -- 'templates/*.yml' README.md '*/README.md' ':!tests/' ':!.github/' |
    xargs -0 -r grep -lE "${WF}v[0-9]" --)
}
names_version() {
  local f
  for f in "${CALLS[@]}"; do
    grep -qE "${WF}${VRE}([^0-9]|$)" "$f" || return 1
    # und keine andere Version mehr
    if grep -oE "${WF}v[0-9]+\.[0-9]+\.[0-9]+" "$f" | grep -qvE "@${VRE}$"; then return 1; fi
  done
  grep -qF "refs/tags/$V.tar.gz" README.md && grep -qF "/opt/factory-pipelines-${V#v}/" README.md
}

case "$CMD" in
  check)
    [ "$(git rev-parse --abbrev-ref HEAD)" = main ] || die "Nur von main aus veröffentlichen"
    [ -z "$(git status --porcelain)" ] || die "Es gibt uncommittete Änderungen"
    git fetch -q --tags origin
    if git rev-parse -q --verify "refs/tags/$V" >/dev/null || [ -n "$(git ls-remote --tags origin "refs/tags/$V")" ]; then
      die "Den Tag $V gibt es schon"
    fi
    LATEST=$(git tag -l 'v*' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1 || true)
    if [ -n "$LATEST" ] && [ "$(printf '%s\n%s\n' "$LATEST" "$V" | sort -V | tail -n 1)" != "$V" ]; then
      die "$V ist nicht höher als die letzte Version $LATEST"
    fi
    BAD=$(git ls-files -z -- '.github/workflows/*.yml' | xargs -0 -r grep -lE "${WF}v[0-9]" -- || true)
    [ -z "$BAD" ] || die "Workflows nennen eine Version (bitte den Platzhalter @vX.Y.Z verwenden): $BAD"
    F=$(upgrade_file)
    lint_upgrade "$F"
    echo "$V: Prüfung bestanden (letzte Version ${LATEST:-keine}, Upgrade-Schritte aus $F)"
    ;;
  bump)
    F=$(upgrade_file)
    list_calls
    FILES=("${CALLS[@]}")
    [[ " ${FILES[*]} " == *" README.md "* ]] || FILES+=(README.md)
    if ! names_version; then
      for f in "${FILES[@]}"; do
        sed -E -e "s#(${WF})v[0-9]+\.[0-9]+\.[0-9]+#\1$V#g" \
          -e "s#(refs/tags/)v[0-9]+\.[0-9]+\.[0-9]+(\.tar\.gz)#\1$V\2#g" \
          -e "s#(/opt/factory-pipelines-)[0-9]+\.[0-9]+\.[0-9]+/#\1${V#v}/#g" "$f" > "$f.tmp"
        cat "$f.tmp" > "$f"
        rm -f "$f.tmp"
      done
      if ! names_version; then
        git checkout -q -- "${FILES[@]}"
        die "Vorlagen und README nennen $V nach dem Umstellen nicht an allen Stellen; bitte von Hand prüfen"
      fi
      git add -- "${FILES[@]}"
    fi
    [ "$F" = "upgrade/$V.md" ] || git mv "$F" "upgrade/$V.md"
    if git diff --cached --quiet; then
      echo "Vorlagen, README und Upgrade-Schritte nennen schon $V; kein neuer Commit ($(git rev-parse --short HEAD))"
    else
      git commit -q -m "Release $V: Vorlagen, README und Upgrade-Schritte"
      echo "Versions-Commit $(git rev-parse --short HEAD): Vorlagen, README und Upgrade-Schritte auf $V"
    fi
    ;;
  notes)
    F=$(upgrade_file)
    lint_upgrade "$F"
    printf '## Upgrade steps\n\n'
    sed -e 's/\r$//' "$F"
    printf '\n'
    ;;
  *) echo "Unbekannter Befehl: $CMD" >&2; exit 2 ;;
esac
