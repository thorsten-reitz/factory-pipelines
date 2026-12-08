#!/usr/bin/env bats
# Tests für scripts/release.sh: Vorlage und README vor dem Tag umstellen, Tag erst nach grünem Selbsttest
# (ohne Netz: origin ist ein lokales Bare-Repo, gh ein Stub)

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
  mkdir -p templates scripts
  cp "$ROOT/scripts/release.sh" scripts/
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
  git add -A
  git commit -q -m start
  git remote add origin ../origin.git
  git push -q origin main
  git tag -a v0.3.1 -m v0.3.1
  git push -q origin v0.3.1
  # gh-Stub: "run list" antwortet mit $GH_STATE ("<sha> <conclusion>"), jeder Aufruf landet in $GH_LOG
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  cat > "$BATS_TEST_TMPDIR/bin/gh" <<'EOF'
#!/usr/bin/env bash
echo "gh $*" >> "$GH_LOG"
if [ "$1 $2" = "run list" ]; then echo "${GH_STATE:-}"; fi
EOF
  chmod +x "$BATS_TEST_TMPDIR/bin/gh"
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH" GH_LOG="$BATS_TEST_TMPDIR/gh.log" GH_STATE=""
}

@test "Erster Aufruf stellt Vorlage und README um, pusht nach main und setzt keinen Tag" {
  run scripts/release.sh v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [[ "$output" == *"noch einmal ausführen"* ]]
  grep -q 'delivery.yml@v0.3.2' templates/delivery.yml
  grep -q 'checks.yml@v0.3.2' templates/checks.yml
  grep -q 'delivery.yml@v0.3.2' README.md
  grep -q 'checks.yml@v0.3.2' README.md
  grep -q 'refs/tags/v0.3.2.tar.gz' README.md
  grep -q '/opt/factory-pipelines-0.3.2/host/install.sh' README.md
  run grep -q '0\.3\.1' templates/delivery.yml templates/checks.yml README.md
  [ "$status" -eq 1 ]
  [ "$(git diff --name-only HEAD~1 | sort | paste -sd' ')" = "README.md templates/checks.yml templates/delivery.yml" ]
  grep -q 'example/app:v0.3.1' templates/compose.yml
  [ "$(git log -1 --format=%s)" = "Vorlage und README auf v0.3.2" ]
  [ "$(git -C ../origin.git rev-parse main)" = "$(git rev-parse HEAD)" ]
  [ -z "$(git -C ../origin.git tag -l v0.3.2)" ]
  [ ! -e "$GH_LOG" ]
}

@test "Zweiter Aufruf setzt den Tag erst, wenn der Selbsttest auf dem neuen Commit grün ist" {
  scripts/release.sh v0.3.2 >/dev/null
  BUMP=$(git rev-parse HEAD)
  export GH_STATE="$BUMP "
  run scripts/release.sh v0.3.2
  [ "$status" -eq 1 ]
  [[ "$output" == *"nicht grün"* ]]
  [ -z "$(git -C ../origin.git tag -l v0.3.2)" ]
  export GH_STATE="$BUMP success"
  run scripts/release.sh v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ "$(git -C ../origin.git rev-parse 'v0.3.2^{commit}')" = "$BUMP" ]
  [ "$(git -C ../origin.git rev-parse 'v0^{commit}')" = "$BUMP" ]
  [ "$(git -C ../origin.git show v0.3.2:templates/delivery.yml | grep -o 'delivery.yml@v[0-9.]*')" = "delivery.yml@v0.3.2" ]
  grep -q 'gh release create v0.3.2' "$GH_LOG"
  [ "$(git log -1 --format=%s)" = "Vorlage und README auf v0.3.2" ]
}

@test "Eine schon vergebene Version bricht ab, ohne etwas zu ändern" {
  run scripts/release.sh v0.3.1
  [ "$status" -eq 1 ]
  [[ "$output" == *"gibt es schon"* ]]
  [ "$(git log -1 --format=%s)" = "start" ]
  [ -z "$(git status --porcelain)" ]
}

@test "Ungültige Version bricht mit Exit 2 ab" {
  run scripts/release.sh 0.3.2
  [ "$status" -eq 2 ]
}

# Aus PR #7 (Release-Komponente für Java) übernommen: deren Vorlage und README liegen nicht nur in templates/
@test "Vorlage und README der Release-Komponente für Java ziehen mit" {
  mkdir -p java-release .github/workflows
  cat > templates/java-release.yml <<'YML'
jobs:
  release:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release.yml@v0.3.1
YML
  cat > java-release/README.md <<'MD'
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-build.yml@v0.3.1
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-publish.yml@v0.3.1
MD
  git add -A
  git commit -q -m java-release
  git push -q origin main
  run scripts/release.sh v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  grep -q 'java-release.yml@v0.3.2' templates/java-release.yml
  grep -q 'java-release-build.yml@v0.3.2' java-release/README.md
  grep -q 'java-release-publish.yml@v0.3.2' java-release/README.md
  run grep -q '0\.3\.1' templates/java-release.yml java-release/README.md
  [ "$status" -eq 1 ]
}

@test "Kopfkommentare der Workflows ziehen mit, andere Dokumente und Tests behalten ihre Version" {
  mkdir -p .github/workflows docs tests
  cat > .github/workflows/delivery.yml <<'YML'
#       uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.1.0
name: delivery
YML
  echo '    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.4.0' > docs/MIGRATION.md
  echo '    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.3.1' > tests/README.md
  git add -A
  git commit -q -m mehr
  git push -q origin main
  run scripts/release.sh v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  grep -q 'delivery.yml@v0.3.2' .github/workflows/delivery.yml
  grep -q 'delivery.yml@v0.4.0' docs/MIGRATION.md
  grep -q 'delivery.yml@v0.3.1' tests/README.md
  # zweiter Aufruf: alles nennt v0.3.2, es bleibt beim Tag-Schritt
  export GH_STATE="$(git rev-parse HEAD) success"
  run scripts/release.sh v0.3.2
  [ "$status" -eq 0 ] || { echo "$output"; false; }
  [ -n "$(git -C ../origin.git tag -l v0.3.2)" ]
}
