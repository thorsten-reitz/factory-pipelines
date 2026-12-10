#!/usr/bin/env bats
# Unit-Tests für actions/checks/run-checks.sh (ohne Netz: kein Check verwendet ein Plattform-Werkzeug), auch die
# Zeilen mit Dauer und Ergebnis für die Tabelle der Zeiten (FACTORY_TIMINGS)

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  cd "$BATS_TEST_TMPDIR"
  mkdir -p .factory
  export RUNNER_TEMP="$BATS_TEST_TMPDIR" GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR/summary.md"
  export FACTORY_TIMINGS="$BATS_TEST_TMPDIR/timings"
  unset GITHUB_PATH
}

checks() { "$ROOT/actions/checks/run-checks.sh"; }
# Zeile der Zeiten zu einem Schritt: "Ergebnis Sekunden Hinweis"
timing() { jq -r --arg s "$1" 'select(.step == $s) | "\(.result) \(.s) \(.note // "")"' "$FACTORY_TIMINGS/rows.jsonl"; }

@test "Befehle kommen unverändert bei bash an: Backslashes, Anführungszeichen, Zeilenumbrüche" {
  cat > .factory/setup.json <<'EOF'
{
  "checks": {
    "backslash": "printf '%s' 'version \"21.0\"' | grep -q \"version \\\"21[.\\\"]\"",
    "laenge": "s='a\\b'; [ ${#s} -eq 3 ]",
    "mehrzeilig": "x=1\n[ \"$x\" = 1 ]",
    "tab im namen\tx": "true"
  }
}
EOF
  run checks
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$(timing 'Check `backslash`')" == "ok "* ]]
  if grep -q '"failed"' "$FACTORY_TIMINGS/rows.jsonl"; then cat "$FACTORY_TIMINGS/rows.jsonl"; false; fi
}

@test "Ein roter Check macht den Lauf rot, die anderen laufen trotzdem" {
  echo '{"checks": {"rot": "exit 3", "gruen": "touch gelaufen"}}' > .factory/setup.json
  run checks
  [ "$status" -eq 1 ]
  [ -f gelaufen ]
  [[ "$(timing 'Check `rot`')" =~ ^failed\ [0-9]+\ Exit\ 3$ ]]
  [[ "$(timing 'Check `gruen`')" =~ ^ok\ [0-9]+\ $ ]]
}

@test "Zeiten: eine Zeile für Install und je Check, in der Reihenfolge aus setup.json, mit Dauer" {
  echo '{"install": "sleep 1", "checks": {"format": "true", "build": "sleep 2", "workflows": "true"}}' > .factory/setup.json
  run checks
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "$(jq -r .step "$FACTORY_TIMINGS/rows.jsonl" | paste -sd,)" = 'Install,Check `format`,Check `build`,Check `workflows`' ]
  [ "$(jq -r 'select(.step == "Install") | .s >= 1' "$FACTORY_TIMINGS/rows.jsonl")" = true ]
  [ "$(jq -r 'select(.step == "Check `build`") | .s >= 2' "$FACTORY_TIMINGS/rows.jsonl")" = true ]
}

@test "Zeiten: Ohne install steht Install als entfallen darin" {
  echo '{"checks": {"a": "true"}}' > .factory/setup.json
  run checks
  [ "$status" -eq 0 ]
  [[ "$(timing Install)" == "skipped "*"kein install"* ]]
}

@test "Zeiten: Scheitert install, ist es rot und die Checks stehen als nicht gelaufen darin" {
  echo '{"install": "exit 4", "checks": {"a": "touch a", "b": "true"}}' > .factory/setup.json
  run checks
  [ "$status" -eq 1 ]
  [ ! -f a ]
  [[ "$(timing Install)" =~ ^failed\ [0-9]+\ Exit\ 4$ ]]
  [ "$(timing 'Check `a`')" = "not-run null " ]
  [ "$(timing 'Check `b`')" = "not-run null " ]
}

@test "Zeiten: Ein Fehler beim Schreiben ändert das Ergebnis nicht" {
  echo '{"checks": {"gruen": "true"}}' > .factory/setup.json
  # Ordner der Zeiten ist eine Datei, die Zusammenfassung ein Ordner: beides nicht beschreibbar
  touch "$BATS_TEST_TMPDIR/keinordner"; mkdir -p "$BATS_TEST_TMPDIR/keinedatei"
  FACTORY_TIMINGS="$BATS_TEST_TMPDIR/keinordner" GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR/keinedatei" run checks
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  echo '{"checks": {"rot": "exit 1"}}' > .factory/setup.json
  FACTORY_TIMINGS="$BATS_TEST_TMPDIR/keinordner" GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR/keinedatei" run checks
  [ "$status" -eq 1 ]
}

@test "Ohne Checks schlägt der Lauf fehl" {
  echo '{"checks": {}}' > .factory/setup.json
  run checks
  [ "$status" -eq 1 ]
  [[ "$output" == *"enthält keine Checks"* ]]
}
