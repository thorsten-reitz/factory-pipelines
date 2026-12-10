#!/usr/bin/env bash
# Entscheidet vor den Checks, ob sie laufen müssen. Sie entfallen in zwei Fällen:
#   docs-only  Zwischen BASE und HEAD_SHA haben sich nur Dokumentationspfade geändert.
#   verified   Ein erfolgreicher Lauf desselben Jobs (VERIFIED_ID) hat denselben Code-Stand schon geprüft:
#              Es gibt das Artefakt verified-<fingerprint>-<id> aus einem Lauf dieses Repos (nicht aus einem Fork).
# Der Fingerabdruck ist ein Hash über den Baum von HEAD_SHA ohne die Dokumentationspfade, dazu Projektordner,
# Muster, VERIFIED_CONTEXT und der Stand dieser Action. Ein PR, der auf reine Doku-Commits in main umgezogen
# ist, und der Push nach main nach einem Rebase-Merge haben so denselben Fingerabdruck wie der geprüfte PR.
#
# Dokumentationspfade: "docs" in .factory/setup.json, sonst docs/**, features/** und *.md im Projektordner:
#   "docs": { "paths": ["docs/**", "features/**", "*.md"], "except": ["docs/operations.md"] }
# Muster wie bei "paths" in GitHub Actions, relativ zum Projektordner: * ohne /, ** auch über /, ? ein Zeichen,
# ein / am Ende steht für den ganzen Ordner. "except" zählt als Code, obwohl es auf "paths" passt (z. B. eine
# Datei, die Tests lesen). Ohne "paths" gelten die Standardmuster, "paths": [] schaltet docs-only ab.
#
# Was sich nicht sicher entscheiden lässt, zählt als Code, dann laufen alle Checks: kein oder unbekannter
# Vergleichsstand, keine geänderte Datei, eine Datei außerhalb des Projektordners, "docs" in falscher Form,
# ausgecheckt ist nicht HEAD_SHA oder der Stand hat Änderungen, Artefakte nicht lesbar.
#
# Läuft im Projektordner. Umgebung:
#   BASE              PR: Basis-Commit, Push: Stand vor dem Push. Leer oder 000…: kein docs-only
#   HEAD_SHA          geprüfter Commit (GITHUB_SHA), muss ausgecheckt sein
#   SKIP_DOCS_ONLY    "true" (Standard): bei reinen Doku-Änderungen überspringen
#   VERIFIED_ID       Name des Nachweises, eindeutig je Job und Matrix-Zweig. Leer: kein Abgleich
#   VERIFIED_CONTEXT  geht in den Fingerabdruck ein (z. B. Version der Pipeline, Konfiguration)
#   GH_TOKEN          Fetch des Basis-Commits und Suche nach Artefakten (permissions: actions: read)
#   SCOPE             Leer: hier entscheiden. Sonst schon entschieden (z. B. in delivery.yml einmal für Checks
#                     und Image): run (Checks laufen) | docs-only | verified. Dann kein Fingerabdruck, kein Nachweis
# Ausgabe (stdout und $GITHUB_OUTPUT): skipped (docs-only | verified | leer), docs_only, fingerprint,
#   marker und marker_path (Artefakt und Datei des Nachweises, leer ohne VERIFIED_ID), marker_data (Inhalt dieser
#   Datei, einzeilig: zum Hochladen in einem anderen Job), verified_run, reason (warum die Checks entfallen, als
#   Markdown für die Zusammenfassung; leer, wenn sie laufen)
set -uo pipefail
export LC_ALL=C
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SETUP=.factory/setup.json
DEFAULT_PATHS='["docs/**", "features/**", "*.md"]'
BASE=${BASE:-}
HEAD_SHA=${HEAD_SHA:-}
ID=$(printf '%s' "${VERIFIED_ID:-}" | tr -c 'A-Za-z0-9._-' '-')
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

DOCS_ONLY=false FP="" MARKER="" MARKER_PATH="" MARKER_DATA="" RUN="" SKIPPED="" PREFIX="" DOCS_RE="" EXCEPT_RE=""
PATTERNS=""

say() { echo "$*" >&2; }
out() {
  echo "$1=$2"
  if [ -n "${GITHUB_OUTPUT:-}" ]; then echo "$1=$2" >>"$GITHUB_OUTPUT"; fi
}
finish() {
  out skipped "$SKIPPED"
  out docs_only "$DOCS_ONLY"
  out fingerprint "$FP"
  out marker "$MARKER"
  out marker_path "$MARKER_PATH"
  out marker_data "$MARKER_DATA"
  out verified_run "$RUN"
  local reason=""
  case "$SKIPPED" in
    docs-only)
      if [ -n "$PATTERNS" ]; then reason="nur Dokumentation geändert ($PATTERNS)"; else reason="nur Dokumentation geändert"; fi ;;
    verified)
      if [ -n "$RUN" ]; then
        reason=$(printf 'schon geprüft: derselbe Code-Stand (Fingerabdruck `%s`) in [Lauf %s](%s/%s/actions/runs/%s)' \
          "${FP:0:12}" "$RUN" "${GITHUB_SERVER_URL:-https://github.com}" "${GITHUB_REPOSITORY:-}" "$RUN")
      else reason="schon geprüft"; fi ;;
  esac
  out reason "$reason"
  exit 0
}

# Glob (Syntax von "paths" in GitHub Actions) → erweiterter regulärer Ausdruck, ohne Anker
glob_re() {
  local g=${1#/} re="" c i=0
  [[ $g == */ ]] && g+="**"
  while [ "$i" -lt "${#g}" ]; do
    c=${g:i:1}
    case "$c" in
      '*')
        if [ "${g:i+1:1}" = '*' ]; then
          if [ "${g:i+2:1}" = / ]; then re+='(.*/)?'; i=$((i + 3)); else re+='.*'; i=$((i + 2)); fi
          continue
        fi
        re+='[^/]*' ;;
      '?') re+='[^/]' ;;
      '.' | '[' | ']' | '\' | '^' | '$' | '+' | '(' | ')' | '{' | '}' | '|') re+="\\$c" ;;
      *) re+="$c" ;;
    esac
    i=$((i + 1))
  done
  printf '%s' "$re"
}
alternatives() {
  local r="" g
  for g in "$@"; do r+="${r:+|}$(glob_re "$g")"; done
  if [ -n "$r" ]; then printf '^(%s)$' "$r"; fi
}

# Pfad relativ zur Wurzel des Repos. Erfolg: Dokumentation. Außerhalb des Projektordners ist alles Code.
is_docs() {
  local p=$1
  [ -n "$DOCS_RE" ] || return 1
  if [ -n "$PREFIX" ]; then
    case "$p" in "$PREFIX"*) p=${p#"$PREFIX"} ;; *) return 1 ;; esac
  fi
  [[ $p =~ $DOCS_RE ]] || return 1
  if [ -n "$EXCEPT_RE" ] && [[ $p =~ $EXCEPT_RE ]]; then return 1; fi
  return 0
}

# Flacher Checkout: nur den einen Commit holen. Mit Token, damit es auch in privaten Repos geht
# (actions/checkout mit persist-credentials: false hinterlässt keinen).
fetch_commit() {
  local key="http.${GITHUB_SERVER_URL:-https://github.com}/.extraheader"
  if [ -n "${GH_TOKEN:-}" ] && [ -z "$(git config --get-all "$key" 2>/dev/null)" ]; then
    GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="$key" \
      GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$GH_TOKEN" | base64 | tr -d '\n')" \
      git fetch --quiet --no-tags --depth=1 origin "$1" 2>/dev/null
  else
    git fetch --quiet --no-tags --depth=1 origin "$1" 2>/dev/null
  fi
}

docs_only() {
  local n=0 path
  if [ "${SKIP_DOCS_ONLY:-true}" != true ]; then say "docs-only: abgeschaltet"; return 1; fi
  if [ -z "$BASE" ] || [ -z "${BASE//0/}" ]; then
    say "docs-only: kein Vergleichsstand (erster Push eines Branches, manueller Start), alle Checks laufen"; return 1
  fi
  git cat-file -e "$BASE^{commit}" 2>/dev/null || fetch_commit "$BASE"
  if ! git cat-file -e "$BASE^{commit}" 2>/dev/null; then
    say "docs-only: Vergleichsstand $BASE nicht gefunden, alle Checks laufen"; return 1
  fi
  # --no-renames: Eine Umbenennung von src/a nach docs/a zählt mit beiden Pfaden, nicht nur mit dem neuen.
  if ! git diff --name-only --no-renames -z "$BASE" "$HEAD_SHA" -- >"$TMP/changed"; then
    say "docs-only: git diff fehlgeschlagen, alle Checks laufen"; return 1
  fi
  while IFS= read -r -d '' path; do
    n=$((n + 1))
    if ! is_docs "$path"; then
      case "$path" in
        "$PREFIX"*) say "docs-only: $path ist keine Dokumentation, alle Checks laufen" ;;
        *) say "docs-only: $path liegt außerhalb des Projektordners, alle Checks laufen" ;;
      esac
      return 1
    fi
  done <"$TMP/changed"
  if [ "$n" -eq 0 ]; then say "docs-only: keine geänderte Datei, alle Checks laufen"; return 1; fi
  say "docs-only: alle $n geänderten Dateien sind Dokumentation, die Checks entfallen"
  return 0
}

# Hash über alle Einträge des Baums (Modus, Typ, Inhalt, Pfad) außer den Dokumentationspfaden
fingerprint() {
  local entry action
  git ls-tree -r -z --full-tree "$HEAD_SHA" >"$TMP/tree" || return 1
  action=$(cat "$HERE/action.yml" "$HERE"/*.sh | sha256sum | cut -d' ' -f1)
  {
    printf 'factory-fingerprint 1\0prefix %s\0context %s\0action %s\0docs %s\0except %s\0' \
      "$PREFIX" "${VERIFIED_CONTEXT:-}" "$action" "$DOCS_RE" "$EXCEPT_RE"
    while IFS= read -r -d '' entry; do
      is_docs "${entry#*$'\t'}" || printf '%s\0' "$entry"
    done <"$TMP/tree"
  } | sha256sum | cut -d' ' -f1
}

# Erfolg und ID des Laufs: Es gibt das Artefakt aus einem Lauf dieses Repos, der nicht aus einem Fork kam.
lookup() {
  local json
  if [ -z "${GITHUB_REPOSITORY:-}" ] || [ -z "${GITHUB_REPOSITORY_ID:-}" ] || [ -z "${GH_TOKEN:-}" ]; then
    say "verified: Repository oder Token unbekannt, alle Checks laufen"; return 1
  fi
  if ! json=$(curl -fsS --retry 2 -m 30 -H "Authorization: Bearer $GH_TOKEN" \
    -H "Accept: application/vnd.github+json" -H "X-GitHub-Api-Version: 2022-11-28" \
    "${GITHUB_API_URL:-https://api.github.com}/repos/$GITHUB_REPOSITORY/actions/artifacts?name=$1&per_page=100"); then
    say "verified: Nachweise nicht lesbar (der Job braucht permissions: actions: read), alle Checks laufen"; return 1
  fi
  if ! jq -er --argjson repo "$GITHUB_REPOSITORY_ID" '[.artifacts[]? | select(.expired == false
      and .workflow_run.repository_id == $repo and .workflow_run.head_repository_id == $repo)]
      | first | .workflow_run.id // empty' <<<"$json"; then
    say "verified: Code-Stand noch nicht geprüft ($1)"; return 1
  fi
}

case "${SCOPE:-}" in
  "") ;;
  run) say "Umfang schon entschieden: alle Checks laufen"; finish ;;
  docs-only) say "Umfang schon entschieden: nur Doku geändert"; DOCS_ONLY=true SKIPPED=docs-only; finish ;;
  verified) say "Umfang schon entschieden: Code-Stand schon geprüft"; SKIPPED=verified; finish ;;
  *) say "Unbekannter Umfang '$SCOPE', alle Checks laufen"; finish ;;
esac

# Ausgecheckt muss genau HEAD_SHA sein, sonst beschreiben Diff und Fingerabdruck nicht, was die Checks sehen
if ! git rev-parse --git-dir >/dev/null 2>&1; then say "Kein Git-Repository, alle Checks laufen"; finish; fi
PREFIX=$(git rev-parse --show-prefix)
HEAD_COMMIT=$(git rev-parse -q --verify "HEAD^{commit}" 2>/dev/null)
if [ -z "$HEAD_SHA" ] || [ "$HEAD_COMMIT" != "$(git rev-parse -q --verify "$HEAD_SHA^{commit}" 2>/dev/null)" ]; then
  say "Ausgecheckt ist nicht $HEAD_SHA, alle Checks laufen"; finish
fi
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  say "Der ausgecheckte Stand hat Änderungen, alle Checks laufen"; finish
fi

if [ ! -f "$SETUP" ] || ! CFG=$(jq -ce --argjson d "$DEFAULT_PATHS" '
    (if has("docs") then .docs else {} end)
    | if type == "object" then {paths: (if has("paths") then .paths else $d end), except: (.except // [])}
      else error("docs") end
    | if (.paths | type) == "array" and (.except | type) == "array"
         and ((.paths + .except) | all(type == "string" and length > 0)) then . else error("docs") end' "$SETUP" 2>/dev/null); then
  say "$SETUP fehlt oder \"docs\" hat nicht die Form {\"paths\": [...], \"except\": [...]}, alle Checks laufen"; finish
fi
mapfile -t DOCS_PATHS < <(jq -r '.paths[]' <<<"$CFG")
mapfile -t EXCEPT_PATHS < <(jq -r '.except[]' <<<"$CFG")
DOCS_RE=$(alternatives "${DOCS_PATHS[@]}")
EXCEPT_RE=$(alternatives "${EXCEPT_PATHS[@]}")
PATTERNS=$(jq -r '[(.paths[] | "`\(.)`"), (.except[] | "außer `\(.)`")] | join(", ")' <<<"$CFG")

if docs_only; then DOCS_ONLY=true SKIPPED=docs-only; fi
FP=$(fingerprint) || FP=""
if [ -n "$FP" ] && [ -n "$ID" ]; then
  MARKER="verified-$FP-$ID"
  MARKER_PATH="${RUNNER_TEMP:-$TMP}/factory-verified/$MARKER.json"
  mkdir -p "$(dirname "$MARKER_PATH")"
  jq -n --arg fingerprint "$FP" --arg id "$ID" --arg commit "$HEAD_COMMIT" --arg prefix "$PREFIX" \
    --arg repository "${GITHUB_REPOSITORY:-}" --arg run "${GITHUB_RUN_ID:-}" --arg attempt "${GITHUB_RUN_ATTEMPT:-}" \
    '{fingerprint: $fingerprint, id: $id, commit: $commit, prefix: $prefix, repository: $repository,
      run: $run, attempt: $attempt}' >"$MARKER_PATH"
  MARKER_DATA=$(jq -c . "$MARKER_PATH")
  if [ -z "$SKIPPED" ] && RUN=$(lookup "$MARKER"); then
    say "verified: Lauf $RUN hat denselben Code-Stand schon geprüft, die Checks entfallen"
    SKIPPED=verified
  fi
fi
finish
