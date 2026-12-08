#!/usr/bin/env bats
# Tests für actions/config/jdk-matrix.sh: JDK-Versionen für die Matrix von checks.yml und delivery.yml

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  cd "$BATS_TEST_TMPDIR"
  mkdir -p java node
  touch java/pom.xml node/package.json
}

matrix() { run "$ROOT/actions/config/jdk-matrix.sh" "$@"; }

@test "all: je Version ein Job, Komma oder Leerzeichen, doppelte einmal, Reihenfolge bleibt" {
  matrix all "25, 21 25" java
  [ "$status" -eq 0 ]
  [ "$output" = 'java=["25","21"]' ]
}

@test "all ohne Versionen: ein Job mit dem JDK des Projekts" {
  matrix all "" java
  [ "$output" = 'java=[""]' ]
}

@test "extra: ohne die Version des Projekts (.java-version, sonst 21)" {
  matrix extra "21 25" java
  [ "$output" = 'java=["25"]' ]
  printf ' 17\n' > java/.java-version
  matrix extra "17 21 25" java
  [ "$output" = 'java=["21","25"]' ]
}

@test "extra: nur die Version des Projekts oder keine Versionen ergibt keine Jobs" {
  matrix extra "21" java
  [ "$output" = 'java=[]' ]
  matrix extra "" java
  [ "$output" = 'java=[]' ]
}

@test "Kein Java-Projekt: Versionen gelten nicht, mit Warnung" {
  matrix all "21 25" node
  [ "$status" -eq 0 ]
  [[ "$output" == *"::warning::"*"kein Java-Projekt"* ]]
  [ "${lines[-1]}" = 'java=[""]' ]
  matrix extra "21 25" node
  [ "${lines[-1]}" = 'java=[]' ]
}

@test "Gradle zählt als Java-Projekt" {
  touch node/build.gradle.kts
  matrix all "21" node
  [ "$output" = 'java=["21"]' ]
}

@test "Ungültige Version oder Modus bricht ab" {
  matrix all '21;touch x' java
  [ "$status" -eq 1 ]
  [[ "$output" == *"ungültige Version"* ]]
  [ ! -e x ]
  matrix extra 'temurin-21' java
  [ "$status" -eq 1 ]
  matrix beide "21" java
  [ "$status" -eq 2 ]
}
