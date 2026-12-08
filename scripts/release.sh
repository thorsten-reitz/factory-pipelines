#!/usr/bin/env bash
# Neue Version veröffentlichen, in zwei Aufrufen desselben Befehls:
#   1. Vorlage (templates/delivery.yml) und README auf vX.Y.Z umstellen, committen und nach main pushen.
#      So enthält der Tag Vorlagen, die genau ihn aufrufen.
#   2. Ist der Selbsttest auf diesem Commit grün: Tag vX.Y.Z setzen, gleitenden Major-Tag (v0, v1 …)
#      nachziehen, GitHub-Release anlegen. Der Workflow publish.yml baut dann das Backup-Image.
#   scripts/release.sh v0.3.3
set -euo pipefail
V="${1:?Aufruf: scripts/release.sh vX.Y.Z}"
[[ "$V" =~ ^v([0-9]+)\.[0-9]+\.[0-9]+$ ]] || { echo "Version im Format vX.Y.Z angeben" >&2; exit 2; }
MAJOR="v${BASH_REMATCH[1]}"
cd "$(git rev-parse --show-toplevel)"
[ "$(git rev-parse --abbrev-ref HEAD)" = main ] || { echo "Nur von main aus veröffentlichen" >&2; exit 1; }
[ -z "$(git status --porcelain)" ] || { echo "Es gibt uncommittete Änderungen" >&2; exit 1; }
git fetch -q origin main
[ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] || { echo "main ist nicht auf dem Stand von origin/main" >&2; exit 1; }
if git rev-parse -q --verify "refs/tags/$V" >/dev/null || [ -n "$(git ls-remote --tags origin "refs/tags/$V")" ]; then
  echo "Den Tag $V gibt es schon" >&2; exit 1
fi

# Stellen, an denen die Version steht: Aufrufe der Workflows (…/.github/workflows/<name>.yml@vX.Y.Z) in den
# Vorlagen (templates/*.yml), in jedem README.md und in den Kopfkommentaren der Workflows (.github/workflows/*.yml),
# dazu Archiv und Ordner der Host-Skripte im README. Andere Dokumente, etwa eine Migrationsanleitung für eine
# bestimmte Version, bleiben, wie sie sind.
WF='factory-pipelines/\.github/workflows/[A-Za-z0-9_-]+\.yml@'
mapfile -t CALLS < <(git ls-files -z -- 'templates/*.yml' README.md '*/README.md' '.github/workflows/*.yml' ':!tests/' |
  xargs -0 -r grep -lE "${WF}v[0-9]" --)
FILES=("${CALLS[@]}")
[[ " ${FILES[*]} " == *" README.md "* ]] || FILES+=(README.md)
VRE="${V//./\\.}"
names_version() {
  local f
  for f in "${CALLS[@]}"; do
    grep -qE "${WF}${VRE}([^0-9]|$)" "$f" || return 1
    # und keine andere Version mehr
    if grep -oE "${WF}v[0-9]+\.[0-9]+\.[0-9]+" "$f" | grep -qvE "@${VRE}$"; then return 1; fi
  done
  grep -qF "refs/tags/$V.tar.gz" README.md && grep -qF "/opt/factory-pipelines-${V#v}/" README.md
}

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
    echo "Vorlage und README nennen $V nach dem Umstellen nicht an allen Stellen; bitte von Hand prüfen" >&2; exit 1
  fi
  git add "${FILES[@]}"
  git commit -q -m "Vorlage und README auf $V"
  git push -q origin main
  echo "Vorlage und README auf $V umgestellt und nach main gepusht ($(git rev-parse --short HEAD))."
  echo "Sobald der Selbsttest auf diesem Commit grün ist, denselben Befehl noch einmal ausführen: scripts/release.sh $V"
  exit 0
fi

STATE=$(gh run list --branch main --workflow self-test.yml --limit 1 --json headSha,conclusion --jq '.[0] | "\(.headSha) \(.conclusion)"')
[ "$STATE" = "$(git rev-parse HEAD) success" ] || {
  echo "Der Selbsttest auf diesem Commit ist nicht grün ($STATE). Läuft er noch, später erneut aufrufen." >&2; exit 1
}
git tag -a "$V" -m "$V"
git tag -fa "$MAJOR" -m "$MAJOR → $V"
git push -q origin "$V"
git push -qf origin "$MAJOR"
gh release create "$V" --generate-notes --title "$V"
echo "Veröffentlicht: $V (und $MAJOR)"
