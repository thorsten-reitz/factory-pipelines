# Release-Komponente für Java-Projekte

Ein Release eines Maven-Projekts mit einem Tag, einer Freigabe und ohne kopierte Skripte im Projekt. Die Komponente veröffentlicht, was das Projekt in `.factory/release.json` einschaltet:

- **Maven Central:** Bundle mit genau den genannten Modulen, signiert mit dem Signier-Unterschlüssel des Projekts, hochgeladen zum Central Portal;
- **Container-Image:** einmal gebaut, getestet, gescannt und per Digest veröffentlicht, Tags `X.Y.Z` und `X.Y`, nie `latest`, eine oder zwei Plattformen;
- **lauffähiges JAR:** mit SBOM und Attestierung im GitHub Release;
- **GitHub Release:** Abschnitt aus `CHANGELOG.md`, Image mit Digest, Scan-Ergebnis, `SHA256SUMS`, Prüfbefehle;
- **Pull Request auf die nächste SNAPSHOT-Version**, so geöffnet, dass seine CI startet.

Entstanden aus den Release-Abläufen von off-core, off-engine und off-catalogue (Stand 2026-12-08). Was dort beim ersten Release schiefging, ist hier eingebaut (Abschnitt [Lehren](#lehren-aus-den-ersten-releases)).

## Ablauf

```
Tag vX.Y.Z auf main
  │
  ├─ Stufe 1: java-release-build.yml (ohne Secrets, ohne Schreibrechte außer Artefakten)
  │    Modus und Tag   Tag-Form, Commit auf main, Version noch nirgends veröffentlicht
  │                    (GitHub Release, Image-Tag, Maven Central), Umgebung "release" mit Pflicht-Freigabe
  │    Checks          je JDK aus "java": Versionen in POMs und JARs, kein SNAPSHOT, CHANGELOG-Abschnitt,
  │                    build.verify, Probe des lauffähigen JARs, eigene "checks";
  │                    auf der ersten JDK: Reproduzierbarkeit, Central-Artefakte ablegen und prüfen,
  │                    Bundle mit Wegwerf-Schlüssel signieren und prüfen, Dateien des GitHub Release
  │    Image           Build in eine Registry nur für den Job, Labels, image.test, Trivy, Export als OCI-Archiv
  │
  ├─ (eigene Gates des Projekts, z. B. ein Lasttest mit genau diesem Image)
  │
  └─ Stufe 2: java-release-publish.yml (Umgebung "release": wartet auf Freigabe)
       Vorprüfung      Tag, Secrets, Schlüssel und Passphrase, Central-Zugang, Registry, GitHub App
       Central         dieselben Dateien signieren, Bundle prüfen, hochladen, warten bis PUBLISHED
       Image           das getestete Archiv per Digest pushen, Digest zurücklesen, X.Y nachziehen
       Attestierungen  Provenienz und SBOM für Image, JARs und Dateien
       GitHub Release  Notizen und Dateien; dann
       Snapshot-PR     alle POMs auf X.Y.(Z+1)-SNAPSHOT, leerer Abschnitt Unreleased
```

Die Stufen tauschen sich über die Ausgabe `result` (JSON) und Workflow-Artefakte desselben Laufs aus. Nichts wird nach der Freigabe neu gebaut: Central bekommt die Dateien aus der Build-Stufe, das Image ist das getestete Archiv.

| Auslöser | Modus | Was passiert |
|---|---|---|
| Tag `vX.Y.Z` | Release | alles oben |
| Tag `vX.Y.Z-rc.N` | Probelauf | derselbe Weg mit Version `X.Y.Z-rc.N`: Image nur nach `image.rehearsal`, Central validiert das Bundle (`USER_MANAGED`) und die Komponente verwirft es, GitHub Release als Vorabversion, Snapshot-Änderung berechnet, nicht gepusht |
| Pull Request, „Run workflow“ | Trockenlauf | Stufe 1 ohne die Prüfungen, die nur ein Tag braucht; Version aus dem POM ohne `-SNAPSHOT` (oder Eingabe `version`); Artefakte 14 Tage, Vorschau der Notizen in der Zusammenfassung |
| anderer Tag | – | bricht im ersten Job ab, bevor etwas gebaut ist |

## Einbinden

1. `.github/workflows/release.yml` aus [`templates/java-release.yml`](../templates/java-release.yml).
2. `.factory/release.json` nach [`templates/release.example.json`](../templates/release.example.json), Schema [`schema/release.schema.json`](../schema/release.schema.json).
3. `scripts/release/prepare` aus [`templates/java-release-prepare.sh`](../templates/java-release-prepare.sh) (lokal, siehe [Release](#release)).
4. POM: ein Profil `release` mit `maven-source-plugin`, `maven-javadoc-plugin` und (bei `central.sbom`) `cyclonedx-maven-plugin` (`makeBom`, `outputFormat` `all`, `outputName` `${project.artifactId}-${project.version}-cyclonedx`). **Kein** `maven-gpg-plugin` und **kein** `central-publishing-maven-plugin`: signiert und hochgeladen wird in der Komponente. `project.build.outputTimestamp` im Wurzel-POM. Module, die nicht veröffentlicht werden (E2E-Tests), mit `<maven.deploy.skip>true</maven.deploy.skip>` oder `central.exclude`. Abhängigkeiten auf Module desselben Projekts mit `${project.version}`.
5. Einmalig einrichten (nächster Abschnitt), dann ein Probelauf.

Der Workflow-Aufruf braucht diese Rechte (verschachtelte Workflows können nur weniger, nie mehr):

```yaml
permissions: { contents: write, packages: write, attestations: write, id-token: write, pull-requests: write, actions: read }
```

Die Secrets der GitHub App übergibt der Aufruf **namentlich**, nicht mit `secrets: inherit`: inherit erreicht nur Workflows derselben Organisation oder Enterprise, und factory-pipelines liegt unter einem anderen Konto. Mit inherit kämen sie leer an, und der Snapshot-PR würde mit dem `GITHUB_TOKEN` geöffnet, nur mit einer Warnung. Die Secrets der Umgebung `release` (`GPG_*`, `MAVEN_CENTRAL_*`) liest der Veröffentlichungs-Job dort selbst; sie werden nicht übergeben.

```yaml
secrets:
  RELEASE_APP_CLIENT_ID: ${{ secrets.RELEASE_APP_CLIENT_ID }}
  RELEASE_APP_PRIVATE_KEY: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}
```

### Einmalig im Repository

| Was | Wo | Wofür |
|---|---|---|
| Umgebung `release` mit Pflicht-Freigabe (Maintainer), „Deployment branches and tags“: nur Tags `v*` | Settings → Environments | Freigabe vor dem Veröffentlichen. Fehlt sie oder hat sie keine Pflicht-Freigabe, bricht der Lauf vor dem Build ab: GitHub würde sie sonst beim ersten Gebrauch ohne Schutz anlegen |
| Tag-Regel: Ziel Tags, `refs/tags/v*`, „Restrict updates“ und „Restrict deletions“, **ohne Bypass** | Settings → Rules → Rulesets | Tags werden nie verschoben (Warnung im ersten Job, wenn sie fehlt) |
| Secrets in der Umgebung `release`: `GPG_PRIVATE_KEY` (nur der Signier-Unterschlüssel: `gpg --armor --export-secret-subkeys <id>!`), `GPG_PASSPHRASE`, `MAVEN_CENTRAL_USERNAME` und `MAVEN_CENTRAL_TOKEN` (Name und Passwort eines Benutzertokens des Central Portal, **zwei** Secrets) | Settings → Environments → release | nur mit `central` |
| GitHub App mit `contents: write` und `pull-requests: write`, installiert für die Repositories; Secrets `RELEASE_APP_CLIENT_ID` und `RELEASE_APP_PRIVATE_KEY` als **Repository- oder Organisations-Secrets** (nicht in der Umgebung: der Snapshot-Job läuft ohne sie), im Aufruf namentlich übergeben (oben) | Organisation → Settings → Developer settings → GitHub Apps | Der Snapshot-PR wird mit ihrem Token geöffnet, seine CI startet. Ohne App öffnet ihn das `GITHUB_TOKEN`, und „Allow GitHub Actions to create and approve pull requests“ muss an sein. Dann starten seine Checks erst, wenn jemand den Branch unter eigenem Konto neu pusht (der PR nennt die Befehle). Schließen und wieder Öffnen reicht nicht: Es startet nur `pull_request`-Workflows, Pflicht-Checks, die nur auf `push` laufen (z. B. ein Secret-Scan), bleiben aus |
| Paket öffentlich machen (nach dem ersten Release) | Organisation → Packages → Package settings | GHCR legt neue Pakete privat an |

## Konfiguration

Vollständig im Schema; die wichtigsten Felder:

| Feld | Standard | Bedeutung |
|---|---|---|
| `name` | – | Name in Titeln, Notizen und Dateinamen der Image-SBOMs |
| `java` | `["21"]` | JDKs der Checks; die erste baut Bundle, Dateien und testet das Image |
| `build.verify` | `./mvnw -B verify` | Build mit allen Tests, auf jeder JDK |
| `build.reproducible` | `./mvnw -B -q -DskipTests package` | zweiter Build in einer Kopie; jede JAR unter `*/target/` muss bytegleich sein. Leer: keine Prüfung |
| `checks` | `[]` | eigene Prüfungen (bash) nach dem Build, auf jeder JDK; Umgebung `VERSION`, `COMMIT`, `MODE` |
| `jars` | `[]` | weitere JARs mit `Implementation-Version` = Version (`{version}` wird ersetzt); die Module aus `central` und das lauffähige JAR prüft die Komponente selbst |
| `central.namespace`, `central.modules` | – | genau diese Module im Bundle: `artifactId`, `packaging` (`jar`/`pom`), `path`, weitere `classifiers` außer sources und javadoc |
| `central.sbom`, `central.licenseInJars` | `true` | CycloneDX-SBOM je Modul (verglichen mit `dependency:list`), `META-INF/LICENSE` in jedem JAR |
| `central.exclude` | `[]` | Dateien, die der Build ablegt, die aber nicht ins Bundle gehören, z. B. `*-tests.jar` |
| `central.stage` | `./mvnw … -Prelease -DskipTests -DskipITs -Djacoco.skip=true deploy dependency:list … -DaltDeploymentRepository=release-staging::file://$STAGING` | legt die Artefakte ohne Signatur ab; Tests, Integrationstests (Failsafe) und Abdeckungsprüfung liefen schon in den Checks |
| `jar.path`, `jar.asset` | – | lauffähiges JAR und sein Dateiname im Release, z. B. `ofe-{version}.jar` |
| `jar.probe` | – | `java -jar <JAR> <args>` muss mit 0 enden, die erste Zeile auf `expect` passen (`{version}` wird ersetzt) |
| `jar.sbom` | – | SBOM des JARs: optional ein Befehl, der sie schreibt, und ihr Pfad; im Release als `<asset>.cdx.json` |
| `image.name`, `image.rehearsal` | `rehearsal`: `name` + `-rehearsal` | Ziel des Release bzw. des Probelaufs |
| `image.platforms` | `["linux/amd64"]` | `linux/amd64` und/oder `linux/arm64` |
| `image.test` | – | Test des gebauten Images (bash; `IMAGE` mit Digest, `VERSION`, `COMMIT`), z. B. Test-Umgebung und E2E |
| `image.scan`, `image.minorTag` | `true` | Trivy (kritisch mit Fix stoppt), Tag `X.Y` |
| `assets` | `[]` | Befehle, die weitere Dateien für das Release nach `$ASSETS` schreiben |
| `environment` | `release` | GitHub-Umgebung mit Pflicht-Freigabe |
| `snapshot.message` | `chore(release): prepare the next development version {next}` | Commit und Titel des Snapshot-PR |

Das Dockerfile bekommt `GIT_COMMIT` und `APP_VERSION`; die Labels `org.opencontainers.image.version`, `revision` und `source` setzt und prüft die Komponente.

## Release

1. **Vorbereiten (PR):** auf einem Branch `scripts/release/prepare X.Y.Z`. Aus `## [Unreleased]` wird `## [X.Y.Z] - <Datum>` (oder ein vorhandener Abschnitt `[X.Y.Z]` bekommt das Datum), alle POMs bekommen `X.Y.Z` und `project.build.outputTimestamp` das Datum. Bricht ohne Änderung ab, wenn es nichts zu veröffentlichen gibt. PR öffnen; der Trockenlauf läuft im PR; mergen.
2. **Taggen:** `git tag vX.Y.Z <Merge-Commit> && git push origin vX.Y.Z`.
3. **Freigeben:** Actions → der Lauf → „Review deployments“ → `release`.
4. **Snapshot-PR mergen,** sobald seine Checks grün sind.

**Probelauf vor dem ersten Release** (und nach größeren Änderungen am Release): `git tag vX.Y.Z-rc.1 <Commit auf main> && git push origin vX.Y.Z-rc.1`, freigeben. Er prüft alles, was sonst erst beim echten Release auffiele: Umgebung und Secrets, Signierschlüssel beim Central Portal (Validierung), Push-Rechte und Paketanlage in GHCR, Attestierungen, das Anlegen des GitHub Release, die GitHub App. Das Image liegt danach unter `image.rehearsal`, das GitHub Release ist eine Vorabversion; beide sind als Probelauf gekennzeichnet und dürfen bleiben.

**Wenn etwas scheitert:**

- **vor der Freigabe** (Checks, Image, Gates): nichts ist veröffentlicht. Auf `main` beheben, die nächste Patch-Version vorbereiten und taggen.
- **nach der Freigabe:** „Re-run failed jobs“ im selben Lauf (solange die Artefakte leben, 7 Tage) und wieder freigeben. Jeder Schritt erkennt, was schon veröffentlicht ist: Central (`published`), Image (Tag mit getestetem Digest: übersprungen; mit anderem Digest: Abbruch), GitHub Release (vorhanden: übersprungen; Entwurf eines abgebrochenen Versuchs: ersetzt). Nicht „Re-run all jobs“: das baut ein neues Image mit anderem Digest, und der erste Job stoppt, weil die Version schon (teilweise) veröffentlicht ist.
- **Artefakte abgelaufen oder der Fehler steckt in der Komponente:** nächste Patch-Version. **Fix forward:** Tags werden nie verschoben oder gelöscht, Images nie von Hand gepusht. Die Komponente legt selbst keine Tags an und prüft, dass der Tag noch auf den gebauten Commit zeigt.

## Eigene Gates

Projekte mit einem Gate zwischen Build und Freigabe rufen die beiden Stufen selbst auf:

```yaml
jobs:
  build:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-build.yml@v0.5.0
    permissions: { contents: read, id-token: write, actions: read, packages: read }
    with:
      dry-run: ${{ github.event_name == 'workflow_dispatch' && format('{0}', inputs.dry-run) || '' }}
      version: ${{ inputs.version }}
  performance:
    needs: build
    # Releases, Probeläufe und manuelle Trockenläufe, nicht in Pull Requests
    if: github.event_name != 'pull_request'
    uses: ./.github/workflows/performance.yml
    with:
      image-artifact: ${{ needs.build.outputs.image-artifact }}
      digest: ${{ needs.build.outputs.digest }}
  publish:
    needs: [build, performance]
    if: needs.build.outputs.mode != 'dry-run'
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release-publish.yml@v0.5.0
    permissions: { contents: write, packages: write, attestations: write, id-token: write, pull-requests: write }
    with:
      build: ${{ needs.build.outputs.result }}
    secrets:
      RELEASE_APP_CLIENT_ID: ${{ secrets.RELEASE_APP_CLIENT_ID }}
      RELEASE_APP_PRIVATE_KEY: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}
```

Beide Stufen mit derselben Version aufrufen; die Veröffentlichung prüft das. Das Image-Artefakt enthält `image-oci.tar` (Referenz `image`, alle Plattformen, Digests erhalten), `digest`, `platforms.json` und die SBOMs. Laden in eine Registry: `skopeo copy --all --preserve-digests oci-archive:image-oci.tar:image docker://localhost:5000/app@<digest>`.

## Lehren aus den ersten Releases

| Was passierte | Wie die Komponente es verhindert |
|---|---|
| off-catalogue v0.1.0: eine `::warning::` landete in `action=$(…)`, der Runner lehnte die Ausgabe ab | Ergebnisse nur über `$GITHUB_OUTPUT`, Meldungen und Annotationen nur auf stderr; kein Workflow-Schritt fängt stdout auf. Die Tests laufen mit `GITHUB_ACTIONS=true` und prüfen, dass stdout leer bleibt |
| off-catalogue v0.1.0: der eigene Registry-Client suchte `WWW-Authenticate` mit großen Buchstaben, GHCR schickt `www-authenticate`; jeder Lesezugriff endete in 401 | Registry über skopeo. Der eigene HTTP-Client (GitHub, Central) gibt Header-Namen klein zurück. Die Fakes der Tests schicken Header klein, echtes skopeo läuft im Selbsttest gegen eine Fake-Registry mit klein geschriebenen Headern |
| Ein Lesefehler galt als „nicht veröffentlicht“ | Nur ein echtes 404 (skopeo Exit 2, `manifest unknown`/`name unknown`) heißt „nicht veröffentlicht“; bei GHCR-„denied“ entscheidet die Paket-API (nur 404 bei Organisation und Nutzer). Alles andere bricht ab, nach drei Versuchen |
| off-engine: Secret im Format `name:passwort` | Vorprüfung direkt nach der Freigabe: Format der Secrets, Anmeldung am Portal, Schlüssel importieren und mit der Passphrase eine Testsignatur, Registry lesbar, GitHub App. Alle Probleme auf einmal, bevor etwas hinausgeht |
| Umgebung und Zugänge fielen erst beim ersten echten Tag auf | Probelauf auf `vX.Y.Z-rc.N` mit eigenem Image-Namen; Umgebung schon im ersten Job geprüft |
| Snapshot-PR ohne CI | GitHub App; sonst Hinweis in PR, Zusammenfassung und Annotation |
| off-core 0.2.0: Snapshot-PR ohne App, nach Schließen und wieder Öffnen lief der Pflicht-Check für Secrets trotzdem nicht (nur `push`-Trigger); Merge nur per Bypass | PR und Warnung empfehlen, den Branch unter eigenem Konto neu zu pushen, statt ihn zu schließen und wieder zu öffnen; der eigentliche Weg bleibt die App |
| off-core 0.2.0: `gh attestation verify --repo …` aus den Release-Notes schlug fehl | Die Notes nennen zusätzlich `--signer-repo` mit dem Repository von factory-pipelines: Der Release-Workflow dort signiert die Attestierungen, nicht das Projekt |
| off-deploy 0.1.0: der Hinweis der Release-Notes zum Prüfen der Image-SBOM schlug mit dem Tag fehl (404) | Die Notes nennen je attestierter SBOM den ganzen Befehl. Die SBOM des Images hängt am Digest der Plattform, nicht am Tag; ohne attestierte SBOM fehlt der Abschnitt |
| off-core 0.2.0: das Ablegen für Central ließ die Integrationstests laufen, danach scheiterte `jacoco:check` an Teildaten | `central.stage` überspringt standardmäßig auch ITs und JaCoCo (`-DskipITs -Djacoco.skip=true`); Tests und Abdeckung liefen in den Checks |
| Tag-Regel mit Bypass vor einer strengen Regel: die Prüfung warnte je nach Reihenfolge der API, Muster wie `refs/tags/*` zählten nicht | Alle Regelsätze werden zusammen ausgewertet, mit Mustern (`*`, `**`) und `exclude`, gegen den Tag selbst |
| Migration der OFF-Repos: die Vorlage übergab die Secrets mit `secrets: inherit`; über die Grenze von Organisation oder Enterprise gibt inherit nichts weiter, die App-Secrets kamen leer an | Vorlage, Wrapper und Doku übergeben die App-Secrets namentlich; die Warnung ohne App nennt das |
| off-catalogue v0.1.0: Tag mit Admin-Ausnahme verschoben | Fix forward im Runbook; Warnung ohne Tag-Regel oder mit Bypass; Tag muss beim Veröffentlichen noch auf den gebauten Commit zeigen |
| Bundle nach der Freigabe neu gebaut | Central bekommt die Dateien der Build-Stufe; nach der Freigabe wird nur signiert |

## Skripte und Tests

`java-release/release.py <Befehl>` (nur Python-Standardbibliothek, Python ≥ 3.10): ein Befehl je Schritt der Workflows, `--help` listet sie. Lokal nützlich: `prepare-version`, `set-version`, `check-version`, `check-jars`, `reproducible`, `stage`, `bundle --throwaway`.

Tests: `python3 -m unittest discover -s java-release/tests -t java-release/tests`. Im Selbsttest mit `REQUIRE_TOOLS=1` (skopeo, gpg, javac sind Pflicht), dazu `test_e2e_publish.py` mit echter Registry und buildx (`E2E_REGISTRY`) und `java-release.yml` im Trockenlauf mit [`examples/java-release`](../examples/java-release).

**Nicht im Selbsttest, erst im Probelauf des ersten Projekts geprüft:** die Stufe 2 als Workflow (Umgebung mit Freigabe), das echte Central Portal, GHCR (Paketanlage, Rechte, Attestierungen in der Registry), die GitHub App, und dass `./` im Wrapper auf factory-pipelines zeigt, wenn ein anderes Repository ihn aufruft.

## Grenzen

- Maven mit Wrapper; Gradle nicht.
- Projekt im Wurzelverzeichnis oder in `working_directory`; ein Release pro Repository.
- Plattformen `linux/amd64` und `linux/arm64`.
- Texte, die ins Projekt gehen (Release-Notizen, Snapshot-PR), sind Englisch.
