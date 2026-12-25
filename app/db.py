"""SQLite-Ablage: Einstellungen, Titel und Protokoll."""
import json
import os
import sqlite3
import threading
import time

from .rules import DEFAULT_FLOORS

DATA_DIR = os.environ.get("DATA_DIR", "/data")
_local = threading.local()

DEFAULTS = {
    "radarr_url": "", "radarr_api_key": "", "sonarr_url": "", "sonarr_api_key": "",
    "dry_run": True,                # Testlauf: nur Vorschläge, nichts laden
    "auto_enabled": True,           # täglicher Lauf
    "run_at": "02:30",
    "max_searches": 20,             # Indexer-Suchen je Lauf
    "max_grabs": 5,                 # neue Downloads je Lauf
    "max_active": 3,                # gleichzeitig offene Shrinkarr-Downloads
    "min_savings_pct": 25,
    "max_savings_pct": 90,
    "min_abs_savings_mb": 500,
    "min_size_gb": 3,               # kleinere Filme/Staffeln gar nicht anfassen
    "quality_mode": "same_tier",    # same_tier | same_quality | same_resolution
    "language_mode": "german",      # german | keep | any
    "prefer_usenet": True,          # gibt es ein zulässiges Usenet-Release, gewinnt es auch gegen einen kleineren Torrent
    "prefer_german": True,          # gibt es ein zulässiges deutsches Release, gewinnt es auch gegen ein kleineres anderes
    "min_seeders": 3,
    "skip_2160": False,
    "allow_av1": False,             # AV1 können viele Abspielgeräte nicht direkt wiedergeben
    "hdr_guard": True,              # kein HDR-/Dolby-Vision-Release, wenn die vorhandene Datei SDR ist
    "exclude_tag": "no-shrink",
    "cooldown_days": 30,            # so lange nach "kein Treffer" nicht erneut suchen
    "require_recycle_bin": True,
    "force_import": True,           # blockierten Import per manuellem Import durchsetzen
    "import_wait_min": 15,
    "give_up_hours": 72,
    "floors": DEFAULT_FLOORS,
    # Aufwerten: Titel unter der Zielauflösung durch das kleinste Release in Zielauflösung ersetzen
    "upgrade_enabled": False,
    "upgrade_target": "1080",       # 720 | 1080 | 2160
    "upgrade_min_gb": 2.0,          # je Film
    "upgrade_max_gb": 10.0,
    "upgrade_ep_min_gb": 0.5,       # je Folge
    "upgrade_ep_max_gb": 3.0,
    # Codec-Ersatz: vorhandene AV1-Dateien gegen das kleinste H.264/H.265-Release gleicher Auflösung tauschen
    "recode_enabled": False,
    "recode_max_gb": 12.0,          # je Film
    "recode_ep_max_gb": 3.0,        # je Folge
    # Deutsch nachziehen: Filme und Folgen ohne deutsche Tonspur durch deutsche Releases ersetzen
    "german_enabled": False,
    "german_movies": True,          # auch Filme, nicht nur Serien
    "german_max_gb": 15.0,          # je Film
    "german_ep_max_gb": 4.0,        # je Folge
    "german_ep_per_run": 10,        # höchstens so viele Einzelfolgen je Staffel und Lauf suchen
}
SECRET = ("radarr_api_key", "sonarr_api_key")


def conn():
    c = getattr(_local, "c", None)
    if c is None:
        os.makedirs(DATA_DIR, exist_ok=True)
        c = sqlite3.connect(os.path.join(DATA_DIR, "shrinkarr.db"), timeout=30, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        _local.c = c
    return c


def init():
    c = conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS items (
        id INTEGER PRIMARY KEY, system TEXT NOT NULL, ref TEXT NOT NULL, title TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'neu', eligible INTEGER NOT NULL DEFAULT 0, skip_reason TEXT DEFAULT '',
        cur_size INTEGER DEFAULT 0, quality TEXT DEFAULT '', quality_id INTEGER, resolution INTEGER DEFAULT 0,
        codec TEXT DEFAULT '', runtime_sec INTEGER DEFAULT 0, floor_size INTEGER DEFAULT 0, kbps INTEGER DEFAULT 0,
        last_search REAL DEFAULT 0, cand TEXT DEFAULT '', rejected TEXT DEFAULT '',
        old_size INTEGER DEFAULT 0, old_files TEXT DEFAULT '', new_size INTEGER DEFAULT 0, saved INTEGER DEFAULT 0,
        grab_ts REAL DEFAULT 0, blocked_ts REAL DEFAULT 0, forced INTEGER DEFAULT 0,
        note TEXT DEFAULT '', updated REAL DEFAULT 0,
        UNIQUE(system, ref));
    CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ts REAL, level TEXT, system TEXT, title TEXT, msg TEXT);
    """)
    cols = {r["name"] for r in c.execute("PRAGMA table_info(items)")}
    if "source" not in cols:            # ab 0.2.0
        c.execute("ALTER TABLE items ADD COLUMN source TEXT DEFAULT ''")
    if "kind" not in cols:              # ab 0.3.0
        c.execute("ALTER TABLE items ADD COLUMN kind TEXT DEFAULT 'shrink'")
        c.execute("ALTER TABLE items ADD COLUMN episodes INTEGER DEFAULT 1")
    if "langs" not in cols:             # ab 0.6.0; NULL = noch nicht aus den Tonspuren ermittelt
        c.execute("ALTER TABLE items ADD COLUMN langs TEXT")
        c.execute("ALTER TABLE items ADD COLUMN foreign_n INTEGER DEFAULT 0")


def get(key):
    row = conn().execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
    return json.loads(row["v"]) if row else DEFAULTS[key]


def settings():
    out = dict(DEFAULTS)
    for row in conn().execute("SELECT k, v FROM settings"):
        if row["k"] in DEFAULTS:
            out[row["k"]] = json.loads(row["v"])
    return out


def save_settings(values):
    for k, v in values.items():
        if k not in DEFAULTS:
            continue
        if k in SECRET and not v:      # leeres Feld = Schlüssel behalten
            continue
        want = type(DEFAULTS[k])
        if want is bool:
            v = bool(v)
        elif want is int:
            v = int(v)
        elif want is float:
            v = float(v)
        elif want is str:
            v = str(v).strip()
        elif want is dict and not isinstance(v, dict):
            continue
        conn().execute("INSERT INTO settings(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                       (k, json.dumps(v)))


def log(level, system, title, msg):
    conn().execute("INSERT INTO events(ts, level, system, title, msg) VALUES(?,?,?,?,?)",
                   (time.time(), level, system, title, msg))
    conn().execute("DELETE FROM events WHERE id < (SELECT MAX(id) FROM events) - 3000")


def upsert_item(system, ref, **fields):
    fields["updated"] = time.time()
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    sets = ", ".join(f"{k}=excluded.{k}" for k in fields)
    conn().execute(f"INSERT INTO items(system, ref, {cols}) VALUES(?, ?, {marks}) "
                   f"ON CONFLICT(system, ref) DO UPDATE SET {sets}", (system, ref, *fields.values()))


def update_item(item_id, **fields):
    fields["updated"] = time.time()
    sets = ", ".join(f"{k}=?" for k in fields)
    conn().execute(f"UPDATE items SET {sets} WHERE id=?", (*fields.values(), item_id))


def item(item_id):
    row = conn().execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    return dict(row) if row else None


def items(where="1=1", args=(), order="id"):
    return [dict(r) for r in conn().execute(f"SELECT * FROM items WHERE {where} ORDER BY {order}", args)]
