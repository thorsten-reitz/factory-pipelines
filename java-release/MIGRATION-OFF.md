# Umstieg der OFF-Repositories auf die Release-Komponente

Plan je Repository, Stand der Quellen: `origin/main` von off-core, off-engine und off-catalogue am 2026-12-08. Umgesetzt ist davon nichts; jedes Repository stellt in einem eigenen Feature (Spec, Factory, PR) um. Voraussetzung: ein Release von factory-pipelines mit `java-release/` (nach dem Merge dieses PRs, z. B. v0.4.0).

## Reihenfolge

1. **off-catalogue:** kein Maven Central, also das kleinste Risiko; hat das einzige Gate (Lasttest) und prüft damit die Form mit zwei Stufen. Seine Skripte sind die jüngsten und enthalten schon die Korrekturen aus v0.1.0/v0.1.1.
2. **off-core:** nur Maven Central; prüft den neuen Weg (Artefakte aus der Build-Stufe, signiert erst nach der Freigabe) mit dem kleinsten Bundle.
3. **off-engine:** alles zusammen (Central mit sechs Modulen, Image für zwei Plattformen, lauffähiges JAR, eigene Datei im Release).

Für jedes Repository gilt derselbe Abschluss: PR mit dem Umbau (der Trockenlauf läuft im PR) → nach dem Merge ein **Probelauf** `vX.Y.Z-rc.1` auf `main` und freigeben → nächstes echtes Release wie gewohnt.

## Für alle drei gleich

- **Einmalig (Mensch):**
  - GitHub App der Organisation (`contents: write`, `pull-requests: write`), installiert für die drei Repositories; `RELEASE_APP_CLIENT_ID` und `RELEASE_APP_PRIVATE_KEY` als **Organisations-Secrets** für diese Repositories (nicht in der Umgebung `release`), in `release.yml` namentlich an die Veröffentlichung übergeben (`secrets: inherit` gibt über die Organisationsgrenze zu factory-pipelines nichts weiter). Danach startet die CI des Snapshot-PR von selbst; der Schritt „schließen und wieder öffnen“ fällt aus dem Runbook.
  - Tag-Regel je Repository prüfen: Ziel Tags, `refs/tags/v*`, „Restrict updates“ und „Restrict deletions“, **ohne Bypass** (off-catalogue hat `v0.1.0` mit einer Admin-Ausnahme verschoben). Der erste Job warnt, wenn sie fehlt oder eine Ausnahme hat.
  - Umgebung `release` bleibt, wie sie ist (Pflicht-Freigabe, nur Tags `v*`); bei off-core und off-engine liegen dort schon `GPG_PRIVATE_KEY`, `GPG_PASSPHRASE`, `MAVEN_CENTRAL_USERNAME`, `MAVEN_CENTRAL_TOKEN`.
- **Im Repository:**
  - `.github/workflows/release.yml` aus `templates/java-release.yml` (bzw. die zwei Stufen bei off-catalogue); die Pfade unter `pull_request` an das Projekt anpassen (`scripts/release/**` für die verbleibenden eigenen Skripte).
  - `.factory/release.json` (Entwürfe unten).
  - `scripts/release/prepare` aus `templates/java-release-prepare.sh`.
  - `scripts/release/` auf die projekteigenen Skripte kürzen; ihre Tests behalten, `release_lib.py` nur noch so weit, wie diese Skripte es brauchen, mit Annotationen auf **stderr** (off-core und off-engine schreiben sie heute auf stdout).
  - `docs/operations.md`, Runbook „Release“: auf `java-release/README.md` in factory-pipelines verweisen und nur noch Projektspezifisches nennen (was veröffentlicht wird, eigene Checks, Gate). Neu: Probelauf, „Re-run failed jobs“ nach der Freigabe, Snapshot-PR ohne Schließen und wieder Öffnen.
  - Spec des Release-Features (off-core PROJ-14, off-engine PROJ-16, off-catalogue PROJ-14) um die geänderten Akzeptanzkriterien ergänzen; Änderungen im Verhalten stehen je Repository unten.
- **Was sich für alle ändert:**
  - Signiert und hochgeladen wird in der Komponente: kein `maven-gpg-plugin`, kein `central-publishing-maven-plugin` mehr im Profil `release`. Central bekommt die Dateien aus der Build-Stufe; nach der Freigabe wird nur signiert, nicht neu gebaut.
  - Die Vorprüfung nach der Freigabe prüft Secrets, Schlüssel und Passphrase (Testsignatur), Central-Zugang, Registry und App, bevor etwas hinausgeht.
  - Release-Notizen: Abschnitt aus `CHANGELOG.md`, Koordinaten auf Central, Image mit Digest je Plattform, Scan, Prüfbefehle (`gh attestation verify`).
  - Ein Trockenlauf auf einem PR rechnet ohne `-SNAPSHOT` mit der POM-Version, wie heute.

## off-core

**Heute:** 16 Dateien unter `scripts/release/` (1.200 Zeilen gemeinsam mit off-engine), `release.yml` (333 Zeilen), `.github/scripts/check-reproducible`. Veröffentlicht `off-parent`, `off-core`, `off-conformance-adapter` (mit `-all`) auf Central; GitHub Release mit `off-conformance-adapter-X.Y.Z-all.jar` und `SHA256SUMS`; Provenienz für die JARs.

**`.factory/release.json`:**

```json
{
  "name": "off-core",
  "java": ["21", "25"],
  "checks": ["scripts/release/check-adapter-info \"$VERSION\""],
  "central": {
    "namespace": "org.open-fitness-framework",
    "modules": [
      { "artifactId": "off-parent", "packaging": "pom" },
      { "artifactId": "off-core" },
      { "artifactId": "off-conformance-adapter", "classifiers": ["all"] }
    ]
  },
  "jar": {
    "path": "off-conformance-adapter/target/off-conformance-adapter-{version}-all.jar",
    "asset": "off-conformance-adapter-{version}-all.jar"
  },
  "snapshot": { "message": "chore(PROJ-14): prepare the next development version {next}" }
}
```

**Schritte:**

1. `pom.xml`, Profil `release`: `maven-gpg-plugin` und `central-publishing-maven-plugin` samt Versions-Properties entfernen; `maven-source-plugin`, `maven-javadoc-plugin`, `cyclonedx-maven-plugin` und das Kopieren von `LICENSE` in die JARs bleiben. Prüfen, dass `./mvnw -B -Prelease -DskipTests deploy -DaltDeploymentRepository=s::file:///tmp/s` genau die drei Module mit sources, javadoc und SBOMs ablegt (lokal: `release.py stage`).
2. `scripts/release/check-adapter-info` aus dem Teil von `check-jars`, der `java -jar … info --out <Datei>` prüft (die allgemeine Probe der Komponente liest nur stdout). Bleibt mit seinem Test.
3. Entfernen: `build-bundle`, `changelog-section`, `check-bundle`, `check-jars`, `check-version`, `dry-run`, `import-signing-key`, `next-snapshot`, `prepare` (ersetzt durch die Vorlage), `resolve-mode`, `set-version`, `throwaway-gpg`, `upload-bundle`, die zugehörigen Tests; `.github/scripts/check-reproducible` (die Komponente vergleicht jede JAR beider Builds und verlangt die veröffentlichten).
4. `release.yml` aus der Vorlage; `pull_request.paths` wie heute plus `.factory/release.json`.
5. Runbook und PROJ-14-Spec anpassen. **Verhalten neu:** der Probelauf (rc-Tag) validiert das Bundle beim Central Portal und verwirft es; die Vorprüfung meldet ein Secret im Format `name:passwort`.

## off-engine

**Heute:** 20 Dateien unter `scripts/release/`, `release.yml` (595 Zeilen, Jobs prepare, checks, image, dry-run, publish, push-image, github-release, next-snapshot). Central mit sechs Modulen (`off-engine-e2e` per `excludeArtifacts` ausgeschlossen, `-tests.jar` aus dem Bundle gelöscht), Image `linux/amd64` + `linux/arm64`, GitHub Release mit `ofe-X.Y.Z.jar`, Python-Tarball und `SHA256SUMS`. Eigene Prüfungen: `check-report-version` (Version im signierten Report), `test-image` (Test-Umgebung, `/health`, E2E).

**`.factory/release.json`:**

```json
{
  "name": "off-engine",
  "java": ["21", "25"],
  "checks": ["scripts/release/check-report-version \"$VERSION\""],
  "central": {
    "namespace": "org.open-fitness-framework",
    "modules": [
      { "artifactId": "off-engine-parent", "packaging": "pom" },
      { "artifactId": "off-engine-spi" },
      { "artifactId": "off-engine-core" },
      { "artifactId": "off-engine-checks" },
      { "artifactId": "off-engine-server" },
      { "artifactId": "off-engine-cli", "classifiers": ["all"] }
    ],
    "exclude": ["*-tests.jar"]
  },
  "jar": {
    "path": "off-engine-cli/target/ofe.jar",
    "asset": "ofe-{version}.jar",
    "probe": { "args": ["version"], "expect": "^ofe {version} \\(" }
  },
  "image": {
    "name": "ghcr.io/open-fitness-framework/off-engine",
    "platforms": ["linux/amd64", "linux/arm64"],
    "test": "./mvnw -B -q -DskipTests install && scripts/release/test-image \"$IMAGE\" \"$VERSION\" \"$COMMIT\""
  },
  "assets": ["scripts/release/python-tarball \"$VERSION\" \"$ASSETS\""],
  "snapshot": { "message": "chore(PROJ-16): prepare the next development version {next}" }
}
```

**Schritte:**

1. `pom.xml`, Profil `release`: `maven-gpg-plugin` und `central-publishing-maven-plugin` entfernen (damit auch `excludeArtifacts` und `skipUpload`). `off-engine-e2e/pom.xml`: `<maven.deploy.skip>true</maven.deploy.skip>`. Die Test-JARs von core und checks bleiben im Build (die E2E-Tests brauchen sie) und fallen über `central.exclude` aus dem Bundle.
2. Bleiben mit ihren Tests: `check-report-version`, `python-tarball`, `test-image`. `release_lib.py` auf das kürzen, was diese drei brauchen; `fail()`/`warn()` schreiben die Annotation auf **stderr**.
3. Entfernen: `build-bundle`, `changelog-section`, `check-bundle`, `check-jars`, `check-reproducible`, `check-version`, `dry-run`, `import-signing-key`, `next-snapshot`, `prepare`, `release-notes`, `resolve-mode`, `set-version`, `throwaway-gpg`, `upload-bundle` und ihre Tests.
4. `release.yml` aus der Vorlage; `pull_request.paths` wie heute plus `.factory/release.json`.
5. **Verhalten neu:** das GitHub Release enthält zusätzlich je Plattform die SBOM des Images (`off-engine-X.Y.Z-image-amd64.spdx.json`, `…-arm64…`), und das Image bekommt je Plattform eine SBOM-Attestierung (heute nur Provenienz). `X.Y` zieht nur nach, wenn kein höherer Patch der Linie veröffentlicht ist (heute immer). Der Lauf prüft vor dem Build, dass Version und Image-Tag noch frei sind.

## off-catalogue

**Heute:** 17 Dateien unter `scripts/release/` mit eigenem Registry-Client (`registry`, `registry_lib.py`), `check-environment`, `image-sbom`; `release.yml` (529 Zeilen) mit dem Gate `performance.yml` (Lasttest mit 1 Mio. Reports und genau dem getesteten Image) vor der Freigabe, in Releases und manuellen Trockenläufen, nicht in PRs. Veröffentlicht Image `linux/amd64` mit `X.Y.Z` und `X.Y`, GitHub Release mit `ofc-X.Y.Z.jar`, `ofc-X.Y.Z.cdx.json`, Image-SBOM und `SHA256SUMS`, Attestierungen für Image und JAR.

**`.factory/release.json`:**

```json
{
  "name": "off-catalogue",
  "java": ["21", "25"],
  "build": {
    "reproducible": "./mvnw -B -q -DskipTests -Djacoco.skip=true package"
  },
  "jars": [
    "off-catalogue-core/target/off-catalogue-core-{version}.jar",
    "off-catalogue-server/target/off-catalogue-server-{version}.jar",
    "off-catalogue-e2e/target/off-catalogue-e2e-{version}.jar"
  ],
  "jar": {
    "path": "off-catalogue-server/target/ofc.jar",
    "asset": "ofc-{version}.jar",
    "probe": { "args": ["version"], "expect": "^ofc {version}( \\(|,)" },
    "sbom": {
      "command": "./mvnw -B -q -pl off-catalogue-server -am org.cyclonedx:cyclonedx-maven-plugin:makeBom",
      "path": "off-catalogue-server/target/ofc-sbom.json"
    }
  },
  "image": {
    "name": "ghcr.io/open-fitness-framework/off-catalogue",
    "test": "./mvnw -B -q -DskipTests install && scripts/release/test-image \"$IMAGE\" \"$VERSION\" \"$COMMIT\""
  }
}
```

Die Reproduzierbarkeit baut alle Module (heute nur `off-catalogue-server` mit Abhängigkeiten): die Komponente verlangt im zweiten Build `ofc.jar` und jede JAR aus `jars`, also auch das E2E-JAR. Wer den zweiten Build kürzer halten will, nimmt `-pl off-catalogue-server -am` und das E2E-JAR aus `jars`.

**`release.yml` mit zwei Stufen und dem Gate dazwischen:**

```yaml
jobs:
  build:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-build.yml@v0.4.0
    permissions: { contents: read, id-token: write, actions: read, packages: read }
    with:
      dry-run: ${{ github.event_name == 'workflow_dispatch' && format('{0}', inputs.dry-run) || '' }}
      version: ${{ inputs.version }}
  performance:
    needs: build
    # Releases, Probeläufe und manuelle Trockenläufe; nie in PRs (PROJ-14 AC-14)
    if: github.event_name != 'pull_request'
    uses: ./.github/workflows/performance.yml
    with:
      image-artifact: ${{ needs.build.outputs.image-artifact }}
      digest: ${{ needs.build.outputs.digest }}
  publish:
    needs: [build, performance]
    if: needs.build.outputs.mode != 'dry-run'
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-publish.yml@v0.4.0
    permissions: { contents: write, packages: write, attestations: write, id-token: write, pull-requests: write }
    with:
      build: ${{ needs.build.outputs.result }}
    # namentlich: `secrets: inherit` erreicht nur Workflows derselben Organisation oder Enterprise
    secrets:
      RELEASE_APP_CLIENT_ID: ${{ secrets.RELEASE_APP_CLIENT_ID }}
      RELEASE_APP_PRIVATE_KEY: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}
```

**Schritte:**

1. `performance.yml`: das Archiv heißt jetzt `image-oci.tar` mit der Referenz `image` (statt `off-catalogue-oci.tar:off-catalogue`); die Datei `digest` bleibt. Eine Zeile im Schritt „Load the tested image by its digest“.
2. Bleibt mit seinem Test: `test-image` (Labels title, description, licenses, `ofc version` im Image, Test-Umgebung, `/health`, E2E). Die Labels `version`, `revision`, `source` prüft zusätzlich die Komponente.
3. Entfernen: `changelog-section`, `check-environment`, `check-jars`, `check-reproducible`, `check-version`, `dry-run`, `image-sbom`, `next-snapshot`, `prepare`, `registry`, `registry_lib.py`, `release-notes`, `resolve-mode`, `set-version`, `release_lib.py` (soweit `test-image` es nicht braucht; es ist ein Bash-Skript) und die Tests dazu.
4. Runbook: der Abschnitt „Recovery when the GitHub Release fails after the push“ wird kürzer (jeder Schritt erkennt Veröffentlichtes; ein Entwurf wird ersetzt statt von Hand gelöscht). „Make the package public“ bleibt.
5. **Verhalten neu:** Registry-Zugriffe über skopeo; ein Lesefehler bricht ab, GHCR-„denied“ gilt nur nach einem 404 der Paket-API als „nicht veröffentlicht“. Die Image-SBOM heißt weiter `off-catalogue-X.Y.Z-image.spdx.json` (eine Plattform). Der Snapshot-PR heißt `release/next-snapshot-X.Y.Z` wie heute.

## off-evaluator

Kein Umstieg, sondern der erste Nutzer von Anfang an (Briefing 3.8): Release-Feature mit der Vorlage, `image.platforms` `linux/amd64` und `linux/arm64`, `jar` mit Probe, kein `central`, bis andere Werkzeuge die OVA einbetten. Vor dem ersten Release ein Probelauf `v0.1.0-rc.1`.
