# Minecraft Restore UI

[English version](README.md)

Eine kleine Weboberfläche, mit der du deinen **Minecraft-Server aus [itzg/mc-backup](https://github.com/itzg/docker-mc-backup)-Archiven**
mit ein paar Klicks wiederherstellst. Kein Stoppen von Containern und kein Entpacken von Hand per SSH mehr.

Gedacht für Setups, in denen [itzg/minecraft-server](https://github.com/itzg/docker-minecraft-server) zusammen mit itzg/mc-backup in Docker läuft
(Docker Compose, Unraid, Synology, normaler Server …).

![Übersicht](docs/screenshot-overview-de.png)

## Funktionen

- **Wiederherstellen** jedes Backups: Das Archiv wird zuerst geprüft, die Container werden in der richtigen Reihenfolge gestoppt, die aktuelle Welt
  bleibt als `data.alt-<Zeitstempel>` **erhalten**, das Backup wird entpackt und die Container starten wieder. Schlägt das Entpacken fehl, wird automatisch zurückgerollt.
- Button **Backup jetzt** (führt `backup now` im mc-backup-Container aus).
- Backups nach Tag gruppiert, mit Uhrzeit, Größe und Minecraft-Version (wenn in mc-backup `NAME_WITH_VERSION=true` gesetzt ist).
- **Zwischenstände aufräumen** mit einem Klick, einzeln oder alle. Nur Ordner `data.alt-<Zeitstempel>` lassen sich löschen.
- Fortschrittsleiste und Live-Protokoll während eines Vorgangs. Es läuft immer nur ein Vorgang.
- Oberfläche auf Deutsch und Englisch (nach Browsersprache).
- Klein: eine Python-Datei (Flask), keine Datenbank, keine externen Anfragen (die Pixelschrift ist eingebaut).
- Image für amd64 und arm64. Version und Build stehen unten auf der Seite.

## Voraussetzungen

- itzg/minecraft-server und itzg/mc-backup als Docker-Container auf demselben Host.
- Backups als `*.tar.gz` in einem Ordner, z. B. `world-20261204-163229.tar.gz` oder mit `NAME_WITH_VERSION=true` `world-26.4-20261204-163229.tar.gz`.
- Serverdaten und Backups als **Bind-Mounts** in Nachbarordnern: `<Basis>/data` und `<Basis>/backups`. Die UI bindet `<Basis>` als `/mc` ein.
  Benannte Docker-Volumes gehen nicht, weil der Datenordner beim Restore umbenannt wird.
- Genug freier Platz: etwa das Doppelte der Archivgröße beim Wiederherstellen. Der vorherige Stand bleibt, bis du ihn löschst.

## Schnellstart

1. Den Dienst in deine Compose-Datei eintragen, siehe [`docker-compose.example.yml`](docker-compose.example.yml):

   ```yaml
   restore-ui:
     image: ghcr.io/tommes4711/minecraft-restore-ui:latest
     pull_policy: always
     container_name: minecraft-restore-ui
     restart: unless-stopped
     ports:
       - "8085:8080"
     environment:
       APP_PASSWORD: "ein-langes-passwort"
       TZ: "Europe/Berlin"
     volumes:
       - ./mc:/mc                                    # enthält data/ und backups/
       - /var/run/docker.sock:/var/run/docker.sock
   ```

2. Starten: `docker compose up -d restore-ui`
3. `http://<dein-host>:8085` öffnen und mit dem Passwort anmelden.

Angenommen werden die Containernamen `minecraft`, `minecraft-backup` und optional ein Tunnel wie `playit`.
Heißen deine anders, setze `STOP_ORDER`, `START_ORDER`, `MC_CONTAINER` und `BACKUP_CONTAINER` (siehe unten).

## Einstellungen

Alle Einstellungen sind Umgebungsvariablen.

| Variable | Standard | Bedeutung |
|---|---|---|
| `APP_PASSWORD` | – (Pflicht) | Passwort der Oberfläche. Ohne startet die App nicht. |
| `UI_LANG` | Browsersprache | `en` oder `de`. Erzwingt eine Sprache. |
| `TZ` | `UTC` | Zeitzone, damit die Uhrzeiten zu deinen Backups passen. |
| `SECRET_KEY` | zufällig pro Start | Schlüssel für die Sitzung. Setze ihn, um nach einem Container-Neustart angemeldet zu bleiben. |
| `MC_DIR` | `/mc` | Wo der Ordner mit `data/` und `backups/` im Container eingebunden ist. |
| `STOP_ORDER` | `minecraft-backup,playit,minecraft` | Container, die vor dem Restore gestoppt werden, in dieser Reihenfolge. Fehlende werden übersprungen. |
| `START_ORDER` | `minecraft,playit,minecraft-backup` | Container, die danach gestartet werden, in dieser Reihenfolge. Auch nach einem Fehler. |
| `MC_CONTAINER` | `minecraft` | Der Minecraft-Container. Er bekommt `MC_STOP_TIMEOUT`, alle anderen 30 s. |
| `MC_STOP_TIMEOUT` | `120` | Sekunden, die der Minecraft-Container zum Speichern und Stoppen hat. |
| `BACKUP_CONTAINER` | `minecraft-backup` | Container für den Button „Backup jetzt". |
| `KEEP_OLD` | `2` | Anzahl der `data.alt-*`-Zwischenstände, die nach einem Restore automatisch bleiben. |
| `DATA_UID`, `DATA_GID` | `1000` | Besitzer der wiederhergestellten Dateien. Das itzg-Image läuft standardmäßig als 1000:1000. |

## Ablauf eines Restores

1. Das Archiv wird mit `tar -t` gelistet und der freie Platz geprüft. Schlägt das fehl, wird nichts verändert.
2. Die Container aus `STOP_ORDER` werden gestoppt (zuerst das Backup, damit kein Backup auf einer halb wiederhergestellten Welt läuft).
3. `data/` wird in `data.alt-<Datum>-<Zeit>/` umbenannt. Das ist dein Sicherheitsnetz.
4. Das Archiv wird in ein neues `data/` entpackt und der Besitzer auf `DATA_UID:DATA_GID` gesetzt.
5. Bei jedem Fehler wird das neue `data/` entfernt und das vorherige zurückgelegt.
6. Die Container aus `START_ORDER` werden wieder gestartet, auch nach einem Fehler.
7. Zwischenstände über `KEEP_OLD` hinaus werden gelöscht, die ältesten zuerst. Ein Ordner namens `data.alt` bleibt immer unangetastet.

Der Server braucht ein bis zwei Minuten zum Starten. Die Oberfläche bleibt nutzbar, im Statuskasten steht, was passiert ist.

## Sicherheit

**Der Docker-Socket ist ein Zugang mit Root-Rechten auf den Host.** Wer sich in dieser Oberfläche anmelden kann, kann deine Container stoppen und starten und deine Welt ersetzen.
Bitte lies [SECURITY.md](SECURITY.md) und halte dich an diese Regeln:

- Nur **im eigenen Netz** nutzen. Den Port nicht am Router weiterleiten und nicht über einen Tunnel (playit.gg, Cloudflare Tunnel, …) veröffentlichen.
- Hinter einem Reverse Proxy den Host auf dein lokales Netz beschränken (z. B. eine Access List im Nginx Proxy Manager).
- Ein langes Passwort wählen. Die Oberfläche hat CSRF-Schutz, eine Sperre (5 falsche Passwörter sperren die Adresse 5 Minuten) und strenge Dateinamen-Prüfung,
  spricht aber unverschlüsseltes HTTP, solange du keinen Proxy mit HTTPS davorsetzt.
- Hinter einem Proxy sehen alle Besucher die Adresse des Proxys, die Sperre zählt sie also zusammen.

## Aktualisieren

```bash
docker compose pull restore-ui && docker compose up -d restore-ui
```

Unten auf der Seite steht die laufende Version, z. B. `Restore UI v1.2.0 · Build 8f4d0ac · 2026-12-11`.
Jede Version gibt es auch als festes Tag, z. B. `ghcr.io/tommes4711/minecraft-restore-ui:1.2.0`. Siehe [Changelog](CHANGELOG.md).

## Unraid

Mit dem Compose-Manager-Plugin den Dienst in den Stack eintragen und „Compose Up" drücken. Die Labels `net.unraid.docker.icon` und
`net.unraid.docker.webui` (siehe Beispieldatei) setzen Icon und WebUI-Link.

## Bauen und testen

```bash
docker build -t minecraft-restore-ui .
pip install flask && python -I tests/test_app.py
```

Die Tests starten die echte App gegen ein Fake-`docker`-Kommando und temporäre Ordner. Sie decken Login, CSRF, Pfad-Tricks, kaputte Archive,
die Reihenfolge beim Stoppen und Starten, Rollback, Aufräumen und die Sprachen ab.

## Keine Verbindung zu Mojang

Das ist ein inoffizielles Community-Projekt, ohne Verbindung zu Mojang, Microsoft oder den itzg-Projekten.
„Minecraft" ist eine Marke von Mojang Synergies AB. Die Optik ist eigenes Pixel-Styling und nutzt keine Spielinhalte.

## Lizenz

[MIT](LICENSE). Die eingebaute Schrift VT323 steht unter der [SIL Open Font License](static/VT323-OFL-LICENSE.txt).
