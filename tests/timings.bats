#!/usr/bin/env bats
# Unit-Tests für die Tabelle der Zeiten: actions/lib/timings.sh (Zeilen, Teile, Markdown),
# actions/build-test/timings.sh (Zeilen aus den Ergebnissen der Schritte) und actions/lib/ci-timings.sh
# (beide Teile von "Checks, Image, Test-Umgebung" in einer Tabelle)

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  L="$ROOT/actions/lib/timings.sh"
  export RUNNER_TEMP="$BATS_TEST_TMPDIR" GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR/summary.md"
  D="$BATS_TEST_TMPDIR/part"
  unset FACTORY_JAVA_VERSION
}

@test "Tabelle: eine Zeile je Schritt mit Dauer und Ergebnis, Gesamt" {
  bash "$L" start "$D"
  bash "$L" row "$D" Install 42 ok
  bash "$L" row "$D" 'Check `build`' 425 failed "Exit 1"
  bash "$L" row "$D" 'Check `a|b`' "" not-run
  bash "$L" row "$D" E2E "" skipped "kein e2e"
  part=$(bash "$L" part "$D" "Install und Checks")
  [ -f "$D/part.json" ]
  run bash "$L" render Checks <<<"[$(jq -c '.start = 1000 | .end = 1985' <<<"$part")]"
  [ "$status" -eq 0 ]
  echo "$output"
  [[ "$output" == *"### Zeiten: Checks"* ]]
  [[ "$output" == *'| Install | 0:42 | ✅ ok |'* ]]
  [[ "$output" == *'| Check `build` | 7:05 | ❌ fehlgeschlagen (Exit 1) |'* ]]
  [[ "$output" == *'| Check `a\|b` | – | ⏸ nicht gelaufen |'* ]]
  [[ "$output" == *'| E2E | – | ⏭ entfällt: kein e2e |'* ]]
  [[ "$output" == *'| **Gesamt** | **16:25** | |'* ]]
}

@test "Tabelle: zwei Teile mit je eigener Zeit, Gesamt vom ersten Start bis zum letzten Ende, Java im Titel" {
  parts='[{"name":"Install und Checks","start":100,"end":604,"java":"21","rows":[{"step":"Install","s":42,"result":"ok"}]},
          {"name":"Image, Test-Umgebung, E2E","start":110,"end":572,"rows":[{"step":"Image bauen","s":190,"result":"ok"}]}]'
  run bash "$L" render "Checks, Image, Test-Umgebung" <<<"$parts"
  echo "$output"
  [[ "$output" == *"### Zeiten: Checks, Image, Test-Umgebung (Java 21)"* ]]
  [[ "$output" == *'| *Install und Checks gesamt* | *8:24* | |'* ]]
  [[ "$output" == *'| *Image, Test-Umgebung, E2E gesamt* | *7:42* | |'* ]]
  [[ "$output" == *'| **Gesamt** | **8:24** | |'* ]]
  [[ "$output" == *"gleichzeitig"* ]]
}

@test "Tabelle: ausgelassener Teil mit Grund, Teil ohne Zeilen mit Ergebnis des Jobs, über eine Stunde" {
  parts='[{"name":"Install und Checks","skip":"nur Dokumentation geändert (`docs/**`)"},
          {"name":"Image, Test-Umgebung, E2E","outcome":"cancelled","start":0,"end":3725,"rows":[]}]'
  run bash "$L" render X <<<"$parts"
  echo "$output"
  [[ "$output" == *'| Install und Checks | – | ⏭ entfällt: nur Dokumentation geändert (`docs/**`) |'* ]]
  [[ "$output" == *'| Image, Test-Umgebung, E2E | – | ❌ fehlgeschlagen (abgebrochen) |'* ]]
  [[ "$output" == *'| **Gesamt** | **1:02:05** | |'* ]]
}

@test "Zeiten scheitern nie: kaputte Eingabe, fehlender Ordner, unbekannter Befehl" {
  run bash "$L" render X <<<"kein json"
  [ "$status" -eq 0 ]
  run bash "$L" row /proc/nicht/beschreibbar Install 1 ok
  [ "$status" -eq 0 ]
  run bash "$L" export "$BATS_TEST_TMPDIR/fehlt" 1
  [ "$status" -eq 0 ]
  [ -z "$output" ]
  run bash "$L" gibtsnicht
  [ "$status" -eq 0 ]
  run bash "$L" row "$D" Install keinezahl ok
  [ "$status" -eq 0 ]
  [ "$(jq -r .s "$D/rows.jsonl")" = null ]
}

@test "export: Start des Jobs statt des eigenen, Ende jetzt" {
  bash "$L" start "$D"
  bash "$L" part "$D" Checks success >/dev/null
  run bash "$L" export "$D" 123
  [ "$(jq -r .start <<<"$output")" = 123 ]
  [ "$(jq -r '.end >= 123' <<<"$output")" = true ]
  [ "$(jq -r .outcome <<<"$output")" = success ]
}

# build-test: Zeitmarken wie von den Schritten der Action geschrieben
build_test() {
  local d="$RUNNER_TEMP/factory-timings/build-test"
  mkdir -p "$d"; echo 1000 > "$d/start"; echo 1190 > "$d/build.end"; echo 1225 > "$d/scan.end"
  run env BUILD="${BUILD-success}" SCAN="${SCAN-success}" SCAN_ON="${SCAN_ON-true}" TESTENV="${TESTENV-success}" \
    TESTENV_ON="${TESTENV_ON-true}" E2E_ON="${E2E_ON-true}" PUSH="${PUSH-}" PUSH_ON="${PUSH_ON-false}" SUMMARY=true \
    bash "$ROOT/actions/build-test/timings.sh"
  steps=$(jq -r '.rows[] | "\(.step)=\(.result)"' "$d/part.json" | paste -sd,)
}

@test "build-test: Image, Scan, Test-Umgebung und E2E aus test-env.sh, in dieser Reihenfolge" {
  d="$RUNNER_TEMP/factory-timings/build-test"
  mkdir -p "$d/testenv"
  printf '%s\n' '{"step":"Test-Umgebung","s":80,"result":"ok"}' '{"step":"E2E","s":160,"result":"ok"}' > "$d/testenv/rows.jsonl"
  build_test
  [ "$status" -eq 0 ]
  [ "$steps" = "Image bauen=ok,Sicherheits-Scan=ok,Test-Umgebung=ok,E2E=ok" ]
  [ "$(jq -r '.rows[0].s, .rows[1].s' "$d/part.json" | paste -sd,)" = "190,35" ]
  grep -q '| Image bauen | 3:10 | ✅ ok |' "$GITHUB_STEP_SUMMARY"
}

@test "build-test: Build rot, alles danach nicht gelaufen" {
  BUILD=failure SCAN=skipped TESTENV=skipped PUSH_ON=true PUSH=skipped build_test
  [ "$status" -eq 0 ]
  [ "$steps" = "Image bauen=failed,Sicherheits-Scan=not-run,Test-Umgebung=not-run,E2E=not-run,Push=not-run" ]
}

@test "build-test: verified mit Push - Test-Umgebung und E2E entfallen mit Grund" {
  TESTENV_ON=false TESTENV=skipped PUSH_ON=true PUSH=success SCAN_ON=false SCAN=skipped build_test
  [ "$steps" = "Image bauen=ok,Sicherheits-Scan=skipped,Test-Umgebung=skipped,E2E=skipped,Push=ok" ]
  grep -q 'entfällt: Code-Stand schon geprüft' "$GITHUB_STEP_SUMMARY"
}

# ci-timings: beide Teile in einer Tabelle
ci_timings() {
  run env SKIPPED="${SKIPPED-}" REASON="${REASON-}" PUSH_IMAGE="${PUSH_IMAGE-false}" CHECKS="${CHECKS-success}" \
    IMAGE="${IMAGE-success}" CHECKS_PART="${CHECKS_PART-}" IMAGE_PART="${IMAGE_PART-}" bash "$ROOT/actions/lib/ci-timings.sh"
}

@test "ci: beide Teile mit ihren Zeilen" {
  CHECKS_PART='{"name":"x","start":100,"end":604,"rows":[{"step":"Install","s":42,"result":"ok"}]}' \
    IMAGE_PART='{"name":"y","start":110,"end":572,"rows":[{"step":"E2E","s":160,"result":"failed"}]}' IMAGE=failure ci_timings
  [ "$status" -eq 0 ]
  echo "$output"
  [[ "$output" == *'| Install | 0:42 | ✅ ok |'* ]]
  [[ "$output" == *'| E2E | 2:40 | ❌ fehlgeschlagen |'* ]]
  [[ "$output" == *'| **Gesamt** | **8:24** | |'* ]]
  grep -q 'Gesamt' "$GITHUB_STEP_SUMMARY"
}

@test "ci: docs-only nennt für beide Teile den Grund" {
  SKIPPED=docs-only REASON='nur Dokumentation geändert (`docs/**`)' CHECKS=skipped IMAGE=skipped ci_timings
  echo "$output"
  [[ "$output" == *'| Install und Checks | – | ⏭ entfällt: nur Dokumentation geändert (`docs/**`) |'* ]]
  [[ "$output" == *'| Image, Test-Umgebung, E2E | – | ⏭ entfällt: nur Dokumentation geändert (`docs/**`) |'* ]]
  [[ "$output" == *'| **Gesamt** | **–** | |'* ]]
  [[ "$output" != *"gleichzeitig"* ]]
}

@test "ci: verified ohne Push nennt Fingerabdruck und warum kein Image gebaut wird" {
  SKIPPED=verified REASON='schon geprüft: derselbe Code-Stand (Fingerabdruck `abc`) in [Lauf 7](u)' CHECKS=skipped IMAGE=skipped ci_timings
  echo "$output"
  [[ "$output" == *'| Install und Checks | – | ⏭ entfällt: schon geprüft: derselbe Code-Stand (Fingerabdruck `abc`) in [Lauf 7](u) |'* ]]
  [[ "$output" == *'ohne Deploy wird kein Image gebaut |'* ]]
}

@test "ci: Teil ohne Zeiten (Job früh gescheitert) steht mit seinem Ergebnis darin; kaputte Eingabe scheitert nicht" {
  CHECKS=failure CHECKS_PART='kein json' ci_timings
  [ "$status" -eq 0 ]
  echo "$output"
  [[ "$output" == *'| Install und Checks | – | ❌ fehlgeschlagen |'* ]]
  GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR" ci_timings
  [ "$status" -eq 0 ]
}
