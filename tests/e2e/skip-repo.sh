#!/usr/bin/env bash
# Wegwerf-Repo für die Selbsttests checks-skip und checks-verified: ein Projekt, dessen einziger Check nur
# vermerkt, dass er gelaufen ist ($RUNNER_TEMP/checks-gelaufen). docs/operations.md zählt als Code (except).
#   skip-repo.sh <ordner> init            Ausgangsstand anlegen
#   skip-repo.sh <ordner> <fall>          einen Commit hinzufügen: docs, rename (src/app.sh → docs/), except, code
#   skip-repo.sh expect <erwartet> <ist>  skipped-Ausgabe der Checks-Action prüfen (leer: Checks müssen gelaufen sein)
# Ausgabe für $GITHUB_OUTPUT: base= (Stand davor, bei init leer) und head=
set -euo pipefail

if [ "$1" = expect ]; then
  EXPECT=${2:-} ACTUAL=${3:-} RAN="${RUNNER_TEMP:-/tmp}/checks-gelaufen"
  echo "skipped: '$ACTUAL', erwartet: '$EXPECT'"
  [ "$ACTUAL" = "$EXPECT" ] || { echo "::error::skipped ist '$ACTUAL', erwartet '$EXPECT'"; exit 1; }
  if [ -z "$EXPECT" ]; then
    [ -f "$RAN" ] || { echo "::error::Die Checks sind nicht gelaufen"; exit 1; }
  else
    [ ! -f "$RAN" ] || { echo "::error::Die Checks sind trotz '$EXPECT' gelaufen"; exit 1; }
  fi
  rm -f "$RAN"
  exit 0
fi

DIR=$1 STEP=$2
g() { git -C "$DIR" -c user.name=self-test -c user.email=self-test@example.org "$@"; }
BEFORE=""
if [ "$STEP" = init ]; then
  rm -rf "$DIR"
  mkdir -p "$DIR/.factory" "$DIR/src" "$DIR/docs"
  git init -q -b main "$DIR"
  cat > "$DIR/.factory/setup.json" <<'EOF'
{
  "checks": { "gelaufen": "touch \"$RUNNER_TEMP/checks-gelaufen\"" },
  "docs": { "except": ["docs/operations.md"] }
}
EOF
  echo 'echo app' > "$DIR/src/app.sh"
  echo '# Doku' > "$DIR/docs/guide.md"
  echo '# Betrieb' > "$DIR/docs/operations.md"
  echo '# Projekt' > "$DIR/README.md"
else
  BEFORE=$(git -C "$DIR" rev-parse HEAD)
  case "$STEP" in
    docs) echo mehr >> "$DIR/docs/guide.md"; echo mehr >> "$DIR/README.md" ;;
    rename) g mv src/app.sh docs/app.sh ;;
    except) echo mehr >> "$DIR/docs/operations.md" ;;
    code) echo 'echo neu' >> "$DIR/src/app.sh" ;;
    *) echo "Unbekannter Fall: $STEP" >&2; exit 2 ;;
  esac
fi
g add -A
g commit -q -m "$STEP"
echo "base=$BEFORE"
echo "head=$(git -C "$DIR" rev-parse HEAD)"
