# Shrinkarr

Verkleinert eine von Radarr und Sonarr verwaltete Bibliothek, indem es zu vorhandenen Filmen und Staffeln **kleinere Releases gleicher Auflösung und gleichwertiger Quelle** sucht, lädt und die alte Datei ersetzen lässt. Es wird nichts neu kodiert. Die Arbeit erledigen Radarr, Sonarr und der Download-Client; Shrinkarr entscheidet nur, was sich lohnt.

> Arbeitsname. Unter `dan6erbond/shrinkarr` gibt es bereits ein anderes Projekt gleichen Namens (qBittorrent-Aufräumer). Vor einer Veröffentlichung umbenennen.

## Was es tut

1. **Einlesen:** Filme aus Radarr, Staffeln aus Sonarr, jeweils mit Größe, Laufzeit, Qualitätsstufe.
2. **Aussortieren:** Was unter der Mindestgröße liegt, das Ausschluss-Tag trägt, unvollständig ist oder schon nah an der Mindestbitrate liegt, wird nie gesucht.
3. **Suchen:** Für die Titel mit dem größten Abstand zur Mindestbitrate fragt es über Radarr/Sonarr die Indexer ab (begrenzt je Lauf).
4. **Auswählen:** kleinstes Release, das alle Regeln erfüllt (siehe unten).
5. **Laden:** Übergabe an Radarr/Sonarr, die wie gewohnt herunterladen und importieren. Die alte Datei wandert in deren Papierkorb.
6. **Prüfen:** Nach dem Import kontrolliert Shrinkarr Größe, Mindestbitrate und Tonspur. Abweichungen stehen unter „Ersetzt“ mit dem Vermerk „prüfen“.

Serien werden **staffelweise** über Staffelpakete ersetzt, nie über Einzelfolgen. Specials (Staffel 0) und unvollständige Staffeln bleiben unberührt.

## Regeln für ein Ersatz-Release

| Regel | Standard |
| --- | --- |
| Qualität | gleiche Auflösung; Quelle BluRay oder WEB-DL, nie schlechter als die Vorlage (Remux → BluRay-Encode ist erlaubt, BluRay → HDTV nicht). Umschaltbar auf „exakt gleiche Stufe“ |
| Sprache | deutsche Tonspur (Sprache laut Radarr/Sonarr oder `German`/`Deutsch` im Titel); `Subbed`/`OmU` fällt raus |
| Mindestersparnis | 25 % und 500 MB |
| Höchstersparnis | 90 % (darunter gilt ein Release als verdächtig klein) |
| Mindestbitrate | je Auflösung und Codec, Tabelle in den Einstellungen (1080p: H.264 4500, H.265 2500, AV1 2000 kbit/s) |
| Wiedergabe | kein AV1 (abschaltbar), kein HDR/Dolby Vision für SDR-Vorlagen, kein Ton aus Mitschnitten (MD/LD) |
| Torrents | mindestens 3 Seeder |
| Ablehnungen von Radarr/Sonarr | übergangen wird nur „ist kein Upgrade“; Blocklist, Warteschlange, Indexer-Regeln usw. gelten weiter |

Die Mindestbitrate ist der eigentliche Qualitätsregler. „Gleiche Qualitätsstufe“ sagt nur etwas über Quelle und Auflösung, nicht über die Bildqualität. Wer vorsichtiger sein will, hebt die Werte an.

## Aufwerten (optional, standardmäßig aus)

Titel unter der Zielauflösung (Standard 1080p) werden nicht verkleinert, sondern durch das **kleinste Release in Zielauflösung** ersetzt, das im gewählten Größenbereich liegt (Film: 2 bis 10 GB, Serien: 0,5 bis 3 GB je Folge). Quelle mindestens WEB-DL, Sprache und Mindestbitrate wie beim Verkleinern. Ist Aufwerten an, bekommt es die Hälfte der Suchen je Lauf. Lässt das Qualitätsprofil in Radarr/Sonarr die Zielstufe nicht zu, wird nichts geladen.

## Deutsch nachziehen (optional, standardmäßig aus)

Bereinigt gemischt geladene Bibliotheken: Folgen, Staffeln und (abschaltbar) Filme **ohne deutsche Tonspur** werden durch deutsche Releases ersetzt. Maßgeblich sind die echten Tonspuren der Dateien, nicht der Dateiname.

- Fehlt Deutsch in der ganzen Staffel, wird zuerst ein deutsches Staffelpaket gesucht.
- Sonst, und wenn es kein Paket gibt, wird **folgenweise** gesucht; Folgen mit deutscher Tonspur bleiben unangetastet.
- Jede Folge kostet eine Indexer-Suche. Reicht das Kontingent eines Laufs nicht, macht der nächste weiter.
- Gleiche Auflösung, Quelle nicht schlechter, kleinstes Release über der Mindestbitrate bis zur Obergrenze (Film 15 GB, Folge 4 GB). Mit „vorhandene Sprachen erhalten“ muss es ein DL-Release sein.
- Doppelfolgen in einer Datei werden nicht automatisch ersetzt.

## AV1 ersetzen (optional, standardmäßig aus)

Vorhandene AV1-Dateien werden gegen das **kleinste H.264- oder H.265-Release gleicher Auflösung** getauscht (Film höchstens 12 GB, Serien höchstens 3 GB je Folge; Untergrenze ist die Mindestbitrate). Quelle nicht schlechter als die Vorlage. Bevorzugt das Qualitätsprofil in Radarr/Sonarr AV1 über Custom Formats, holt es AV1 später womöglich zurück; dann AV1 dort abwerten.

## Sicherheitsnetze

- **Testlauf** ist beim ersten Start aktiv: Shrinkarr sammelt nur Vorschläge. Erst nach dem Abschalten in den Einstellungen lädt es selbst.
- **Papierkorb-Pflicht:** Ohne eingerichteten Papierkorb in Radarr/Sonarr (Einstellungen → Medienverwaltung) wird nichts geladen.
- **Grenzen je Lauf:** 20 Suchen, 5 Downloads, höchstens 3 offene Downloads gleichzeitig.
- **Abklingzeit:** Nach „kein Treffer“ wird derselbe Titel 30 Tage nicht erneut gesucht. Ersetzte Titel werden nie wieder angefasst.
- **Ausschluss:** Tag `no-shrink` in Radarr/Sonarr oder Knopf „Ausschließen“.
- **Blockierter Import:** Verweigert Radarr/Sonarr den Import, weil die neue Datei kein Upgrade ist, setzt Shrinkarr ihn nach 15 Minuten per manuellem Import durch. Abschaltbar.

## Papierkorb vor Emby verstecken (optional)

Liegt der Papierkorb von Radarr/Sonarr innerhalb der Medienbibliothek, liest Emby ihn mit ein und zeigt ersetzte Fassungen doppelt. Trägt man die Ordner in `.env` ein, legt Shrinkarr darin `.ignore` (Emby bis 4.8, Jellyfin) und `.embyignore` mit dem Inhalt `*` (Emby ab 4.9) an:

```
RADARR_BIN=/opt/mediarr/filme/!Trash!
SONARR_BIN=/opt/mediarr/serien/!Trash!
EXTRA_BIN=/opt/mediarr/serien/!Aufraeumen!
```

Danach `docker compose up -d`. Angegeben wird der Pfad auf dem Docker-Host, nicht der aus Radarr/Sonarr.

- Geprüft wird jede Minute. Radarr/Sonarr löschen im Papierkorb alles, was älter ist als ihre Aufbewahrungsfrist, also auch diese beiden Dateien; Shrinkarr frischt sie deshalb auf und legt sie nach „Papierkorb leeren“ neu an.
- Nur diese Ordner sind eingebunden, sonst sieht der Container von der Bibliothek weiterhin nichts.
- Ob es geklappt hat, steht im Protokoll. Fehlt das Schreibrecht, steht dort eine Warnung.
- Emby übernimmt die Änderung erst beim nächsten Bibliotheks-Scan (Geplante Aufgaben → Medienbibliothek scannen).

## Installation

```bash
sudo bash deploy/setup-d-dock-03.sh
```

Das Skript legt `/opt/shrinkarr` an, baut das Image, startet den Container und wartet, bis er antwortet. Erneut ausgeführt aktualisiert es den Code; `data/` und `.env` bleiben erhalten.

Danach in der Weboberfläche (`http://<host>:8586`) unter **Einstellungen** Radarr und Sonarr eintragen, **Testen**, dann **Nur einlesen**.

Von Hand:

```bash
cp .env.example .env
docker compose up -d --build
```

## Betrieb

- Daten: `./data/shrinkarr.db` (SQLite, enthält die API-Keys). Liegt im VM-Backup; keine weiteren Daten.
- Anmeldung: optional `WEB_USER`/`WEB_PASS` in `.env` (HTTP Basic). Ohne Anmeldung nur intern betreiben.
- Updates: Image wird lokal gebaut, daher kein automatisches Update. Neuer Stand: Setup-Skript erneut ausführen.
- Rückbau: `cd /opt/shrinkarr && sudo docker compose down && sudo rm -rf /opt/shrinkarr`

## Grenzen

- Geprüft gegen eine nachgebildete Radarr-/Sonarr-API (`tests/mock_arr.py`), **nicht** gegen echte Instanzen. Erste Läufe im Testlauf beobachten.
- Die Tonspur-Prüfung nach dem Import stützt sich auf die Angaben von Radarr/Sonarr. Fehlen sie, gibt es keine Warnung.
- HDR, Dolby Vision und Tonformate werden nicht verglichen. Ein kleineres Release kann Atmos gegen AC3 tauschen.
- Erlaubt das Qualitätsprofil Upgrades über Custom-Format-Punkte, kann Radarr/Sonarr später wieder ein größeres Release holen.

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest -q tests
```

## Unterstützen

[Buy me a coffee](https://buymeacoffee.com/quentyn83)

## Lizenz

MIT
