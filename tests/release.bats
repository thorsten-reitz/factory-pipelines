#!/usr/bin/env bats
# Tests für die Regeln eines Releases (scripts/release-version.sh, aufgerufen von .github/workflows/release.yml)
# und den Starter scripts/release.sh. Ohne Netz: origin ist ein lokales Bare-Repo, gh ein Stub.

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  cd "$BATS_TEST_TMPDIR"
  git init -q --bare origin.git
  git -C origin.git symbolic-ref HEAD refs/heads/main
  git init -q work
  cd work
  git checkout -q -b main
  git config user.email test@example.org
  git config user.name Test
  mkdir -p templates scripts upgrade .github/workflows
  cp "$ROOT/scripts/release-version.sh" "$ROOT/scripts/release.sh" scripts/
  cat > templates/delivery.yml <<'EOF'
jobs:
  delivery:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.3.1
EOF
  cat > templates/checks.yml <<'EOF'
jobs:
  ci:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/checks.yml@v0.3.1
EOF
  # ruft keinen Workflow auf: bleibt unverändert, auch wenn eine Versionsnummer darin steht
  cat > templates/compose.yml <<'EOF'
services:
  app:
    image: example/app:v0.3.1
EOF
  cat > README.md <<'EOF'
    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.3.1
    uses: thorsten-reitz/factory-pipelines/.github/workflows/checks.yml@v0.3.1
curl -fsSL https://github.com/thorsten-reitz/factory-pipelines/archive/refs/tags/v0.3.1.tar.gz | tar -xz -C /opt
/opt/factory-pipelines-0.3.1/host/install.sh --pubkey "ssh-ed25519 AAAA… deploy" \
EOF
  # Kopfkommentar eines Workflows: nur der Platzhalter, nie eine Version
  cat > .github/workflows/delivery.yml <<'EOF'
#       uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@vX.Y.Z
name: delivery
EOF
  printf -- '- [ ] `.github/workflows/delivery.yml`: unter `permissions` die Zeile `actions: read` ergänzen\n' > upgrade/unreleased.md
  git add -A
  git commit -q -m start
  git remote add origin ../origin.git
  git push -q origin main
  git tag -a v0.3.1 -m v0.3.1
  git tag -a v0 -m v0
  git push -q origin v0.3.1 v0
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  cat > "$BATS_TEST_TMPDIR/bin/gh" <<'EOF'
#!/usr/bin/env bash
echo "gh $*" >> "$GH_LOG"
EOF
  chmod +x "$BATS_TEST_TMPDIR/bin/gh"
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH" GH_LOG="$BATS_TEST_TMPDIR/gh.log"
}

unchanged() {
  [ "$(git log -1 --format=%s)" = "start" ] && [ -z "$(git status --porcelain)" ]
}

@test "check: neue Version mit Upgrade-Schritten besteht, ohne etwas zu ändern" {
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$output" == *"letzte Version v0.3.1"* ]]
  unchanged
}

@test "bump: Vorlagen, README und Upgrade-Schritte im Versions-Commit, kein Push, kein Tag" {
  run scripts/release-version.sh bump v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  grep -q 'delivery.yml@v0.3.2' templates/delivery.yml
  grep -q 'checks.yml@v0.3.2' templates/checks.yml
  grep -q 'delivery.yml@v0.3.2' README.md
  grep -q 'checks.yml@v0.3.2' README.md
  grep -q 'refs/tags/v0.3.2.tar.gz' README.md
  grep -q '/opt/factory-pipelines-0.3.2/host/install.sh' README.md
  run grep -q '0\.3\.1' templates/delivery.yml templates/checks.yml README.md
  [ "$status" -eq 1 ]
  grep -q 'example/app:v0.3.1' templates/compose.yml
  grep -q 'delivery.yml@vX.Y.Z' .github/workflows/delivery.yml
  [ ! -e upgrade/unreleased.md ]
  grep -q 'actions: read' upgrade/v0.3.2.md
  [ "$(git log -1 --format=%s)" = "Release v0.3.2: Vorlagen, README und Upgrade-Schritte" ]
  [ "$(git diff --name-status HEAD~1 | sort | awk '{print $NF}' | paste -sd' ')" = "README.md templates/checks.yml templates/delivery.yml upgrade/v0.3.2.md" ]
  [ -z "$(git status --porcelain)" ]
  [ "$(git -C ../origin.git log -1 --format=%s main)" = "start" ]
  [ -z "$(git tag -l v0.3.2)" ]
}

@test "Zweiter Start mit derselben Version macht beim Versions-Commit weiter, auch nach einer Korrektur" {
  scripts/release-version.sh bump v0.3.2 >/dev/null
  git push -q origin main
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$output" == *"upgrade/v0.3.2.md"* ]]
  BUMP=$(git rev-parse HEAD)
  run scripts/release-version.sh bump v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$output" == *"kein neuer Commit"* ]]
  [ "$(git rev-parse HEAD)" = "$BUMP" ]
  # Korrektur nach rotem Selbsttest: neuer Commit auf main, die Versions-Stellen bleiben
  echo fix > fix.txt
  git add fix.txt
  git commit -q -m fix
  FIX=$(git rev-parse HEAD)
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  run scripts/release-version.sh bump v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "$(git rev-parse HEAD)" = "$FIX" ]
}

@test "check: ohne Upgrade-Schritte abgelehnt, bevor etwas geändert wird" {
  git rm -q upgrade/unreleased.md
  git commit -q -m start --amend
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"Upgrade-Schritte fehlen"* ]]
  run scripts/release-version.sh bump v0.3.2
  [ "$status" -eq 1 ]
  unchanged
  grep -q 'delivery.yml@v0.3.1' templates/delivery.yml
}

@test "check: Upgrade-Schritte direkt als upgrade/vX.Y.Z.md genügen; beide Dateien zugleich nicht" {
  git mv upgrade/unreleased.md upgrade/v0.3.2.md
  git commit -q -m start --amend
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  echo none > upgrade/unreleased.md
  git add -A
  git commit -q -m start --amend
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"gibt es beide"* ]]
}

@test "check: Upgrade-Schritte in falscher Form abgelehnt" {
  echo "Bitte actions: read ergänzen." > upgrade/unreleased.md
  git commit -qam start --amend
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"unerwartete Zeile"* ]]
  unchanged
}

@test "check: vergebene Version abgelehnt, ohne etwas zu ändern" {
  run scripts/release-version.sh check v0.3.1
  [ "$status" -eq 1 ]
  [[ "$output" == *"gibt es schon"* ]]
  unchanged
}

@test "check: Tag nur auf origin gilt auch als vergeben" {
  git tag -a v0.3.2 -m v0.3.2
  git push -q origin v0.3.2
  git tag -d v0.3.2 >/dev/null
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"gibt es schon"* ]]
}

@test "check: Version nicht höher als die letzte abgelehnt (sort -V, nicht alphabetisch)" {
  git tag -a v0.10.0 -m v0.10.0
  git push -q origin v0.10.0
  run scripts/release-version.sh check v0.9.0
  [ "$status" -eq 1 ]
  [[ "$output" == *"nicht höher als die letzte Version v0.10.0"* ]]
  run scripts/release-version.sh check v0.10.1
  [ "$status" -eq 0 ] || { echo "$output"; false; }
}

@test "check: ungültige Version mit Exit 2" {
  run scripts/release-version.sh check 0.3.2
  [ "$status" -eq 2 ]
  run scripts/release-version.sh check v0.3
  [ "$status" -eq 2 ]
}

@test "check: nur auf main und mit sauberem Stand" {
  git checkout -q -b feature
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"Nur von main"* ]]
  git checkout -q main
  echo x >> README.md
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"uncommittete"* ]]
}

@test "check: ein Workflow, der eine Version nennt, wird abgelehnt (das Token darf .github/workflows nicht ändern)" {
  sed -i 's/@vX.Y.Z/@v0.3.1/' .github/workflows/delivery.yml
  git commit -qam start --amend
  run scripts/release-version.sh check v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *".github/workflows/delivery.yml"* ]]
}

@test "bump: Vorlage und README der Release-Komponente für Java ziehen mit, andere Dokumente und Tests nicht" {
  mkdir -p java-release docs tests
  cat > templates/java-release.yml <<'YML'
jobs:
  release:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release.yml@v0.3.1
YML
  cat > java-release/README.md <<'MD'
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-build.yml@v0.3.1
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-publish.yml@v0.3.1
MD
  echo '    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.4.0' > docs/MIGRATION.md
  echo '    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.3.1' > tests/README.md
  git add -A
  git commit -q -m mehr
  run scripts/release-version.sh bump v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  grep -q 'java-release.yml@v0.3.2' templates/java-release.yml
  grep -q 'java-release-build.yml@v0.3.2' java-release/README.md
  grep -q 'java-release-publish.yml@v0.3.2' java-release/README.md
  grep -q 'delivery.yml@v0.4.0' docs/MIGRATION.md
  grep -q 'delivery.yml@v0.3.1' tests/README.md
}

@test "notes: Abschnitt \"## Upgrade steps\" mit den Schritten, vor und nach dem Umbenennen" {
  run scripts/release-version.sh notes v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "${lines[0]}" = "## Upgrade steps" ]
  [[ "${lines[1]}" == '- [ ] `.github/workflows/delivery.yml`: '* ]]
  scripts/release-version.sh bump v0.3.2 >/dev/null
  run scripts/release-version.sh notes v0.3.2
  [ "$status" -eq 0 ]
  [ "${lines[0]}" = "## Upgrade steps" ]
}

@test "notes: ein Release ohne Schritte sagt none, Hinweise folgen" {
  printf 'none\n\n> Zwei zusätzliche Checks, nicht Pflicht.\n' > upgrade/unreleased.md
  run scripts/release-version.sh notes v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "${lines[0]}" = "## Upgrade steps" ]
  [ "${lines[1]}" = "none" ]
  [ "${lines[2]}" = "> Zwei zusätzliche Checks, nicht Pflicht." ]
}

@test "lint: feste Form der Upgrade-Schritte" {
  ok() { printf '%b' "$1" > u.md; run scripts/release-version.sh lint u.md; [ "$status" -eq 0 ] || { echo "$1 → $output"; false; }; }
  bad() { printf '%b' "$1" > u.md; run scripts/release-version.sh lint u.md; [ "$status" -eq 1 ] || { echo "$1 → $output"; false; }; }
  ok 'none\n'
  ok 'none'
  ok '\nnone\n\n> Hinweis\n'
  ok '- [ ] `a.yml`: x\n- [ ] `b.yml`: y\n  Folgezeile\n    `code`\n\n> Hinweis\n>\n> mehr\n'
  ok '- [ ] `a.yml`: x\r\n'
  bad ''
  bad '\n\n'
  bad '> nur Hinweis\n'
  bad 'none\n- [ ] `a.yml`: x\n'
  bad '- [ ] `a.yml`: x\nnone\n'
  bad '- [ ] a.yml: x\n'
  bad '- [x] `a.yml`: x\n'
  bad '* [ ] `a.yml`: x\n'
  bad '  eingerückt ohne Schritt\n'
  bad '- [ ] `a.yml`: x\n> Hinweis\n- [ ] `b.yml`: y\n'
  bad '# Upgrade steps\nnone\n'
  bad 'None\n'
}

@test "release.sh startet nur den Workflow auf main, mit Probelauf auf Wunsch" {
  run scripts/release.sh v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  grep -qx 'gh workflow run release.yml -R thorsten-reitz/factory-pipelines --ref main -f version=v0.3.2 -f rehearsal=false' "$GH_LOG"
  run scripts/release.sh v0.3.2 --probelauf
  [ "$status" -eq 0 ]
  grep -qx 'gh workflow run release.yml -R thorsten-reitz/factory-pipelines --ref main -f version=v0.3.2 -f rehearsal=true' "$GH_LOG"
  run scripts/release.sh 0.3.2
  [ "$status" -eq 2 ]
  run scripts/release.sh v0.3.2 --jetzt
  [ "$status" -eq 2 ]
  [ "$(wc -l < "$GH_LOG")" -eq 2 ]
  unchanged
}
