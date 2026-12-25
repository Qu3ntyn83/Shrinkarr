"""Papierkorb-Ordner vor Emby verstecken.

Liegt der Papierkorb von Radarr/Sonarr innerhalb der Medienbibliothek, liest Emby ihn mit ein und zeigt ersetzte
Fassungen doppelt. Emby überspringt einen Ordner, in dem `.ignore` (bis 4.8, auch Jellyfin) bzw. `.embyignore` mit
dem Inhalt `*` (ab 4.9) liegt. Radarr/Sonarr räumen im Papierkorb alles weg, was älter ist als ihre Aufbewahrungsfrist,
also auch diese Dateien. Deshalb werden sie hier nicht einmalig angelegt, sondern laufend frisch gehalten.

Aktiv ist nur, was über RADARR_BIN, SONARR_BIN oder EXTRA_BIN eingebunden wurde (siehe docker-compose.yml).
"""
import os
import time

from . import db

ROOT = "/bins"
SLOTS = {"radarr": "RADARR_BIN", "sonarr": "SONARR_BIN", "extra": "EXTRA_BIN"}
FILES = {".ignore": "", ".embyignore": "*\n"}
MAX_AGE = 12 * 3600          # deutlich unter der kleinsten Aufbewahrungsfrist von Radarr/Sonarr (1 Tag)
_last = {}                   # je Ordner der zuletzt gemeldete Zustand, damit das Protokoll nicht jede Minute wächst


def _ensure(folder):
    """Legt fehlende oder falsch befüllte Dateien an und frischt alte auf. Liefert True, wenn etwas angelegt wurde."""
    created = False
    for name, content in FILES.items():
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as fh:
                ok = fh.read() == content
        except FileNotFoundError:
            ok = False
        if not ok:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(content)
            created = True
        elif time.time() - os.path.getmtime(path) > MAX_AGE:
            os.utime(path, None)
    return created


def protect():
    for slot, env in SLOTS.items():
        host = os.environ.get(env, "").strip()
        if not host:
            continue
        system = "" if slot == "extra" else slot
        folder = os.path.join(ROOT, slot)
        try:
            if not os.path.isdir(folder):
                raise FileNotFoundError(f"{folder} ist nicht eingebunden")
            created = _ensure(folder)
        except OSError as e:
            if _last.get(slot) != "fehler":
                db.log("warn", system, "", f"Papierkorb {host} lässt sich nicht vor Emby verstecken: "
                                           f"{e.strerror or e} (Einbindung und Schreibrecht prüfen)")
            _last[slot] = "fehler"
            continue
        if created or _last.get(slot) == "fehler":
            db.log("info", system, "", f"Papierkorb {host} vor Emby versteckt (.ignore, .embyignore)")
        _last[slot] = "ok"
