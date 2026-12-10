#!/usr/bin/env bats
# Unit-Tests für actions/lib/ci-result.sh: das Gesamtergebnis von "Checks, Image, Test-Umgebung" aus den
# Ergebnissen der gleichzeitig laufenden Teile (Job ci-checks und ci-image in delivery.yml)

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  export SETUP=success SKIPPED="" PUSH_IMAGE=false CHECKS=success IMAGE=success
}

result() { run bash "$ROOT/actions/lib/ci-result.sh"; }

@test "Beide Teile grün: grün" {
  result
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "Checks rot, Image grün: rot" {
  CHECKS=failure result
  [ "$status" -eq 1 ]
  [[ "$output" == *"::error::Checks: failure"* ]]
}

@test "Image, Test-Umgebung oder E2E rot, Checks grün: rot" {
  IMAGE=failure result
  [ "$status" -eq 1 ]
  [[ "$output" == *"::error::Image, Test-Umgebung, E2E: failure"* ]]
}

@test "Ein abgebrochener Teil: rot" {
  IMAGE=cancelled result
  [ "$status" -eq 1 ]
  CHECKS=cancelled result
  [ "$status" -eq 1 ]
}

@test "Ein Teil, der laufen musste, wurde übersprungen: rot (übersprungen zählt bei GitHub als Erfolg)" {
  CHECKS=skipped result
  [ "$status" -eq 1 ]
  IMAGE=skipped result
  [ "$status" -eq 1 ]
  CHECKS="" result
  [ "$status" -eq 1 ]
}

@test "Konfiguration rot oder abgebrochen: rot, auch wenn beide Teile übersprungen sind" {
  SETUP=failure CHECKS=skipped IMAGE=skipped result
  [ "$status" -eq 1 ]
  SETUP=cancelled CHECKS=skipped IMAGE=skipped result
  [ "$status" -eq 1 ]
}

@test "docs-only: beide Teile entfallen, grün" {
  SKIPPED=docs-only CHECKS=skipped IMAGE=skipped result
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  SKIPPED=docs-only PUSH_IMAGE=true CHECKS=skipped IMAGE=skipped result
  [ "$status" -eq 0 ]
}

@test "verified ohne Push: beide Teile entfallen, grün" {
  SKIPPED=verified CHECKS=skipped IMAGE=skipped result
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "verified mit Push: Image muss gebaut und gepusht sein" {
  SKIPPED=verified PUSH_IMAGE=true CHECKS=skipped IMAGE=success result
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  SKIPPED=verified PUSH_IMAGE=true CHECKS=skipped IMAGE=failure result
  [ "$status" -eq 1 ]
  SKIPPED=verified PUSH_IMAGE=true CHECKS=skipped IMAGE=skipped result
  [ "$status" -eq 1 ]
}

@test "Ein ausgelassener Teil, der trotzdem rot ist: rot" {
  SKIPPED=docs-only CHECKS=failure IMAGE=skipped result
  [ "$status" -eq 1 ]
}

@test "Unbekannte Entscheidung: rot" {
  SKIPPED=irgendwas result
  [ "$status" -eq 1 ]
}
