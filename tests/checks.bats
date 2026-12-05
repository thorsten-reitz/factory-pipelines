#!/usr/bin/env bats
# Unit-Tests für actions/checks/run-checks.sh (ohne Netz: kein Check verwendet ein Plattform-Werkzeug)

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  cd "$BATS_TEST_TMPDIR"
  mkdir -p .factory
  export RUNNER_TEMP="$BATS_TEST_TMPDIR" GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR/summary.md"
  unset GITHUB_PATH
}

checks() { "$ROOT/actions/checks/run-checks.sh"; }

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
  grep -q '| backslash |' "$GITHUB_STEP_SUMMARY"
  if grep -q '❌' "$GITHUB_STEP_SUMMARY"; then cat "$GITHUB_STEP_SUMMARY"; false; fi
}

@test "Ein roter Check macht den Lauf rot, die anderen laufen trotzdem" {
  echo '{"checks": {"rot": "exit 3", "gruen": "touch gelaufen"}}' > .factory/setup.json
  run checks
  [ "$status" -eq 1 ]
  [ -f gelaufen ]
  grep -q '| rot | `exit 3` | ❌ Exit 3 |' "$GITHUB_STEP_SUMMARY"
}

@test "Ohne Checks schlägt der Lauf fehl" {
  echo '{"checks": {}}' > .factory/setup.json
  run checks
  [ "$status" -eq 1 ]
  [[ "$output" == *"enthält keine Checks"* ]]
}
