"""Shrinkarr: Weboberfläche, API und Zeitplan."""
import base64
import json
import os
import secrets
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import arr, bins, db, engine

VERSION = "0.7.4"
STATIC = os.path.join(os.path.dirname(__file__), "static")
WEB_USER, WEB_PASS = os.environ.get("WEB_USER", ""), os.environ.get("WEB_PASS", "")
_stop = threading.Event()


def _tick(last_day):
    """Ein Durchgang des Zeitplans. Liefert den Tag des letzten vollen Laufs zurück."""
    try:
        bins.protect()
    except Exception as e:  # darf den Zeitplan nicht aufhalten
        db.log("warn", "", "", f"Papierkorb verstecken: {type(e).__name__}: {e}")
    cfg = db.settings()
    now = datetime.now()
    if cfg["auto_enabled"] and now.strftime("%H:%M") >= cfg["run_at"] and last_day != now.strftime("%F") \
            and now.strftime("%H:%M") < _plus_hour(cfg["run_at"]):
        last_day = now.strftime("%F")
        engine.run()
    elif not engine.STATUS["running"] and db.items("state='geladen'"):
        engine.track_all(cfg)
    return last_day


def _scheduler():
    """Jede Minute: Papierkorb vor Emby verstecken, offene Downloads nachverfolgen; einmal täglich ein voller Lauf."""
    last_day = ""
    while not _stop.wait(60):
        try:
            last_day = _tick(last_day)
        except Exception as e:  # Zeitplan am Leben halten
            db.log("warn", "", "", f"Zeitplan: {type(e).__name__}: {e}")


def _plus_hour(hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return "24:00" if h >= 23 else f"{h + 1:02d}:{m:02d}"


@asynccontextmanager
async def lifespan(_app):
    db.init()
    threading.Thread(target=_scheduler, daemon=True).start()
    yield
    _stop.set()


app = FastAPI(title="Shrinkarr", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None)


@app.middleware("http")
async def auth(request: Request, call_next):
    if WEB_USER and request.url.path != "/api/health":
        try:
            scheme, token = request.headers.get("authorization", "").split(" ", 1)
            user, _, pw = base64.b64decode(token).decode().partition(":")
            ok = scheme.lower() == "basic" and secrets.compare_digest(user, WEB_USER) \
                and secrets.compare_digest(pw, WEB_PASS)
        except Exception:
            ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Shrinkarr"'})
    return await call_next(request)


@app.exception_handler(arr.ArrError)
async def arr_error(_request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=502)


def _public(item):
    for key in ("cand", "rejected", "old_files"):
        try:
            item[key] = json.loads(item[key]) if item[key] else None
        except ValueError:
            item[key] = None
    return item


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


@app.get("/api/status")
def status():
    c = db.conn()
    counts = {r["state"]: r["n"] for r in c.execute("SELECT state, COUNT(*) n FROM items GROUP BY state")}
    row = c.execute("SELECT COALESCE(SUM(saved),0) saved, COALESCE(SUM(old_size),0) before FROM items "
                    "WHERE state IN ('importiert','warnung') AND kind='shrink'").fetchone()
    up = c.execute("SELECT COUNT(*) n, COALESCE(SUM(-saved),0) grown FROM items "
                   "WHERE state IN ('importiert','warnung') AND kind='upgrade'").fetchone()
    rc = c.execute("SELECT COUNT(*) n, COALESCE(SUM(-saved),0) grown FROM items "
                   "WHERE state IN ('importiert','warnung') AND kind='recode'").fetchone()
    ge = c.execute("SELECT COUNT(*) n FROM items WHERE state IN ('importiert','warnung') AND kind='german'").fetchone()
    fo = c.execute("SELECT COUNT(*) n, COALESCE(SUM(foreign_n),0) files FROM items WHERE foreign_n > 0").fetchone()
    pot = c.execute("SELECT COALESCE(SUM(json_extract(cand,'$.size')),0) cand, COALESCE(SUM(cur_size),0) cur "
                    "FROM items WHERE state='vorschlag' AND kind='shrink'").fetchone()
    lib = c.execute("SELECT COALESCE(SUM(cur_size),0) size, COUNT(*) n, COALESCE(SUM(eligible),0) el FROM items").fetchone()
    cfg = db.settings()
    return {"version": VERSION, **engine.STATUS, "counts": counts, "saved": row["saved"], "before": row["before"],
            "proposed_savings": pot["cur"] - pot["cand"], "library": lib["size"], "titles": lib["n"],
            "eligible": lib["el"], "upgraded": up["n"], "grown": up["grown"],
            "recoded": rc["n"], "recode_grown": rc["grown"], "german_fixed": ge["n"],
            "foreign_titles": fo["n"], "foreign_files": fo["files"], "dry_run": cfg["dry_run"], "auto_enabled": cfg["auto_enabled"],
            "run_at": cfg["run_at"],
            "configured": {s: arr.enabled(s) for s in ("radarr", "sonarr")}}


SORTS = {"potenzial": "cur_size - floor_size DESC", "groesse": "cur_size DESC",
         "groesse_auf": "cur_size ASC", "bitrate": "kbps DESC", "titel": "title COLLATE NOCASE", "neu": "updated DESC"}


@app.get("/api/items")
def list_items(state: str = "", system: str = "", q: str = "", sort: str = "", limit: int = 300):
    where, args = ["1=1"], []
    if state == "offen":
        where.append("eligible=1 AND kind='shrink' AND state IN ('neu','kein_treffer')")
    elif state == "aufwerten":
        where.append("eligible=1 AND kind='upgrade' AND state IN ('neu','kein_treffer')")
    elif state == "deutsch":
        where.append("foreign_n > 0 AND state IN ('neu','kein_treffer')")
    elif state == "av1":
        where.append("eligible=1 AND kind='recode' AND state IN ('neu','kein_treffer')")
    elif state == "fertig":
        where.append("state IN ('importiert','warnung')")
    elif state == "ruht":
        where.append("eligible=0 AND state IN ('neu','kein_treffer')")
    elif state:
        where.append("state=?")
        args.append(state)
    if system:
        where.append("system=?")
        args.append(system)
    if q:
        where.append("title LIKE ?")
        args.append(f"%{q}%")
    order = SORTS.get(sort) or (SORTS["neu"] if state in ("fertig", "geladen", "fehler") else SORTS["potenzial"])
    rows = db.items(" AND ".join(where), args, f"{order} LIMIT {max(1, min(int(limit), 1000))}")
    return [_public(r) for r in rows]


def _item(item_id):
    it = db.item(item_id)
    if not it:
        raise HTTPException(404, "Titel nicht gefunden")
    return it


@app.post("/api/items/{item_id}/search")
def item_search(item_id: int):
    it = _item(item_id)
    if it["state"] == "geladen":
        raise HTTPException(409, "Download läuft bereits")
    cfg = db.settings()
    engine.search(it, cfg, cfg["max_searches"])
    return _public(db.item(item_id))


@app.post("/api/items/{item_id}/grab")
def item_grab(item_id: int):
    it = _item(item_id)
    if it["state"] == "geladen":
        raise HTTPException(409, "Download läuft bereits")
    engine.grab(it, db.settings())
    return _public(db.item(item_id))


@app.post("/api/items/{item_id}/exclude")
def item_exclude(item_id: int):
    it = _item(item_id)
    if it["state"] == "geladen":
        raise HTTPException(409, "Download läuft bereits")
    db.update_item(item_id, state="ausgeschlossen", cand="", note="von Hand ausgeschlossen")
    return _public(db.item(item_id))


@app.post("/api/items/{item_id}/reset")
def item_reset(item_id: int):
    _item(item_id)
    db.update_item(item_id, state="neu", cand="", rejected="", note="", last_search=0, grab_ts=0, blocked_ts=0, forced=0)
    return _public(db.item(item_id))


@app.post("/api/items/{item_id}/retry-import")
def item_retry_import(item_id: int):
    """Fehlgeschlagenen Import erneut versuchen, ohne neu zu laden (der Download liegt noch in der Warteschlange)."""
    it = _item(item_id)
    if it["state"] != "fehler" or not it["grab_ts"]:
        raise HTTPException(409, "Nur für geladene Titel mit Importfehler")
    db.update_item(item_id, state="geladen", forced=0, blocked_ts=1, note="Import wird erneut versucht")
    return _public(db.item(item_id))


@app.post("/api/reset")
def reset_state(state: str = "kein_treffer"):
    """Alle Titel eines Zustands zurück auf 'neu', z. B. nach geänderten Regeln."""
    if state not in ("kein_treffer", "vorschlag", "fehler"):
        raise HTTPException(422, "Nur kein_treffer, vorschlag oder fehler")
    cur = db.conn().execute("UPDATE items SET state='neu', cand='', rejected='', note='', last_search=0 WHERE state=?",
                            (state,))
    return {"reset": cur.rowcount}


@app.post("/api/run")
def run(background: BackgroundTasks, scan_only: bool = False):
    if engine.STATUS["running"]:
        raise HTTPException(409, "Lauf läuft bereits")
    background.add_task(engine.run, scan_only)
    return {"started": True}


# Einstellungen, die an der Auswahl eines Releases nichts ändern
NEUTRAL = {"radarr_url", "radarr_api_key", "sonarr_url", "sonarr_api_key", "dry_run", "auto_enabled", "run_at",
           "max_searches", "max_grabs", "max_active", "cooldown_days", "require_recycle_bin", "force_import",
           "import_wait_min", "give_up_hours", "exclude_tag", "german_ep_per_run"}


@app.get("/api/settings")
def get_settings():
    cfg = db.settings()
    for k in db.SECRET:
        cfg[k + "_set"] = bool(cfg.pop(k))
    return cfg


@app.put("/api/settings")
async def put_settings(request: Request):
    body = await request.json()
    run_at = str(body.get("run_at", "00:00"))
    try:
        time.strptime(run_at, "%H:%M")
    except ValueError:
        raise HTTPException(422, "Uhrzeit bitte als HH:MM")
    if str(body.get("upgrade_target", "1080")) not in ("720", "1080", "2160"):
        raise HTTPException(422, "Zielauflösung: 720, 1080 oder 2160")
    for k in ("recode_max_gb", "recode_ep_max_gb", "german_max_gb", "german_ep_max_gb"):
        if k in body and float(body[k]) <= 0:
            raise HTTPException(422, "Größenbereich muss größer als 0 sein")
    for lo, hi in (("upgrade_min_gb", "upgrade_max_gb"), ("upgrade_ep_min_gb", "upgrade_ep_max_gb")):
        if lo in body and hi in body and not 0 <= float(body[lo]) < float(body[hi]):
            raise HTTPException(422, "Größenbereich: Minimum muss kleiner als Maximum sein")
    for k in ("min_savings_pct", "max_savings_pct"):
        if k in body and not 1 <= int(body[k]) <= 95:
            raise HTTPException(422, "Ersparnis-Grenzen müssen zwischen 1 und 95 % liegen")
    before = db.settings()
    try:
        db.save_settings(body)
    except (TypeError, ValueError):
        raise HTTPException(422, "Ungültiger Wert")
    after = db.settings()
    if any(before[k] != after[k] for k in after if k not in NEUTRAL):
        # Regeln geändert: alte Vorschläge passen nicht mehr und werden neu gesucht
        db.conn().execute("UPDATE items SET state='neu', cand='', rejected='', note='' WHERE state='vorschlag'")
    return get_settings()


@app.post("/api/test/{system}")
def test(system: str):
    if system not in ("radarr", "sonarr"):
        raise HTTPException(404)
    return arr.test(system)


@app.get("/api/events")
def events(limit: int = 200):
    rows = db.conn().execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 1000)),))
    return [dict(r) for r in rows]


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"), headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")
