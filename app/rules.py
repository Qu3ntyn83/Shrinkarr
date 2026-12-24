"""Auswahlregeln: reine Funktionen ohne Netzwerk, damit sie sich vollständig testen lassen."""
import re

# Mindest-Gesamtbitrate in kbit/s je Auflösung und Codec. Darunter wird nichts geladen.
DEFAULT_FLOORS = {
    "2160": {"h264": 16000, "h265": 9000, "av1": 7000},
    "1080": {"h264": 4500, "h265": 2500, "av1": 2000},
    "720": {"h264": 2200, "h265": 1300, "av1": 1100},
    "480": {"h264": 1100, "h265": 700, "av1": 600},
}

_GERMAN = re.compile(r"(?<![a-z])(german|deutsch|ger)(?![a-z])", re.I)
_SUBBED = re.compile(r"(?<![a-z])(subbed|omu|ger(man)?[ ._-]?subs?|untertitel)(?![a-z])", re.I)
_H265 = re.compile(r"(?<![a-z0-9])(x265|h[ ._]?265|hevc)(?![a-z0-9])", re.I)
_AV1 = re.compile(r"(?<![a-z0-9])av1(?![a-z0-9])", re.I)
# Ablehnungen, die nur sagen "ist kein Upgrade": genau die will Shrinkarr übergehen.
_UPGRADE_ONLY = re.compile(r"cutoff|upgrad|equal or higher|existing file|custom format score|preferred word", re.I)
_NEVER_IGNORE = re.compile(r"queue|blocklist|blacklist", re.I)


def codec_of(text):
    """Codec aus Release-Titel oder mediaInfo.videoCodec; unbekannt gilt als h264 (strengste Grenze)."""
    text = text or ""
    if _AV1.search(text):
        return "av1"
    if _H265.search(text):
        return "h265"
    return "h264"


def res_bucket(resolution):
    r = int(resolution or 0)
    if r >= 2000:
        return "2160"
    if r >= 1000:
        return "1080"
    if r >= 700:
        return "720"
    return "480"


def floor_bytes(runtime_sec, resolution, codec, floors=None):
    """Kleinste zulässige Dateigröße für Laufzeit, Auflösung und Codec."""
    table = (floors or DEFAULT_FLOORS).get(res_bucket(resolution)) or DEFAULT_FLOORS[res_bucket(resolution)]
    kbps = float(table.get(codec) or DEFAULT_FLOORS[res_bucket(resolution)][codec])
    return int(runtime_sec * kbps * 1000 / 8)


def lowest_floor_bytes(runtime_sec, resolution, floors=None):
    return min(floor_bytes(runtime_sec, resolution, c, floors) for c in ("h264", "h265", "av1"))


def has_german(release):
    """Deutsche Tonspur: Sprache laut Sonarr/Radarr oder Kennzeichen im Titel; reine Untertitel-Releases fallen raus."""
    title = release.get("title") or ""
    if _SUBBED.search(title):
        return False
    langs = {(l.get("name") or "").lower() for l in release.get("languages") or [] if isinstance(l, dict)}
    return "german" in langs or bool(_GERMAN.search(title))


def language_ok(release, mode, current_langs=()):
    if mode == "any":
        return True
    if mode == "keep":
        langs = {(l.get("name") or "").lower() for l in release.get("languages") or [] if isinstance(l, dict)}
        return {c.lower() for c in current_langs} <= langs
    return has_german(release)


def blocking_rejections(release):
    """Ablehnungsgründe, die Shrinkarr nicht übergehen darf."""
    out = []
    for rej in release.get("rejections") or []:
        text = rej if isinstance(rej, str) else str(rej.get("reason") or rej.get("message") or rej)
        if _UPGRADE_ONLY.search(text) and not _NEVER_IGNORE.search(text):
            continue
        out.append(text)
    return out


def quality_of(obj):
    q = ((obj or {}).get("quality") or {}).get("quality") or {}
    return {"id": q.get("id"), "name": q.get("name") or "?", "resolution": int(q.get("resolution") or 0)}


def parse_runtime(text):
    """'1:52:30' oder '45:12' -> Sekunden."""
    try:
        parts = [float(p) for p in str(text).split(":")]
    except (TypeError, ValueError):
        return 0
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return int(sec)


def choose(releases, ctx, cfg):
    """Bestes Ersatz-Release oder None, dazu je Release der Grund der Ablehnung.

    ctx: cur_size, quality_id, resolution, runtime_sec, langs, season (nur Sonarr)
    """
    cur = ctx["cur_size"]
    max_size = cur * (1 - cfg["min_savings_pct"] / 100)
    min_size = cur * (1 - cfg["max_savings_pct"] / 100)
    ok, why = [], []
    for r in releases:
        title = r.get("title") or "?"
        size = int(r.get("size") or 0)
        q = quality_of(r)
        reason = None
        if ctx.get("season") is not None and not (r.get("fullSeason") and r.get("seasonNumber") == ctx["season"]):
            reason = "kein Staffelpaket dieser Staffel"
        elif r.get("downloadAllowed") is False:
            reason = "Download nicht erlaubt"
        elif cfg["quality_mode"] == "same_quality" and q["id"] != ctx["quality_id"]:
            reason = f"andere Qualitätsstufe ({q['name']})"
        elif cfg["quality_mode"] != "same_quality" and res_bucket(q["resolution"]) != res_bucket(ctx["resolution"]):
            reason = f"andere Auflösung ({q['name']})"
        elif not language_ok(r, cfg["language_mode"], ctx.get("langs") or ()):
            reason = "Sprache passt nicht"
        elif size <= 0:
            reason = "Größe unbekannt"
        elif size > max_size:
            reason = "spart zu wenig"
        elif cur - size < cfg["min_abs_savings_mb"] * 1024 * 1024:
            reason = "spart absolut zu wenig"
        elif size < min_size:
            reason = "verdächtig klein"
        elif size < floor_bytes(ctx["runtime_sec"], ctx["resolution"], codec_of(title), cfg.get("floors")):
            reason = f"unter Mindestbitrate ({codec_of(title)})"
        elif r.get("protocol") == "torrent" and int(r.get("seeders") or 0) < cfg["min_seeders"]:
            reason = "zu wenige Seeder"
        else:
            blocked = blocking_rejections(r)
            if blocked:
                reason = "abgelehnt: " + blocked[0]
        if reason:
            why.append({"title": title, "size": size, "reason": reason})
        else:
            ok.append(r)
    ok.sort(key=lambda r: (int(r["size"]), 0 if r.get("protocol") == "usenet" else 1))
    return (ok[0] if ok else None), why
