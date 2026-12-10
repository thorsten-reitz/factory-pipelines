# factory-pipelines

Wiederverwendbare CI/CD-Workflows, Host-Skripte und Vorlagen für Projekte der [Software Factory](https://github.com/thorsten-reitz/software-factory). Umsetzung der Betriebskonventionen aus [`docs/proposals/betriebskonventionen.md`](https://github.com/thorsten-reitz/software-factory/blob/main/docs/proposals/betriebskonventionen.md).

> **Version 0.3:** Stufen **compose** (Docker Compose + Caddy auf einer VM), **kamal** (dasselbe ohne Unterbrechung beim Deploy, über kamal-proxy) und **k3s** (Helm-Chart, ausgerollt von Argo CD über den Branch `factory-deploy`).

## Was ein Projekt davon hat

Im Projekt liegen nur ein kurzer Aufruf und eine Konfigurationsdatei:

```yaml
# .github/workflows/delivery.yml   (Vorlage: templates/delivery.yml)
jobs:
  delivery:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/delivery.yml@v0.5.0
    with:
      config: .factory/delivery.json
```

Die Vorlage setzt dazu `permissions` (darunter `actions: read`, siehe [Was übersprungen wird](#was-übersprungen-wird)) und `concurrency`: Ein neuer Push auf einen PR bricht dessen laufende Prüfung ab, Läufe auf `main` und manuelle Aktionen laufen immer zu Ende.

Damit läuft bei jedem PR und jedem Push auf `main`:

1. **Konfiguration:** `.factory/delivery.json` wird gegen [`schema/delivery.schema.json`](schema/delivery.schema.json) geprüft. Ein Tippfehler bricht sofort mit klarer Meldung ab.
2. **Checks:** `install` und alle `checks` aus `.factory/setup.json`, dieselben, die `factory-verify` in der Factory ausführt.
3. **Image und Test-Umgebung,** gleichzeitig mit den Checks: Image bauen, mit Wegwerf-Diensten aus `deploy/compose.test.yml` starten, `/livez` und `/readyz` prüfen, den Befehl `e2e` aus `.factory/setup.json` gegen die laufende App ausführen. Optional Sicherheits-Scan. Ein Lauf dauert so etwa so lange wie der längere der beiden Teile, nicht wie beide zusammen.
4. **staging** (Push auf `main`, `autoDeploy`): das Image wird nach GHCR gepusht und mit seinem Digest auf den Host gebracht.
5. **production:** derselbe Digest, nach Freigabe an der GitHub-Umgebung `production`.

Von Hand (Actions → delivery → Run workflow): `deploy`, `rollback` oder `restore` für staging oder production.

**Zeiten in der Zusammenfassung.** Auf der Seite des Laufs (Summary) steht eine Tabelle „Zeiten: Checks, Image, Test-Umgebung" mit Dauer und Ergebnis je Schritt: Install, jeder Check aus `.factory/setup.json` mit seinem Namen, Image bauen, Sicherheits-Scan, Test-Umgebung, E2E (mit `install`), Push; dazu die Zeit je Teil und als Gesamt die Zeit vom Start des ersten bis zum Ende des letzten Teils. Ein roter Schritt ist markiert, was danach im selben Teil nicht mehr lief, steht als „nicht gelaufen" darin. Ausgelassene Arbeit steht mit Grund darin (nur Doku mit den Mustern, schon geprüft mit Fingerabdruck und Lauf). Jede weitere JDK-Version (`java_versions`) bekommt ihre eigene Tabelle, ebenso jeder Job von [`checks.yml`](#bibliotheken-nur-checks). Ein Fehler beim Schreiben der Tabelle ändert das Ergebnis eines Laufs nie.

Jeder Job hat ein Zeitlimit statt der 360 Minuten von GitHub: Konfiguration 10 Minuten, Checks sowie Image und Test-Umgebung je 60 (Eingabe `ci_timeout_minutes`), Gesamtergebnis 10, Deploy 45, Rollback und Restore 60.

## Was übersprungen wird

Der Job „Checks, Image, Test-Umgebung" läuft bei jedem PR und jedem Push und meldet Erfolg, auch wenn Arbeit entfällt. So taugt er als Pflicht-Check: Ein Pfadfilter im Workflow (`paths-ignore`) ließe ihn bei reinen Doku-Änderungen ausstehen, und der PR wäre blockiert.

Was entfällt, entscheidet der Job „Konfiguration" einmal, bevor die beiden Teile „Checks" und „Image, Test-Umgebung, E2E" gleichzeitig starten; die Entscheidung gilt für beide. Entfällt ein Teil, wird sein Job übersprungen. „Checks, Image, Test-Umgebung" läuft danach immer, auch wenn ein Teil rot oder abgebrochen ist, und prüft die Ergebnisse selbst: Er ist nur grün, wenn jeder Teil, der laufen musste, grün ist. Ein übersprungener Job zählt bei GitHub als Erfolg, auch als Pflicht-Check ([GitHub-Doku](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-jobs-with-conditions)); deshalb trägt nur dieser Job den Namen des Pflicht-Checks, und er prüft auch, dass kein Teil übersprungen wurde, der hätte laufen müssen. Bei docs-only und verified sind beide Teile übersprungen, und er meldet nach etwa einer Minute Erfolg.

| Fall | Erkannt an | Entfällt |
|---|---|---|
| **Nur Dokumentation** (`docs-only`) | Alle geänderten Dateien passen auf die Doku-Muster. Verglichen wird im PR mit dem Basis-Commit, beim Push mit dem Stand davor | Checks, Image, Test-Umgebung, E2E. Auf `main` auch Push und Deploy: Am Code hat sich nichts geändert |
| **Schon geprüft** (`verified`) | Ein früherer, vollständig grüner Lauf hat denselben Code-Stand geprüft (Fingerabdruck, siehe unten) | Checks, Test-Umgebung, E2E. Soll deployt werden, wird das Image gebaut, gescannt und gepusht |

**Doku-Muster** stehen in `.factory/setup.json` unter `docs`. Ohne Angabe gilt `docs/**`, `features/**` und `*.md`:

```json
"docs": {
  "paths": ["docs/**", "features/**", "*.md"],
  "except": ["docs/operations.md"]
}
```

- Syntax wie bei `paths` in GitHub Actions, relativ zum Projektordner: `*` passt innerhalb eines Ordners, `**` auch über Ordner hinweg, `?` auf ein Zeichen, ein `/` am Ende steht für den ganzen Ordner. `*.md` meint also nur Markdown im Projektordner selbst, nicht `src/README.md`.
- `paths` ersetzt die Standardmuster. `"paths": []` schaltet docs-only ab, und der Fingerabdruck umfasst dann alle Dateien.
- `except` nennt Dateien, die auf `paths` passen, aber vom Build oder von Tests gelesen werden. Sie zählen als Code, z. B. ein Ereigniskatalog in `docs/operations.md`, den ein Test mit dem Code abgleicht.
- Umbenennungen zählen mit altem und neuem Pfad (`git diff --no-renames`): `src/A.java` → `docs/A.java` ist eine Code-Änderung.
- Dateien außerhalb des Projektordners (`working_directory`) zählen immer als Code.

**Im Zweifel läuft alles:** kein Vergleichsstand (erster Push eines Branches, manueller Start), Vergleichsstand nicht abrufbar, keine geänderte Datei, `docs` in falscher Form, ausgecheckt ist ein anderer als der geprüfte Commit oder ein vorheriger Schritt hat Dateien geändert, Nachweise nicht lesbar.

**Fingerabdruck und Nachweis.** Der Fingerabdruck ist ein SHA-256 über alle Dateien des Commits (Pfad, Modus, Inhalt) außer den Doku-Pfaden, dazu Projektordner, Doku-Muster, die Version von factory-pipelines und der Pfad der `delivery.json`. Sind beide Teile grün (Checks, Image, Test-Umgebung, E2E), lädt „Checks, Image, Test-Umgebung" ein winziges Artefakt `verified-<fingerprint>-delivery-ci` hoch, aufbewahrt 7 Tage. Vor beiden Teilen sucht der nächste Lauf über die Actions-API nach diesem Namen. So entfallen die Checks

- beim Push auf `main` nach einem Rebase-Merge: Der Baum ist derselbe wie im geprüften PR;
- in einem PR, der auf reine Doku-Commits in `main` umzieht, z. B. nach dem Status-Commit des Runners in `features/INDEX.md`;
- beim erneuten Start eines Laufs für denselben Stand.

Die Artefakt-Liste der API zeigt einen frisch hochgeladenen Nachweis nicht immer sofort. Sucht ein Lauf Sekunden danach, findet er ihn womöglich nicht und prüft vollständig; zwischen PR und Merge vergeht genug Zeit.

Nachweise zählen nur aus Läufen dieses Repos, nicht aus Forks. **Vertrauensgrenze:** Wer Branches in das Repo pushen darf, kann über einen PR mit geändertem Workflow einen Nachweis für einen beliebigen Code-Stand hochladen und damit die Checks eines anderen PRs mit genau diesem Code-Stand entfallen lassen. Ein Nachweis ist also so vertrauenswürdig wie die Schreibrechte am Repo; das Review des PRs bleibt davon unberührt.

**`actions: read` beim Aufrufer.** Für die Suche nach Nachweisen braucht der Job „Konfiguration" `actions: read`. Ein wiederverwendbarer Workflow bekommt nie mehr Rechte, als der Aufrufer gewährt, sonst startet der Lauf gar nicht. Wer von einer älteren Version kommt, ergänzt die Zeile in `.github/workflows/delivery.yml` des Projekts ([Vorlage](templates/delivery.yml)).

**Checks-Action in eigener CI.** [`actions/checks`](actions/checks/action.yml) lässt sich auch einzeln verwenden. docs-only ist dort eingeschaltet (`skip-docs-only`), der Abgleich per Fingerabdruck nur mit `verified-id`. Die ID muss je Job und Matrix-Zweig eindeutig sein (z. B. `checks-java-${{ matrix.java }}`), sonst gilt der Nachweis eines Zweigs für alle. Mit `verified-id` braucht der Job `actions: read`; den Nachweis lädt die Action nach grünen Checks selbst hoch (`mark-verified`). Weitere Eingaben: `verified-context` (geht in den Fingerabdruck ein), `base` und `head` (Vergleichsstand und geprüfter Commit), `summary` (Tabelle der Zeiten in die Zusammenfassung, Standard `true`), `scope` (Entscheidung schon getroffen: `run`, `docs-only`, `verified`), `tools-only` (nur Werkzeuge einrichten), Ausgaben `skipped` (`docs-only`, `verified` oder leer), `fingerprint`, `marker`.

## Bibliotheken: nur Checks

Projekte ohne Image und Deploy (Bibliotheken, CLIs, Spezifikationen) rufen statt `delivery.yml` den Workflow [`checks.yml`](.github/workflows/checks.yml) auf. Er braucht keine `delivery.json` und keine Schreibrechte, nur `install` und `checks` aus `.factory/setup.json`:

```yaml
# .github/workflows/ci.yml   (Vorlage: templates/checks.yml)
jobs:
  ci:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/checks.yml@v0.5.0
    with:
      java_versions: "21 25"
```

- Je JDK-Version ein Job „Checks (Java 21)", „Checks (Java 25)"; ohne `java_versions` ein Job „Checks" (Java-Projekte mit `.java-version` bzw. 21). Diese Namen kommen als Pflicht-Checks in die Branch-Regel, mit dem Namen des aufrufenden Jobs davor: `ci / Checks (Java 21)`.
- Wie in `delivery.yml` entfallen die Checks bei reinen Doku-Änderungen und bei einem schon geprüften Code-Stand, die Jobs melden trotzdem Erfolg ([Was übersprungen wird](#was-übersprungen-wird)). Der Nachweis gilt je JDK-Version.
- Rechte (Vorlage): `contents: read`, `actions: read` (Nachweise) und `id-token: write`. Das OIDC-Token braucht nur der Job „Vorbereitung", der die Version von factory-pipelines bestimmt; er führt keinen Code des Projekts aus.
- Eingaben: `working_directory`, `java_versions` (durch Leerzeichen oder Komma getrennt), `timeout_minutes` (je Job, Standard 60).
- Veröffentlichen (z. B. nach Maven Central) gehört nicht dazu.

## Ablauf eines Deploys

Jobs in `delivery.yml` (Namen, wie sie im Lauf und als Checks erscheinen):

```
Konfiguration ──┬──▶ Checks ─────────────────────┬──▶ Checks, Image, Test-Umgebung ──▶ Deploy staging ──▶ Deploy production
 Schema prüfen, │   install, alle Checks          │    Gesamtergebnis (Pflicht-Check),    nur bei grünem      nach Freigabe
 entscheiden,   └──▶ Image, Test-Umgebung, E2E ──┘    Nachweis hochladen                  Gesamtergebnis
 was entfällt        Image, Scan, Compose, e2e, Push
```

Die Deploys starten nur, wenn „Checks, Image, Test-Umgebung" grün ist, und bekommen das Image mit Digest aus dem Teil „Image, Test-Umgebung, E2E". Mit `java_versions` laufen daneben die Jobs „Checks (Java X)"; auf sie warten die Deploys nicht.

Auf dem Host:

```
GitHub Actions                                Host (Nutzer deploy, Forced Command)
──────────────                                ────────────────────────────────────
Secrets per OIDC aus Infisical
  (DEPLOY_HOST, DEPLOY_SSH_KEY …)
Bündel: compose.yml, delivery.json,   ──ssh──▶ factory-host: Bündel prüfen
        release.json (Image@Digest)            factory-secrets: Secrets → /run/secrets/<app>/ (tmpfs)
                                               Image ziehen (Registry-Token nur für diesen Pull)
                                               production: Backup vor dem Deploy
                                               Migrationen (Dienst "migrate")
                                               Umschalten, docker compose up
                                               Health-Gate: /readyz, /health (Status + Commit)
                                                 grün → Caddy-Site, alte Releases aufräumen
                                                 rot  → automatischer Rollback auf die vorige Version
Health-Check von außen über die Domain
Kommentar im PR bzw. Issue "deploy-failed"
```

Der SSH-Schlüssel kann nur `deploy`, `rollback`, `restore` und `status` auslösen, keine Shell. Mit `--allow` lässt er sich auf bestimmte Apps beschränken.

## Stufen

| `tier` | Umschalten | Unterbrechung beim Deploy |
|---|---|---|
| `compose` | `docker compose up`, der App-Container startet neu | wenige Sekunden |
| `kamal` | neuer App-Container neben dem alten; [kamal-proxy](https://github.com/basecamp/kamal-proxy) leitet den Verkehr erst um, wenn `/readyz` grün ist, und wartet, bis der alte Container keine Anfragen mehr hat | keine |
| `k3s` | Rolling Update in Kubernetes: neue Pods bekommen erst Verkehr, wenn `/readyz` grün ist; ausgerollt von Argo CD | keine |

Die Stufen `compose` und `kamal` nutzen dieselbe `deploy/compose.yml`. In der Stufe `kamal` startet `factory-host` den Dienst `app` nicht mit `docker compose up`, sondern als eigenen Container pro Release; davor läuft je App und Umgebung ein kleiner kamal-proxy auf `127.0.0.1:<port>`. Caddy, Port, Health-Gate, Secrets, Backup und Seed sind identisch. Der Wechsel von `compose` zu `kamal` ist eine Zeile in `.factory/delivery.json`; beim ersten Deploy danach gibt es einmal eine kurze Unterbrechung.

Die Stufe heißt `kamal`, verwendet aber nur den Proxy von Kamal, nicht die Kamal-CLI. Die CLI bräuchte einen SSH-Zugang mit Shell und Docker-Rechten (praktisch root); so bleibt der Deploy-Schlüssel auf die vier Aktionen beschränkt.

### Stufe k3s

GitOps mit Argo CD; die Pipeline hat keinen Zugang zum Cluster und keinen SSH-Schlüssel.

```
GitHub Actions                                   Branch factory-deploy            k3s-Cluster
──────────────                                   ─────────────────────            ───────────
Werte aus delivery.json + deploy/k3s/values.yaml
Argo-Application (Chart von factory-pipelines  ─▶ argocd/<umgebung>/      ◀── Argo CD synchronisiert (≤ 1 min)
  im Stand des Workflows, Image-Digest inline)      application.json            Wellen: Backup vor dem Deploy (production),
/health von außen: meldet er den neuen Commit?                                   Datenbank, Migrationen, Seed (staging),
  ja   → state/<umgebung>/good.json                                              Volumes und App (Rolling Update)
  nein → application.json ← good.json (zurück)
```

- **Chart** [`charts/factory-app`](charts/factory-app): Postgres als StatefulSet, Volumes aus `state`, App als Deployment mit `/readyz` und `/livez`, Ingress mit TLS über cert-manager, Migrationen und Seed als Sync-Hooks, CronJobs für Backup, Restore-Test und Heartbeat. Ein Projekt braucht kein eigenes Chart, nur `deploy/k3s/values.yaml` für den Port der App, die Befehle für Migrationen und Seed, Ressourcen und die Pfade der Volumes ([Beispiel](examples/demo-app/deploy/k3s/values.yaml)).
- **Secrets:** Der Infisical-Operator synchronisiert die Umgebung in das Secret `app-secrets` (`InfisicalStaticSecret`). Für private Images aus GHCR braucht die Umgebung zusätzlich `GHCR_PULL_TOKEN` (Token mit `read:packages`), daraus entsteht das Pull-Secret. Die k3s-Datenbank verschlüsselt Secrets.
- **Rollback:** `rollback` setzt den vorletzten guten Stand (`state/<umgebung>/previous-good.json`).
- **Restore:** `restore` trägt eine Anfrage in die Application ein; das Chart legt dann den Job `restore-<id>` an. Er hält die App an, spielt den Stand zurück und startet sie wieder. Die Pipeline wartet, bis die App weg und wieder gesund ist; ob der Restore selbst gelungen ist, meldet der Job an `HC_PING_URL_RESTORE` (ein Fehlschlag wird über den Runner der Factory zum Incident).
- **Cluster einrichten:** [`templates/cloud-init/k3s-host.yaml`](templates/cloud-init/k3s-host.yaml) installiert k3s mit `--secrets-encryption`, cert-manager, Argo CD, den Infisical-Operator und die Root-Application, die `argocd/<umgebung>/` aus dem Deploy-Branch synchronisiert. Danach kein SSH mehr nötig.
- **Grenzen:** ein Knoten pro Cluster (Zustand liegt auf dem Knoten, `local-path`); für mehrere Knoten braucht es verteilten Speicher (z. B. Longhorn). Die Replikazahl der App setzt das Chart beim Anlegen; danach gehört sie dem Restore-Job (Argo ignoriert `spec.replicas`).

## Konventionen für das Projekt

| Datei | Zweck |
|---|---|
| `.factory/delivery.json` | Betriebsschalter, Schema: [`schema/delivery.schema.json`](schema/delivery.schema.json), Beispiel: [`templates/delivery.example.json`](templates/delivery.example.json) |
| `.factory/setup.json` | `install`, `checks`, optional `e2e` (bekommt `BASE_URL`) und `docs` (Doku-Muster, siehe [Was übersprungen wird](#was-übersprungen-wird)). Werkzeuge der Plattform-Checks (`actionlint`, `check-jsonschema`, `hadolint`) installiert die Pipeline selbst, wenn ein Check sie verwendet |
| `Dockerfile` | nimmt `ARG GIT_COMMIT` und `ARG APP_VERSION` an und gibt sie über `/health` aus |
| `deploy/compose.yml` | staging/production, Vorlage: [`templates/compose.yml`](templates/compose.yml). Dienste mit festen Namen: `migrate` (Profil `migrate`, vor dem Umschalten), `seed` (Profil `seed`, nur staging mit `data: "seed"`, idempotent) |
| `deploy/compose.test.yml` | Test-Umgebung in CI, Vorlage: [`templates/compose.test.yml`](templates/compose.test.yml) |
| `.github/workflows/delivery.yml` | Aufruf, Vorlage: [`templates/delivery.yml`](templates/delivery.yml). Bibliotheken: `.github/workflows/ci.yml`, Vorlage [`templates/checks.yml`](templates/checks.yml) |
| `.github/CODEOWNERS` | Review für `.github/`, `.factory/delivery.json`, `deploy/` |

**Werkzeuge für Checks und E2E.** Vor den Checks richtet die Pipeline anhand der Dateien im Projektordner die passende Laufzeit ein. Sie gilt für den ganzen Job, also auch für `install` und `e2e` in der Test-Umgebung:

| Datei im Projektordner | Werkzeug | Version |
|---|---|---|
| `package.json` | Node (`actions/setup-node`) | aus `.nvmrc`, sonst aktuelle LTS |
| `pyproject.toml` | uv (`astral-sh/setup-uv`) | Python-Version regelt uv selbst (`requires-python`, `.python-version`) |
| `pom.xml`, `build.gradle` oder `build.gradle.kts` | JDK Temurin (`actions/setup-java`), Cache für Maven (siehe unten) bzw. Gradle (`setup-java`) | aus `.java-version` (z. B. `21`), sonst 21 |

Java-Projekte brauchen also nur ihre Build-Datei, und `.java-version` mit der Mindestversion, wenn sie nicht 21 ist. Maven Wrapper (`./mvnw`) und Gradle Wrapper (`./gradlew`) laufen mit diesem JDK. Image, Test-Umgebung und E2E laufen mit dieser Mindestversion.

**Mehrere JDK-Versionen.** Mit `java_versions` (z. B. `"21 25"`) prüft `delivery.yml` die übrigen Versionen in eigenen Jobs „Checks (Java 25)": `install` und Checks, ohne Image. Die Version des Projekts prüft weiter der Teil „Checks" von „Checks, Image, Test-Umgebung", sie bekommt keinen zweiten Job. Deploys warten nicht auf die weiteren Jobs, das Image läuft mit der Mindestversion. Eine eigene CI nur für die JDK-Matrix braucht das Projekt damit nicht mehr. Checks, die die Version kennen müssen, lesen sie aus `FACTORY_JAVA_VERSION` (ohne Pipeline, z. B. lokal: `${FACTORY_JAVA_VERSION:-$(cat .java-version)}`).

**Maven.** Der Cache umfasst `~/.m2/repository` und `~/.m2/wrapper`, der Schlüssel alle `pom.xml` und die Version des Maven Wrappers. Ändert sich eine `pom.xml` (Versionssprung, Renovate), holt `restore-keys` den vorigen Cache, und Maven lädt nur, was neu ist. Gespeichert wird nur nach einem erfolgreichen Job. Gegen das Rate-Limit von Maven Central (HTTP 429) wiederholt Maven Downloads bis zu 6-mal mit 10 s × Versuch Pause (`MAVEN_OPTS`, für Maven 3.9 und 3.10/4; eigene Werte in `.mvn/maven.config` haben Vorrang), und der Maven Wrapper lädt Maven mit bis zu 20 Versuchen in gut drei Minuten (`WGETRC`). Das gilt für Checks, `install` und `e2e`, nicht für Maven im Docker-Build des Images: Dort braucht das Projekt eigene Einstellungen, z. B. eine `.mvn/wgetrc`.

**Health-Endpunkte** (jede App):

| Endpunkt | Prüft | Antwort |
|---|---|---|
| `/livez` | nur den Prozess | 200 |
| `/readyz` | kritische Abhängigkeiten, Migrationen aktuell | 200 oder 503, ohne Details |
| `/health` | jede Hauptkomponente, nur mit `Authorization: Bearer $HEALTH_TOKEN` | JSON, siehe unten |

```json
{ "status": "ok | degraded | down", "version": "1.8.2", "commit": "a1b2c3d…",
  "checks": { "db": { "status": "ok", "critical": true, "latencyMs": 4 } } }
```

`down`, sobald eine kritische Komponente ausfällt, `degraded` bei einer unkritischen. Der Deploy gilt nur als erfolgreich, wenn `status` nicht `down` ist und `commit` zum ausgerollten Commit passt.

**Secrets:** Namen in Infisical je Umgebung (`staging`, `production`):

| Name | Zweck |
|---|---|
| `DEPLOY_HOST`, `DEPLOY_SSH_KEY`, `DEPLOY_HOST_KEY` | Ziel-Host, privater Deploy-Schlüssel, öffentlicher Host-Schlüssel (`ssh-ed25519 AAAA…`) |
| `HEALTH_TOKEN` | Zugang zu `/health` |
| `RESTIC_REPOSITORY`, `RESTIC_PASSWORD`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Backup-Ziel, z. B. `s3:https://<endpoint>/<bucket>/<projekt>/<umgebung>` |
| `HC_PING_URL`, `HC_PING_URL_BACKUP`, `HC_PING_URL_RESTORE_TEST` | Heartbeats an healthchecks.io (optional) |
| alle App-Secrets | z. B. `DATABASE_URL`, `POSTGRES_PASSWORD` |

In GitHub stehen nur die Variablen `INFISICAL_PROJECT_ID` und `INFISICAL_IDENTITY_ID`, keine Secrets.

## Infisical einrichten (einmal pro Projekt)

1. Projekt in Infisical Cloud **EU** (`https://eu.infisical.com`) mit den Umgebungen `staging` und `production` (Slugs genau so).
2. Maschinen-Identität für GitHub mit **OIDC Auth**: Issuer und Discovery-URL `https://token.actions.githubusercontent.com`, Audience `https://github.com/<owner>`, Subject je Umgebung `repo:<owner>/<repo>:environment:staging` bzw. `…:environment:production`. Lesezugriff nur auf die jeweilige Umgebung.
   **Achtung:** Repos, die nach dem 15. Juli 2026 angelegt wurden, haben ein Subject mit IDs (`repo:<owner>@<id>/<repo>@<id>:…`). Das richtige Präfix zeigt `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` (`sub_claim_prefix`).
3. Maschinen-Identität je Host mit **Universal Auth**, Lesezugriff auf die Umgebungen, die auf dem Host laufen.
4. Im GitHub-Repo die Variablen `INFISICAL_PROJECT_ID` und `INFISICAL_IDENTITY_ID` setzen.

## Host einrichten

Neuen Server mit [`templates/cloud-init/compose-host.yaml`](templates/cloud-init/compose-host.yaml) als User-Data anlegen. cloud-init installiert Docker, Caddy, die Infisical-CLI und ruft [`host/install.sh`](host/install.sh) auf. Ein SSH-Login ist dafür nicht nötig.

Auf dem **Factory-Server** (dort läuft Caddy schon als Teil der Factory) einmalig:

```bash
curl -fsSL https://github.com/thorsten-reitz/factory-pipelines/archive/refs/tags/v0.5.0.tar.gz | tar -xz -C /opt
/opt/factory-pipelines-0.5.0/host/install.sh --pubkey "ssh-ed25519 AAAA… deploy" \
  --sites-dir /etc/software-factory/sites.d --caddy-reload true
```

Der Runner der Factory übernimmt neue Site-Dateien aus `sites.d` beim nächsten Durchlauf.

Was der Host danach tut:

| Unit | Wann | Was |
|---|---|---|
| `factory-secrets-boot.service` | beim Start, vor Docker | Secrets aller Apps nach `/run/secrets/` |
| `factory-backup.timer` | täglich 03:00–04:00 | Backup aller Apps (restic → S3), alte Stände nach `backup.retention` aufräumen |
| `factory-restore-test.timer` | sonntags | neuester Stand in Wegwerf-Datenbank bzw. -Ordner, Plausibilität |
| `factory-heartbeat.timer` | alle 5 Minuten | Heartbeat an healthchecks.io, nur wenn `/readyz` grün ist |

**Host-Identität:** Das Client-Secret aus der User-Data wird beim ersten Start mit `systemd-creds` verschlüsselt und im Klartext gelöscht. Die User-Data bleibt beim Anbieter abrufbar, deshalb danach in Infisical ein neues Client-Secret erzeugen und das alte widerrufen. Das neue kommt per `systemd-creds encrypt` auf den Host. Ein Ablauf ohne diesen Schritt ist für eine spätere Version vorgesehen.

## Backup und Restore

- Was gesichert wird, steht in `state`: Postgres (`pg_dump` → `restic backup --stdin`) und Volumes. Ein restic-Repository pro Projekt und Umgebung.
- Täglich per Timer, in production zusätzlich vor jedem Deploy. Aufbewahrung nach `backup.retention` (Standard 7 täglich, 4 wöchentlich, 12 monatlich).
- Restore: Actions → delivery → Run workflow → `restore`, Umgebung, Snapshot `latest` oder ein Datum (`2026-11-20`, `2026-11-20T14:00`: neuester Stand bis dahin). production braucht die Freigabe an der Umgebung.
- Das restic-Passwort liegt in Infisical **und** offline. Ohne Offline-Kopie sind die Backups bei Verlust des Infisical-Zugangs wertlos.

## Releases von Java-Projekten

Für Maven-Projekte, die Versionen veröffentlichen (Maven Central, Image in GHCR, lauffähiges JAR, GitHub Release), gibt es die Release-Komponente [`java-release/`](java-release/README.md). Im Projekt liegen nur ein Aufruf und eine Konfiguration:

```yaml
# .github/workflows/release.yml   (Vorlage: templates/java-release.yml)
jobs:
  release:
    uses: thorsten-reitz/factory-pipelines/.github/workflows/java-release.yml@v0.5.0
    permissions: { contents: write, packages: write, attestations: write, id-token: write, pull-requests: write, actions: read }
    with:
      dry-run: ${{ github.event_name == 'workflow_dispatch' && format('{0}', inputs.dry-run) || '' }}
      version: ${{ inputs.version }}
    # namentlich: `secrets: inherit` erreicht nur Workflows derselben Organisation oder Enterprise
    secrets:
      RELEASE_APP_CLIENT_ID: ${{ secrets.RELEASE_APP_CLIENT_ID }}
      RELEASE_APP_PRIVATE_KEY: ${{ secrets.RELEASE_APP_PRIVATE_KEY }}
```

`.factory/release.json` ([Schema](schema/release.schema.json), [Beispiel](templates/release.example.json)) schaltet ein, was veröffentlicht wird, und nennt Module, die Probe des lauffähigen JARs und eigene Checks. Ein Tag `vX.Y.Z` startet das Release: Checks auf allen JDKs, Image einmal gebaut und getestet, Freigabe an der Umgebung `release`, dann wird genau das Getestete veröffentlicht und ein PR auf die nächste SNAPSHOT-Version geöffnet. Ein Tag `vX.Y.Z-rc.N` ist ein Probelauf des ganzen Wegs mit eigenem Image-Namen, ohne etwas auf Maven Central zu veröffentlichen. Wer ein eigenes Gate zwischen Build und Freigabe braucht, ruft die beiden Stufen `java-release-build.yml` und `java-release-publish.yml` selbst auf.

## Selbsttest

[`self-test.yml`](.github/workflows/self-test.yml) prüft jede Änderung:

- **lint:** actionlint, shellcheck, [bats-Tests](tests/) der Host-Skripte, der Checks und der Entscheidung, was entfällt ([`tests/scope.bats`](tests/scope.bats)), des Gesamtergebnisses aus den Teilen ([`tests/ci-result.bats`](tests/ci-result.bats)) und der Tabelle der Zeiten ([`tests/timings.bats`](tests/timings.bats), Zeilen von `run-checks.sh` in [`tests/checks.bats`](tests/checks.bats); auch, dass ein Fehler beim Schreiben das Ergebnis nicht ändert), Schema, Compose-Dateien
- **delivery:** der echte `delivery.yml` mit der [Demo-App](examples/demo-app): Konfiguration, Checks und gleichzeitig Image, Test-Umgebung, E2E, Nachweis. Danach ein zweiter Aufruf mit demselben Code-Stand: Alles entfällt (verified), der Pflicht-Check ist trotzdem grün. Welches Gesamtergebnis aus welchen Teil-Ergebnissen folgt (beide grün, Checks rot, Image oder E2E rot, abgebrochen, docs-only, verified mit und ohne Push), prüfen die bats-Tests [`tests/ci-result.bats`](tests/ci-result.bats)
- **checks-java:** die Checks-Action mit einem [Maven-Projekt](examples/java-app) (Maven Wrapper, JUnit, Enforcer `requireJavaVersion [21,)`): `.java-version` 21 und 25, ohne `.java-version` (Standard 21) und die Eingabe `java-version` 25 gegen `.java-version` 21; `FACTORY_JAVA_VERSION` nennt die eingerichtete Version; ein späterer Schritt im selben Job sieht dasselbe JDK, und mit dem vorinstallierten JDK 17 scheitert der Build am Enforcer
- **checks-root:** die Checks-Action mit der Demo-App und dem Maven-Projekt als Wurzel des Repos (`working_directory: "."`, in der Action `project/.`, `.` und `./`): Node aus `.nvmrc` bzw. JDK 21 werden erkannt und eingerichtet
- **checks-library:** [`checks.yml`](.github/workflows/checks.yml) mit dem Maven-Projekt und `java_versions: "21, 25"`: zwei Jobs, jeder mit seinem JDK (der `jdk`-Check des Projekts vergleicht mit `FACTORY_JAVA_VERSION`)
- **checks-skip:** die Checks-Action mit einem Wegwerf-Repo ([`tests/e2e/skip-repo.sh`](tests/e2e/skip-repo.sh)): Bei reinen Doku-Änderungen entfallen die Checks, bei einer Umbenennung nach `docs/`, einer Ausnahme (`except`) und bei Code nicht
- **checks-verified:** dasselbe Repo mit Nachweisen, in zwei Jobs wie zwischen zwei Läufen: Der erste prüft und lädt den Nachweis hoch; im zweiten entfällt derselbe Code-Stand mit geänderter Doku, neuer Code und eine Umbenennung nach `docs/` laufen wieder
- **host-e2e:** der Runner als Deploy-Host, für beide Stufen (lokale Registry, SeaweedFS als S3, Test-Secrets): Deploy, kaputtes Image mit automatischem Rollback, manueller Rollback, Backup, Restore, Restore-Test; in der Stufe `kamal` zusätzlich der Nachweis, dass während Deploys und Rollback keine einzige Anfrage fehlschlägt
- **k3s-e2e:** k3d-Cluster mit Argo CD (gleiche Chart-Version wie die cloud-init-Vorlage) und einem Wegwerf-Deploy-Branch dieses Repos: Deploy, kaputtes Image mit Rückkehr zum letzten guten Stand, zweiter Stand und manueller Rollback (Dauerabfrage ohne einen Fehler), Backup, Restore über den Deploy-Branch, Restore-Test

- **java-release-unit:** die Skripte der Release-Komponente mit `GITHUB_ACTIONS=true` (stdout bleibt leer, Annotationen auf stderr), echtes skopeo gegen eine Fake-Registry mit klein geschriebenen Headern, gpg, Schema
- **java-release-publish-path:** der Weg der Veröffentlichung mit echten Werkzeugen: buildx-Image mit SBOM und Provenienz für zwei Plattformen in einer Registry nur für den Job, Signieren mit einem Unterschlüssel aus `GPG_PRIVATE_KEY`, Central Portal und GitHub-API als Fakes; Release, Wiederholung nach einem Fehler, anderer Digest wird abgelehnt, Probelauf
- **java-release-dry-run:** der echte `java-release.yml` im Trockenlauf mit einem [Beispielprojekt](examples/java-release) (Parent, Bibliothek, lauffähiges JAR, Image für amd64 und arm64)

Nicht im Selbsttest, erst im Pilotprojekt geprüft: die Veröffentlichungsstufe der Release-Komponente gegen das echte Central Portal und GHCR (dafür der Probelauf), die echte Anbindung an Infisical (OIDC in Actions, Universal Auth auf dem Host, Operator im Cluster), GHCR-Pull mit Token, Caddy bzw. cert-manager mit echter Domain, die cloud-init-Vorlagen.

## Versionen

Ein Release ist ein Lauf des Workflows [`release`](.github/workflows/release.yml), von Hand auf `main` gestartet: Actions → release → Run workflow mit der Version `vX.Y.Z`, oder `scripts/release.sh vX.Y.Z` (startet nur den Workflow; `--probelauf` für einen Probelauf). Ein lokaler Checkout ist nicht nötig. Der Lauf

1. prüft, bevor er etwas ändert: gestartet auf `main`, den Tag gibt es noch nicht, die Version ist höher als die letzte, die Upgrade-Schritte (unten) liegen in fester Form vor;
2. stellt jeden Aufruf eines Workflows von factory-pipelines in den Vorlagen (`templates/*.yml`) und in jedem `README.md` auf vX.Y.Z um, ebenso Archiv und Ordner der Host-Skripte im README, benennt `upgrade/unreleased.md` in `upgrade/vX.Y.Z.md` um und pusht das als Versions-Commit nach `main`. So enthält der Tag Vorlagen, die genau ihn aufrufen. Andere Dokumente (etwa eine Migrationsanleitung für eine bestimmte Version) bleiben unverändert. Die Kopfkommentare der Workflows nennen nur den Platzhalter `@vX.Y.Z`: Das Token des Workflows darf unter `.github/workflows/` nichts ändern;
3. startet den Selbsttest auf genau diesem Commit und wartet auf ihn (ein Push mit dem Token des Workflows startet keine Workflows, ein `workflow_dispatch` schon);
4. setzt bei Grün den Tag, zieht den Major-Tag (`v0`) nach und legt das Release an: erst der Abschnitt „Upgrade steps“, dann die von GitHub erzeugten Notes;
5. baut das Backup-Image für den Tag (`ghcr.io/thorsten-reitz/factory-pipelines/backup:vX.Y.Z`, `publish.yml` als wiederverwendbarer Workflow).

Rot oder ein Fehler: kein Tag, kein Release. Der Versions-Commit bleibt auf `main`; nach der Korrektur denselben Workflow mit derselben Version noch einmal starten, er macht beim Versions-Commit weiter (ein schon grüner Selbsttest auf dem Commit gilt). Der Probelauf (`rehearsal`) macht alles außer dem Push von Commit und Tags und dem Release: Er zeigt Versions-Commit und Release-Notes in der Zusammenfassung des Laufs, lässt den Selbsttest auf dem Stand von `main` laufen und baut das Image, ohne es zu pushen. Die Regeln prüfen [`scripts/release-version.sh`](scripts/release-version.sh) und die bats-Tests in `tests/release.bats`.

**Upgrade-Schritte.** Jedes Release sagt, was ein Projekt ändern muss, wenn es die Version übernimmt. Der Pull Request, der einen Schritt nötig macht, schreibt ihn in `upgrade/unreleased.md` (die nächste Version kennt er noch nicht). Braucht bis zum Release keine Änderung einen Schritt, wird die Datei vor dem Start mit `none` angelegt; ohne sie startet kein Release. Nach dem Release liegt sie als `upgrade/vX.Y.Z.md` im Repo ([`upgrade/`](upgrade/)). Feste Form:

```markdown
- [ ] `.github/workflows/delivery.yml`: unter `permissions` die Zeile `actions: read` ergänzen.
  Folgezeilen eines Schritts mit zwei Leerzeichen eingerückt.

> Hinweise ohne Pflicht, jede Zeile mit "> ".
```

Je Schritt eine Zeile `- [ ] `, dann in Backticks die Datei im Projekt, ein Doppelpunkt und was sich ändert. Braucht ein Release keinen Schritt, steht statt der Liste genau eine Zeile `none`. Im Release steht der Inhalt unter der Überschrift `## Upgrade steps` und reicht bis zur nächsten Überschrift `## `; von dort übernimmt ihn die Software Factory in die Pull Requests, mit denen sie Projekte auf die Version hebt.

Projekte pinnen eine genaue Version, Renovate schlägt Updates als PR vor ([`templates/renovate.json`](templates/renovate.json)).

Der Workflow lädt seine Actions aus genau dem Commit, den das Projekt aufruft (über `job_workflow_sha` im OIDC-Token). Version von Workflow und Actions können so nicht auseinanderlaufen.

## Grenzen von 0.3

- Stufe `k3s`: ein Knoten pro Cluster; Infisical-Operator, cert-manager und die cloud-init-Vorlage sind erst im Pilotprojekt geprüft.
- Ein Image pro Projekt, eine Plattform (die erste aus `image.platforms`).
- Point-in-Time-Recovery (`state[].pitr`) noch nicht umgesetzt.
- Watchdog-Probe per GitHub Actions und Alloy-Konfiguration für Observability fehlen noch.
- Secrets-Rotation wird erst beim nächsten Deploy bzw. Neustart wirksam.

## Lizenz

MIT
