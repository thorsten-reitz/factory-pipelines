#!/usr/bin/env bash
# Zeiten der Schritte für die Zusammenfassung eines Laufs ($GITHUB_STEP_SUMMARY). Ein Teil (die Checks, das Image
# mit Test-Umgebung) sammelt seine Zeilen in einem Ordner; am Ende wird daraus ein Teil-Objekt (JSON) und aus
# einem oder mehreren Teilen eine Tabelle. Nichts hier darf einen Lauf scheitern lassen: Jeder Aufruf endet mit 0,
# auch wenn jq fehlt, ein Ordner nicht beschreibbar oder die Eingabe kaputt ist.
#
#   timings.sh start  DIR                            Messung beginnen: Startzeit, keine Zeilen
#   timings.sh row    DIR SCHRITT SEKUNDEN ERGEBNIS [HINWEIS]
#                                                    eine Zeile; ERGEBNIS: ok | failed | not-run | skipped
#   timings.sh part   DIR NAME [OUTCOME] [ENTFÄLLT]  Teil-Objekt nach stdout und DIR/part.json:
#                     {name, start, end, rows, java?, outcome?, skip?}. OUTCOME (success, failure, …) zählt, wenn
#                     der Teil keine Zeilen hat; ENTFÄLLT ist der Grund, wenn die Arbeit ausgelassen wurde.
#   timings.sh export DIR [START]                    DIR/part.json einzeilig, mit START statt der eigenen Startzeit
#                                                    und jetzt als Ende (für Job-Ausgaben)
#   timings.sh render TITEL < TEILE                  Markdown-Tabelle aus einem JSON-Array von Teil-Objekten
set -uo pipefail

now() { date +%s; }

cmd_start() {
  mkdir -p "$1" && rm -f "$1/rows.jsonl" "$1/part.json" && now >"$1/start"
}

cmd_row() {
  local dir=$1 step=$2 s=$3 result=$4 note=${5:-}
  [[ $s =~ ^[0-9]+$ ]] || s=null
  mkdir -p "$dir"
  jq -nc --arg step "$step" --argjson s "$s" --arg result "$result" --arg note "$note" \
    '{step: $step, s: $s, result: $result} + (if $note != "" then {note: $note} else {} end)' >>"$dir/rows.jsonl"
}

cmd_part() {
  local dir=$1 name=$2 outcome=${3:-} skip=${4:-} start="" rows="[]"
  start=$(cat "$dir/start" 2>/dev/null) || start=""
  [[ $start =~ ^[0-9]+$ ]] || start=null
  if [ -s "$dir/rows.jsonl" ]; then rows=$(jq -sc '.' "$dir/rows.jsonl") || rows="[]"; fi
  mkdir -p "$dir"
  jq -nc --arg name "$name" --argjson start "$start" --argjson end "$(now)" --argjson rows "$rows" \
    --arg outcome "$outcome" --arg skip "$skip" --arg java "${FACTORY_JAVA_VERSION:-}" \
    '{name: $name, start: $start, end: $end, rows: $rows}
     + (if $outcome != "" then {outcome: $outcome} else {} end)
     + (if $skip != "" then {skip: $skip} else {} end)
     + (if $java != "" then {java: $java} else {} end)' | tee "$dir/part.json"
}

cmd_export() {
  local start=${2:-}
  [[ $start =~ ^[0-9]+$ ]] || start=null
  jq -c --argjson start "$start" --argjson end "$(now)" \
    '. + {end: $end} + (if $start != null then {start: $start} else {} end)' "$1/part.json"
}

cmd_render() {
  jq -r --arg title "$1" '
    def pad: tostring | if length < 2 then "0" + . else . end;
    def dur: if type != "number" then "–"
      else (floor) as $t
        | if $t >= 3600 then "\($t / 3600 | floor):\($t % 3600 / 60 | floor | pad):\($t % 60 | pad)"
          else "\($t / 60 | floor):\($t % 60 | pad)" end end;
    def cell: tostring | gsub("\\|"; "\\|") | gsub("\n"; " ");
    def res: (.note // "") as $n
      | if .result == "ok" then "✅ ok" + (if $n != "" then " (\($n))" else "" end)
        elif .result == "failed" then "❌ fehlgeschlagen" + (if $n != "" then " (\($n))" else "" end)
        elif .result == "not-run" then "⏸ nicht gelaufen" + (if $n != "" then " (\($n))" else "" end)
        elif .result == "skipped" then "⏭ entfällt" + (if $n != "" then ": \($n)" else "" end)
        else (.result // "" | tostring) + (if $n != "" then " (\($n))" else "" end) end;
    def outcome_row: (.outcome // "") as $o
      | {step: .name, s: null,
         result: ({"success": "ok", "failure": "failed", "cancelled": "failed", "skipped": "not-run"} | .[$o] // "not-run"),
         note: (if $o == "cancelled" then "abgebrochen" elif $o == "" then "keine Zeiten" else null end)};
    def rows_of: if (.skip // "") != "" then [{step: .name, s: null, result: "skipped", note: .skip}]
      elif ((.rows // []) | length) > 0 then .rows
      else [outcome_row] end;
    def line: "| \(.step | cell) | \(.s | dur) | \(res | cell) |";
    def span: if (.start | type) == "number" and (.end | type) == "number" then .end - .start else null end;
    . as $parts
    | ([$parts[] | select(span != null)]) as $timed
    | (if ($timed | length) > 0 then ([$timed[].end] | max) - ([$timed[].start] | min) else null end) as $total
    | ([$parts[] | .java // empty] | first // "") as $java
    | "### Zeiten: \($title)\(if $java != "" then " (Java \($java))" else "" end)",
      "",
      "| Schritt | Dauer | Ergebnis |",
      "|---|---|---|",
      ($parts[] | . as $p | (rows_of | .[] | line),
        (if ($parts | length) > 1 and ($p | span) != null then "| *\($p.name | cell) gesamt* | *\($p | span | dur)* | |" else empty end)),
      "| **Gesamt** | **\($total | dur)** | |",
      "",
      (if $total == null then empty
       elif ($parts | length) > 1 then "Die Teile laufen gleichzeitig. Gesamt ist die Zeit vom Start des ersten bis zum Ende des letzten Teils; ein Teil enthält auch Checkout und Einrichtung der Werkzeuge."
       else "Gesamt enthält auch die Einrichtung der Werkzeuge." end),
      ""'
}

case "${1:-}" in
  start | row | part | export | render) c=$1; shift; "cmd_$c" "$@" 2>/dev/null || true ;;
  *) echo "timings.sh: unbekannter Befehl '${1:-}'" >&2 ;;
esac
exit 0
