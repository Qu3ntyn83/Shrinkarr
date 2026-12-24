"""Ablauf: Bibliothek einlesen, Ersatz suchen, laden, Import nachverfolgen und prüfen."""
import json
import re
import threading
import time
from collections import Counter

from . import arr, db, rules

LOCK = threading.Lock()
STATUS = {"running": False, "step": "", "last_run": 0, "last_result": ""}
OPEN = ("neu", "kein_treffer", "vorschlag")
_GER_AUDIO = re.compile(r"(?<![a-z])(ger|deu|de|german|deutsch)(?![a-z])", re.I)
GB = 1024 ** 3


# ---------- Bibliothek einlesen ----------

def _resolution(quality_res, media_res):
    if quality_res:
        return int(quality_res)
    try:
        width = int(str(media_res).lower().split("x")[0])
    except (ValueError, IndexError):
        return 0
    return 2160 if width >= 3000 else 1080 if width >= 1700 else 720 if width >= 1100 else 480


def _skip_reason(size, runtime, resolution, tagged, cfg):
    if tagged:
        return f"Tag {cfg['exclude_tag']}"
    if runtime <= 0:
        return "Laufzeit unbekannt"
    if cfg["skip_2160"] and rules.res_bucket(resolution) == "2160":
        return "4K ausgenommen"
    if size < cfg["min_size_gb"] * GB:
        return "unter Mindestgröße"
    if size * (1 - cfg["min_savings_pct"] / 100) < rules.lowest_floor_bytes(runtime, resolution, cfg["floors"]):
        return "schon nah an der Mindestbitrate"
    return ""


def _store_scan(system, ref, title, size, q, resolution, codec, runtime, tagged, cfg, complete=True):
    reason = _skip_reason(size, runtime, resolution or 480, tagged, cfg) if complete else "Staffel unvollständig"
    db.upsert_item(system, ref, title=title, cur_size=size, quality=q.get("name", ""), quality_id=q.get("id"),
                   resolution=resolution, codec=codec, runtime_sec=runtime, source=q.get("source") or "",
                   floor_size=rules.lowest_floor_bytes(runtime, resolution or 1080, cfg["floors"]) if runtime else 0,
                   kbps=int(size * 8 / runtime / 1000) if runtime else 0,
                   eligible=0 if reason else 1, skip_reason=reason)


def scan(system, cfg):
    tag = arr.excluded_tag_id(system, cfg["exclude_tag"])
    seen = set()
    if system == "radarr":
        for m in arr.get("radarr", "/movie"):
            f = m.get("movieFile")
            if not (m.get("hasFile") and f):
                continue
            mi = f.get("mediaInfo") or {}
            q = rules.quality_of(f)
            runtime = rules.parse_runtime(mi.get("runTime")) or int(m.get("runtime") or 0) * 60
            ref = str(m["id"])
            seen.add(ref)
            title = f"{m.get('title', '?')} ({m.get('year')})" if m.get("year") else m.get("title", "?")
            _store_scan("radarr", ref, title, int(f.get("size") or 0), q,
                        _resolution(q["resolution"], mi.get("resolution")), rules.codec_of(mi.get("videoCodec")),
                        runtime, tag in (m.get("tags") or []), cfg)
    else:
        known = {i["ref"]: i for i in db.items("system='sonarr'")}
        for s in arr.get("sonarr", "/series"):
            for season in s.get("seasons") or []:
                st = season.get("statistics") or {}
                n = int(st.get("episodeFileCount") or 0)
                if not season.get("seasonNumber") or not n:
                    continue
                ref = f"{s['id']}:{season['seasonNumber']}"
                seen.add(ref)
                old = known.get(ref) or {}
                _store_scan("sonarr", ref, f"{s.get('title', '?')} – Staffel {season['seasonNumber']}",
                            int(st.get("sizeOnDisk") or 0),
                            {"name": old.get("quality", ""), "id": old.get("quality_id"), "source": old.get("source", "")},
                            old.get("resolution") or 0, old.get("codec") or "",
                            int(s.get("runtime") or 0) * 60 * n, tag in (s.get("tags") or []), cfg,
                            complete=n >= int(st.get("totalEpisodeCount") or 0))
    for it in db.items("system=?", (system,)):
        if it["ref"] not in seen and it["state"] in OPEN:
            db.conn().execute("DELETE FROM items WHERE id=?", (it["id"],))
    return len(seen)


# ---------- Suchen ----------

def _season_files(item):
    sid, season = (int(x) for x in item["ref"].split(":"))
    files = [f for f in arr.get("sonarr", "/episodefile", seriesId=sid) if f.get("seasonNumber") == season]
    return sid, season, files


def _lang_names(obj):
    return [l.get("name") for l in obj.get("languages") or [] if isinstance(l, dict) and l.get("name")]


def _prepare(item, cfg):
    """Aktuellen Stand genau holen. Gibt den Kontext für rules.choose zurück oder None, wenn nichts zu tun ist."""
    if item["system"] == "radarr":
        m = arr.get("radarr", f"/movie/{item['ref']}")
        f = m.get("movieFile") or {}
        ctx = {"cur_size": int(f.get("size") or 0), "quality_id": item["quality_id"],
               "resolution": item["resolution"], "runtime_sec": item["runtime_sec"], "source": item["source"],
               "langs": _lang_names(f), "files": [f.get("id")], "params": {"movieId": int(item["ref"])}}
        return ctx if f else None
    sid, season, files = _season_files(item)
    if not files:
        return None
    top = Counter(rules.quality_of(f)["id"] for f in files).most_common(1)[0][0]
    ref_file = next(f for f in files if rules.quality_of(f)["id"] == top)
    q = rules.quality_of(ref_file)
    mi = ref_file.get("mediaInfo") or {}
    resolution = _resolution(q["resolution"], mi.get("resolution"))
    runtimes = [rules.parse_runtime((f.get("mediaInfo") or {}).get("runTime")) for f in files]
    runtime = sum(runtimes) if all(runtimes) else item["runtime_sec"]
    size = sum(int(f.get("size") or 0) for f in files)
    reason = _skip_reason(size, runtime, resolution, False, cfg)
    db.update_item(item["id"], cur_size=size, quality=q["name"], quality_id=q["id"], resolution=resolution,
                   source=q["source"], codec=rules.codec_of(mi.get("videoCodec")), runtime_sec=runtime,
                   floor_size=rules.lowest_floor_bytes(runtime, resolution, cfg["floors"]) if runtime else 0,
                   kbps=int(size * 8 / runtime / 1000) if runtime else 0,
                   eligible=0 if reason else 1, skip_reason=reason)
    if reason:
        return None
    return {"cur_size": size, "quality_id": q["id"], "resolution": resolution, "runtime_sec": runtime,
            "source": q["source"], "langs": _lang_names(ref_file), "season": season, "files": [f["id"] for f in files],
            "params": {"seriesId": sid, "seasonNumber": season}}


def search(item, cfg):
    """Sucht Ersatz. Rückgabe: (Kontext, Release oder None)."""
    ctx = _prepare(item, cfg)
    if ctx is None:
        db.update_item(item["id"], state="neu", cand="", note="aktuell nichts zu verkleinern")
        return None, None
    found = arr.releases(item["system"], **ctx["params"])
    best, why = rules.choose(found, ctx, cfg)
    summary = rules.summarize(why)
    why.sort(key=lambda w: (-w["stage"], -w["size"]))      # Beinahe-Treffer zuerst
    cand = ""
    if best:
        cand = json.dumps({"guid": best["guid"], "indexerId": best["indexerId"], "indexer": best.get("indexer", ""),
                           "title": best["title"], "size": int(best["size"]), "protocol": best.get("protocol", ""),
                           "codec": rules.codec_of(best["title"])})
    db.update_item(item["id"], state="vorschlag" if best else "kein_treffer", cand=cand, last_search=time.time(),
                   rejected=json.dumps(why[:12]), note=f"{len(found)} Releases geprüft" + (f": {summary}" if summary else ""))
    return ctx, best


# ---------- Laden ----------

def grab(item, cfg, ctx=None, release=None):
    """Lädt den Vorschlag. Ohne frischen Suchtreffer wird neu gesucht, weil Sonarr/Radarr Suchergebnisse nur kurz vorhalten."""
    system = item["system"]
    if cfg["require_recycle_bin"] and not arr.recycle_bin(system):
        raise arr.ArrError(f"{system.capitalize()}: kein Papierkorb konfiguriert (Einstellungen → Medienverwaltung). "
                           "Ohne Rückweg lädt Shrinkarr nichts.")
    if release is None:
        ctx, release = search(item, cfg)
        if release is None:
            raise arr.ArrError("Vorschlag nicht mehr verfügbar")
    arr.grab(system, release)
    db.update_item(item["id"], state="geladen", grab_ts=time.time(), blocked_ts=0, forced=0,
                   old_size=ctx["cur_size"], old_files=json.dumps(ctx["files"]), new_size=0, saved=0,
                   note="an den Download-Client übergeben")
    db.log("info", system, item["title"],
           f"Geladen: {release['title']} ({release['size'] / GB:.1f} GB statt {ctx['cur_size'] / GB:.1f} GB)")


# ---------- Nachverfolgen ----------

def _german_audio(files):
    """True/False, oder None wenn Sonarr/Radarr keine Sprachangaben liefern."""
    verdicts = []
    for f in files:
        audio = (f.get("mediaInfo") or {}).get("audioLanguages") or ""
        names = [n.lower() for n in _lang_names(f)]
        if not audio and not names:
            verdicts.append(None)
        else:
            verdicts.append("german" in names or bool(_GER_AUDIO.search(audio.replace("/", " "))))
    if False in verdicts:
        return False
    return None if None in verdicts else True


def _finish(item, files, cfg):
    new_size = sum(int(f.get("size") or 0) for f in files)
    saved = item["old_size"] - new_size
    problems = []
    if saved <= 0:
        problems.append("neue Datei ist nicht kleiner")
    codec = rules.codec_of((files[0].get("mediaInfo") or {}).get("videoCodec"))
    if new_size < 0.9 * rules.floor_bytes(item["runtime_sec"], item["resolution"], codec, cfg["floors"]):
        problems.append("liegt unter der Mindestbitrate")
    if cfg["language_mode"] == "german" and _german_audio(files) is False:
        problems.append("keine deutsche Tonspur erkannt")
    state = "warnung" if problems else "importiert"
    note = ("Bitte prüfen: " + ", ".join(problems) + ". Die alte Datei liegt im Papierkorb."
            if problems else "ersetzt") + (" (Import erzwungen)" if item["forced"] else "")
    db.update_item(item["id"], state=state, new_size=new_size, saved=saved, cur_size=new_size, note=note)
    db.log("warn" if problems else "ok", item["system"], item["title"],
           f"{note} – {saved / GB:.1f} GB gespart" if saved > 0 else note)


def _force_import(item, download_id):
    system = item["system"]
    found = arr.get(system, "/manualimport", downloadId=download_id, filterExistingFiles="false") or []
    files = []
    for f in found:
        other = rules.blocking_rejections({"rejections": [r.get("reason", "") if isinstance(r, dict) else r
                                                           for r in f.get("rejections") or []]})
        entry = {"path": f.get("path"), "quality": f.get("quality"), "languages": f.get("languages"),
                 "releaseGroup": f.get("releaseGroup"), "downloadId": download_id}
        if system == "radarr":
            if not f.get("movie") or str(f["movie"].get("id")) != item["ref"]:
                continue
            entry["movieId"] = f["movie"]["id"]
        else:
            sid = int(item["ref"].split(":")[0])
            if not f.get("series") or f["series"].get("id") != sid or not f.get("episodes"):
                continue
            entry["seriesId"] = sid
            entry["episodeIds"] = [e["id"] for e in f["episodes"]]
        if other:
            raise arr.ArrError("Import blockiert: " + other[0])
        files.append(entry)
    if not files:
        raise arr.ArrError("Import blockiert, keine zuordenbaren Dateien")
    arr.call(system, "POST", "/command", body={"name": "ManualImport", "files": files, "importMode": "auto"})
    db.update_item(item["id"], forced=1, note="Import erzwungen, warte auf Abschluss")
    db.log("info", system, item["title"], f"Blockierten Import durchgesetzt ({len(files)} Datei(en))")


def track(item, cfg, queue):
    system, now = item["system"], time.time()
    old = set(json.loads(item["old_files"] or "[]"))
    if system == "radarr":
        f = (arr.get("radarr", f"/movie/{item['ref']}") or {}).get("movieFile")
        files, replaced = ([f] if f else []), bool(f) and f.get("id") not in old
        mine = [q for q in queue if str(q.get("movieId")) == item["ref"]]
    else:
        sid, season, files = _season_files(item)
        replaced = bool(files) and not old & {f["id"] for f in files}
        mine = [q for q in queue if q.get("seriesId") == sid and q.get("seasonNumber") == season]
    if replaced and not mine:
        return _finish(item, files, cfg)
    failed = [q for q in mine if "fail" in str(q.get("trackedDownloadState", "")).lower()
              or str(q.get("status", "")).lower() == "failed"]
    if failed:
        msg = failed[0].get("errorMessage") or "Download fehlgeschlagen"
        db.update_item(item["id"], state="fehler", note=msg, last_search=now)
        return db.log("warn", system, item["title"], msg)
    blocked = [q for q in mine if str(q.get("trackedDownloadState", "")).lower() in ("importblocked", "importpending")
               and str(q.get("trackedDownloadStatus", "")).lower() != "ok"]
    if blocked:
        if not item["blocked_ts"]:
            return db.update_item(item["id"], blocked_ts=now, note="Import wartet in der Warteschlange")
        if cfg["force_import"] and not item["forced"] and now - item["blocked_ts"] > cfg["import_wait_min"] * 60:
            try:
                _force_import(item, blocked[0].get("downloadId"))
            except arr.ArrError as e:
                db.update_item(item["id"], state="fehler", note=str(e), last_search=now)
                db.log("warn", system, item["title"], str(e))
        return None
    if not mine and now - item["grab_ts"] > cfg["give_up_hours"] * 3600:
        if system == "sonarr" and files and old - {f["id"] for f in files}:
            return _finish(item, files, cfg)   # Staffel nur teilweise ersetzt: abschließen und Ergebnis prüfen
        db.update_item(item["id"], state="fehler", note="Download nie angekommen", last_search=now)
        db.log("warn", system, item["title"], "Download nie angekommen")
    return None


def track_all(cfg):
    for system in ("radarr", "sonarr"):
        pending = db.items("system=? AND state='geladen'", (system,))
        if not pending or not arr.enabled(system):
            continue
        try:
            queue = arr.queue(system)
            for it in pending:
                track(it, cfg, queue)
        except arr.ArrError as e:
            db.log("warn", system, "", f"Nachverfolgung: {e}")


# ---------- Lauf ----------

def candidates(cfg, limit):
    """Reihenfolge: offene Vorschläge zuerst (nur außerhalb des Testlaufs), dann nach größtem Abstand zur Mindestbitrate."""
    cutoff = time.time() - cfg["cooldown_days"] * 86400
    states = "state='neu'" if cfg["dry_run"] else "state IN ('neu','vorschlag')"
    return db.items(f"eligible=1 AND ({states} OR (state IN ('kein_treffer','fehler') AND last_search < ?))",
                    (cutoff,), "state='vorschlag' DESC, CAST(cur_size AS REAL) / MAX(floor_size, 1) DESC "
                    "LIMIT %d" % int(limit))


def run(scan_only=False):
    if not LOCK.acquire(blocking=False):
        return "läuft bereits"
    STATUS.update(running=True, step="Bibliothek einlesen")
    searched = grabbed = proposed = 0
    try:
        cfg = db.settings()
        systems = [s for s in ("radarr", "sonarr") if arr.enabled(s)]
        if not systems:
            raise arr.ArrError("Weder Radarr noch Sonarr eingerichtet")
        for s in systems:
            n = scan(s, cfg)
            db.log("info", s, "", f"{n} {'Filme' if s == 'radarr' else 'Staffeln'} eingelesen")
        track_all(cfg)
        if not scan_only:
            active = len(db.items("state='geladen'"))
            for it in candidates(cfg, cfg["max_searches"]):
                if not cfg["dry_run"] and (grabbed >= cfg["max_grabs"] or active + grabbed >= cfg["max_active"]):
                    break
                STATUS["step"] = f"Suche: {it['title']}"
                try:
                    ctx, best = search(it, cfg)
                    searched += ctx is not None
                    if best and cfg["dry_run"]:
                        proposed += 1
                    elif best:
                        grab(it, cfg, ctx, best)
                        grabbed += 1
                except arr.ArrError as e:
                    db.update_item(it["id"], note=str(e))
                    db.log("warn", it["system"], it["title"], str(e))
                    if "Papierkorb" in str(e) or "nicht erreichbar" in str(e):
                        break
        result = ("eingelesen" if scan_only else
                  f"{searched} gesucht, " + (f"{proposed} Vorschläge (Testlauf)" if cfg["dry_run"]
                                              else f"{grabbed} geladen"))
    except arr.ArrError as e:
        result = f"Abbruch: {e}"
        db.log("warn", "", "", result)
    except Exception as e:  # der Zeitplan darf an keinem Einzelfehler sterben
        result = f"Fehler: {type(e).__name__}: {e}"
        db.log("warn", "", "", result)
    finally:
        STATUS.update(running=False, step="", last_run=time.time())
        LOCK.release()
    STATUS["last_result"] = result
    db.log("info", "", "", f"Lauf beendet: {result}")
    return result
