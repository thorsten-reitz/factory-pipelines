#!/usr/bin/env bats
# Tests für actions/checks/scope.sh: docs-only, Fingerabdruck und Nachweise (ohne Netz: curl ist ein Stub)

setup() {
  ROOT="$(cd "$BATS_TEST_DIRNAME/.." && pwd)"
  cd "$BATS_TEST_TMPDIR"
  git init -q -b main repo
  cd repo
  git config user.email test@example.org
  git config user.name Test
  mkdir -p .factory src docs features
  echo '{"checks": {"test": "true"}}' > .factory/setup.json
  echo 'echo app' > src/app.sh
  echo '# Doku' > docs/guide.md
  echo '# Betrieb' > docs/operations.md
  echo '# Features' > features/INDEX.md
  echo '# Projekt' > README.md
  commit start
  export GITHUB_STEP_SUMMARY="$BATS_TEST_TMPDIR/summary.md" RUNNER_TEMP="$BATS_TEST_TMPDIR"
  export CURL_LOG="$BATS_TEST_TMPDIR/curl.log" CURL_RESPONSE="$BATS_TEST_TMPDIR/artifacts.json"
  unset GITHUB_OUTPUT GH_TOKEN VERIFIED_ID VERIFIED_CONTEXT SKIP_DOCS_ONLY CURL_FAIL
  mkdir -p "$BATS_TEST_TMPDIR/bin"
  cat > "$BATS_TEST_TMPDIR/bin/curl" <<'EOF'
#!/usr/bin/env bash
echo "$*" >> "$CURL_LOG"
[ -z "${CURL_FAIL:-}" ] || exit 22
cat "$CURL_RESPONSE"
EOF
  chmod +x "$BATS_TEST_TMPDIR/bin/curl"
  export PATH="$BATS_TEST_TMPDIR/bin:$PATH"
  export GITHUB_REPOSITORY=owner/repo GITHUB_REPOSITORY_ID=42
}

commit() { git add -A && git commit -q -m "$1"; }
sha() { git rev-parse HEAD; }
# scope.sh mit BASE und HEAD_SHA (Standard: HEAD); stdout in $output, stderr in $BATS_TEST_TMPDIR/stderr
scope() { run env BASE="$1" HEAD_SHA="${2:-$(sha)}" bash -c '"$0" 2>"$1"' "$ROOT/actions/checks/scope.sh" "$BATS_TEST_TMPDIR/stderr"; }
val() { sed -n "s/^$1=//p" <<<"$output"; }
fp() { scope "" "${1:-}"; val fingerprint; }
setup_docs() { jq --argjson d "$1" '.docs = $d' .factory/setup.json > s.json && mv s.json .factory/setup.json && commit "docs: $1"; }
artifacts() { # repository_id head_repository_id expired
  printf '{"artifacts": [{"name": "x", "expired": %s, "workflow_run": {"id": 7, "repository_id": %s, "head_repository_id": %s}}]}' "$3" "$1" "$2" > "$CURL_RESPONSE"
}

@test "Nur Doku geändert: docs/**, features/** und *.md im Wurzelordner" {
  base=$(sha)
  echo mehr >> docs/guide.md; echo erledigt >> features/INDEX.md; echo mehr >> README.md
  mkdir -p docs/tief/er && echo x > docs/tief/er/bild.svg
  commit doku
  scope "$base"
  [ "$status" -eq 0 ]
  [ "$(val docs_only)" = true ]
  [ "$(val skipped)" = docs-only ]
  [[ "$(val reason)" == "nur Dokumentation geändert ("*'`docs/**`'* ]]
}

@test "Markdown in einem Unterordner ist Code" {
  base=$(sha)
  echo notiz > src/NOTES.md
  commit notiz
  scope "$base"
  [ "$(val docs_only)" = false ]
  [ "$(val skipped)" = "" ]
  grep -q 'src/NOTES.md ist keine Dokumentation' "$BATS_TEST_TMPDIR/stderr"
}

@test "Code und Doku geändert: alle Checks laufen" {
  base=$(sha)
  echo mehr >> docs/guide.md; echo 'echo neu' >> src/app.sh
  commit beides
  scope "$base"
  [ "$(val docs_only)" = false ]
}

@test "Umbenennung nach docs/ zählt mit dem alten Pfad (--no-renames)" {
  base=$(sha)
  git mv src/app.sh docs/app.sh
  commit umbenannt
  scope "$base"
  [ "$(val docs_only)" = false ]
  grep -q 'src/app.sh ist keine Dokumentation' "$BATS_TEST_TMPDIR/stderr"
}

@test "Umbenennung nach docs/ zählt auch mit diff.renames=copies" {
  git config diff.renames copies
  base=$(sha)
  git mv src/app.sh docs/app.sh
  commit umbenannt
  scope "$base"
  [ "$(val docs_only)" = false ]
}

@test "except: eine Datei unter docs/ zählt als Code" {
  setup_docs '{"except": ["docs/operations.md"]}'
  base=$(sha)
  echo neu >> docs/operations.md
  commit betrieb
  scope "$base"
  [ "$(val docs_only)" = false ]
  base=$(sha)
  echo neu >> docs/guide.md
  commit doku
  scope "$base"
  [ "$(val docs_only)" = true ]
  [[ "$(val reason)" == *'außer `docs/operations.md`'* ]]
}

@test "Eigene paths ersetzen die Standardmuster, ein / am Ende steht für den Ordner" {
  setup_docs '{"paths": ["handbuch/", "**.adoc"]}'
  base=$(sha)
  echo neu >> docs/guide.md
  commit doku
  scope "$base"
  [ "$(val docs_only)" = false ]
  base=$(sha)
  mkdir -p handbuch/a src/b && echo x > handbuch/a/kapitel.txt && echo y > src/b/info.adoc
  commit handbuch
  scope "$base"
  [ "$(val docs_only)" = true ]
}

@test "Muster: * und ? bleiben in einem Ordner, Sonderzeichen gelten wörtlich" {
  setup_docs '{"paths": ["docs/*.md", "v?.txt", "a+b.md"]}'
  for f in docs/neu.md v1.txt a+b.md; do
    base=$(sha); mkdir -p "$(dirname "$f")"; echo x > "$f"; commit "$f"
    scope "$base"
    [ "$(val docs_only)" = true ] || { echo "$f"; false; }
  done
  for f in docs/tief/neu.md v10.txt aab.md; do
    base=$(sha); mkdir -p "$(dirname "$f")"; echo x > "$f"; commit "$f"
    scope "$base"
    [ "$(val docs_only)" = false ] || { echo "$f"; false; }
  done
}

@test "paths: [] schaltet docs-only ab" {
  setup_docs '{"paths": []}'
  base=$(sha)
  echo mehr >> README.md
  commit readme
  scope "$base"
  [ "$(val docs_only)" = false ]
}

@test "docs in falscher Form: alles läuft, kein Fingerabdruck" {
  setup_docs '"docs/**"'
  base=$(sha)
  echo mehr >> README.md
  commit readme
  scope "$base"
  [ "$status" -eq 0 ]
  [ "$(val docs_only)" = false ]
  [ "$(val fingerprint)" = "" ]
  setup_docs '{"paths": ["docs/**", 3]}'
  scope "$base"
  [ "$(val fingerprint)" = "" ]
}

@test "Ohne, mit leerem oder unbekanntem Vergleichsstand laufen alle Checks" {
  echo mehr >> README.md
  commit readme
  for b in "" 0000000000000000000000000000000000000000 1234567890abcdef1234567890abcdef12345678; do
    scope "$b"
    [ "$status" -eq 0 ]
    [ "$(val docs_only)" = false ] || { echo "BASE=$b"; false; }
  done
}

@test "Keine geänderte Datei: alle Checks laufen" {
  scope "$(sha)"
  [ "$(val docs_only)" = false ]
  grep -q 'keine geänderte Datei' "$BATS_TEST_TMPDIR/stderr"
}

@test "Projekt im Unterordner: Muster gelten dort, alles außerhalb ist Code" {
  mkdir -p app/.factory app/docs && cp .factory/setup.json app/.factory/ && echo x > app/docs/a.md && echo x > app/main.sh
  commit app
  cd app
  base=$(sha); echo mehr >> docs/a.md; echo y > CHANGES.md; commit doku
  scope "$base"
  [ "$(val docs_only)" = true ]
  base=$(sha); echo mehr >> ../README.md; commit readme-oben
  scope "$base"
  [ "$(val docs_only)" = false ]
  grep -q 'README.md liegt außerhalb des Projektordners' "$BATS_TEST_TMPDIR/stderr"
}

@test "Fingerabdruck: gleich nach Doku-Commits, anders nach Code-Commits" {
  a=$(fp)
  [ ${#a} -eq 64 ]
  echo mehr >> docs/guide.md; echo mehr >> README.md; commit doku
  [ "$(fp)" = "$a" ]
  echo 'echo neu' >> src/app.sh; commit code
  [ "$(fp)" != "$a" ]
}

@test "Fingerabdruck: Umbenennung nach docs/ ändert ihn" {
  a=$(fp)
  git mv src/app.sh docs/app.sh; commit umbenannt
  [ "$(fp)" != "$a" ]
}

@test "Fingerabdruck: Modus und Ausnahme (except) zählen" {
  a=$(fp)
  chmod +x src/app.sh; commit modus
  b=$(fp)
  [ "$b" != "$a" ]
  setup_docs '{"except": ["docs/operations.md"]}'
  c=$(fp)
  echo neu >> docs/operations.md; commit betrieb
  [ "$(fp)" != "$c" ]
}

@test "Fingerabdruck: PR auf Doku-Commits in main umgezogen und Rebase-Merge behalten ihn" {
  git checkout -q -b feature
  echo 'echo feature' >> src/app.sh; commit feature
  pr=$(fp)
  git checkout -q main
  echo erledigt >> features/INDEX.md; commit status
  git checkout -q feature
  git rebase -q main
  [ "$(fp)" = "$pr" ]
  # Rebase-Merge: main bekommt einen neuen Commit mit demselben Baum
  git checkout -q main
  git merge -q --ff-only feature
  git commit -q --amend -m "rebase-merge"
  [ "$(fp)" = "$pr" ]
}

@test "Fingerabdruck hängt von verified-context und Projektordner ab" {
  a=$(fp)
  b=$(VERIFIED_CONTEXT=v1 fp)
  [ "$b" != "$a" ]
  mkdir -p app/.factory && cp .factory/setup.json app/.factory/ && commit app
  c=$(fp)
  d=$(cd app && fp)
  [ "$d" != "$c" ]
}

@test "Geänderter Stand oder anderer Commit ausgecheckt: kein Fingerabdruck, alles läuft" {
  base=$(sha)
  echo mehr >> docs/guide.md; commit doku
  echo ungespeichert >> src/app.sh
  scope "$base"
  [ "$(val fingerprint)" = "" ]
  [ "$(val docs_only)" = false ]
  git checkout -q -- src/app.sh
  scope "$base" "$base"
  [ "$(val fingerprint)" = "" ]
  [ "$(val docs_only)" = false ]
}

@test "Kein Git-Repository: alles läuft" {
  mkdir -p "$BATS_TEST_TMPDIR/lose/.factory" && cp .factory/setup.json "$BATS_TEST_TMPDIR/lose/.factory/"
  cd "$BATS_TEST_TMPDIR/lose"
  scope abc def
  [ "$status" -eq 0 ]
  [ "$(val docs_only)" = false ]
  [ "$(val fingerprint)" = "" ]
}

@test "Nachweis aus einem Lauf dieses Repos: verified" {
  artifacts 42 42 false
  echo 'echo neu' >> src/app.sh; commit code
  VERIFIED_ID=delivery-ci GH_TOKEN=t scope ""
  [ "$(val skipped)" = verified ]
  [ "$(val verified_run)" = 7 ]
  [ "$(val marker)" = "verified-$(val fingerprint)-delivery-ci" ]
  grep -q "actions/artifacts?name=verified-$(val fingerprint)-delivery-ci&" "$CURL_LOG"
  [[ "$(val reason)" == "schon geprüft: "*'[Lauf 7]('*'/actions/runs/7)' ]]
}

@test "Nachweis aus einem Fork oder abgelaufen: alles läuft" {
  artifacts 42 99 false
  VERIFIED_ID=ci GH_TOKEN=t scope ""
  [ "$(val skipped)" = "" ]
  artifacts 42 42 true
  VERIFIED_ID=ci GH_TOKEN=t scope ""
  [ "$(val skipped)" = "" ]
  echo '{"artifacts": []}' > "$CURL_RESPONSE"
  VERIFIED_ID=ci GH_TOKEN=t scope ""
  [ "$(val skipped)" = "" ]
}

@test "Artefakte nicht lesbar (fehlt actions: read) oder kein Token: alles läuft" {
  artifacts 42 42 false
  CURL_FAIL=1 VERIFIED_ID=ci GH_TOKEN=t scope ""
  [ "$status" -eq 0 ]
  [ "$(val skipped)" = "" ]
  grep -q 'actions: read' "$BATS_TEST_TMPDIR/stderr"
  VERIFIED_ID=ci scope ""
  [ "$(val skipped)" = "" ]
}

@test "docs-only geht vor, ohne Abfrage der Artefakte" {
  artifacts 42 42 false
  base=$(sha); echo mehr >> README.md; commit readme
  VERIFIED_ID=ci GH_TOKEN=t scope "$base"
  [ "$(val skipped)" = docs-only ]
  [ ! -f "$CURL_LOG" ]
}

@test "Ohne verified-id kein Abgleich; Nachweis-Datei und bereinigter Name" {
  artifacts 42 42 false
  scope ""
  [ "$(val marker)" = "" ]
  [ ! -f "$CURL_LOG" ]
  echo '{"artifacts": []}' > "$CURL_RESPONSE"
  VERIFIED_ID='checks java/21' GH_TOKEN=t scope ""
  m=$(val marker)
  [ "$m" = "verified-$(val fingerprint)-checks-java-21" ]
  [ "$(jq -r .commit "$(val marker_path)")" = "$(sha)" ]
  [ "$(jq -r .fingerprint "$(val marker_path)")" = "$(val fingerprint)" ]
}

@test "skip-docs-only false: Doku-Änderungen prüfen trotzdem" {
  base=$(sha); echo mehr >> README.md; commit readme
  SKIP_DOCS_ONLY=false scope "$base"
  [ "$(val docs_only)" = false ]
  [ "$(val skipped)" = "" ]
}

@test "Ausgaben landen auch in GITHUB_OUTPUT" {
  export GITHUB_OUTPUT="$BATS_TEST_TMPDIR/out"
  base=$(sha); echo mehr >> README.md; commit readme
  scope "$base"
  grep -qx 'skipped=docs-only' "$GITHUB_OUTPUT"
  grep -q '^fingerprint=[0-9a-f]\{64\}$' "$GITHUB_OUTPUT"
}
