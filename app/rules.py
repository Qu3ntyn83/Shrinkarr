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


def lowest_floor_bytes(runtime_sec, resolution, floors=None, av1=True):
    """Kleinste Datei, die überhaupt in Frage käme; ohne AV1, wenn AV1 nicht als Ersatz erlaubt ist."""
    return min(floor_bytes(runtime_sec, resolution, c, floors) for c in ("h264", "h265") + (("av1",) if av1 else ()))


def has_german(release):
    """Deutsche Tonspur: Sprache laut Sonarr/Radarr oder Kennzeichen im Titel; reine Untertitel-Releases fallen raus."""
    title = release.get("title") or ""
    if _SUBBED.search(title):
        return False
    langs = {(l.get("name") or "").lower() for l in release.get("languages") or [] if isinstance(l, dict)}
    return "german" in langs or bool(_GERMAN.search(title))


_DUAL = re.compile(r"(?<![a-z0-9])(dl|dual|ml|multi)(?![a-z0-9])", re.I)


def language_ok(release, mode, current_langs=()):
    """'german': deutsche Tonspur Pflicht. 'keep': alle Tonsprachen der vorhandenen Datei müssen wieder dabei sein;
    ein deutsches Release mit DL/Dual/ML im Titel gilt als Deutsch plus Originalton. Sind die Sprachen der
    vorhandenen Datei unbekannt, gilt sicherheitshalber die Regel 'german'."""
    if mode == "any":
        return True
    current = {c.lower() for c in current_langs}
    if mode != "keep" or not current:
        return has_german(release)
    german = has_german(release)
    if "german" in current and not german:
        return False
    langs = {(l.get("name") or "").lower() for l in release.get("languages") or [] if isinstance(l, dict)}
    if german:
        langs.add("german")
    missing = current - langs
    return not missing or (german and bool(_DUAL.search(release.get("title") or "")))


_ISO = {"ger": "German", "deu": "German", "de": "German", "eng": "English", "en": "English", "fre": "French",
        "fra": "French", "fr": "French", "spa": "Spanish", "es": "Spanish", "ita": "Italian", "it": "Italian",
        "jpn": "Japanese", "ja": "Japanese", "kor": "Korean", "ko": "Korean", "dut": "Dutch", "nld": "Dutch",
        "swe": "Swedish", "dan": "Danish", "nor": "Norwegian", "pol": "Polish", "rus": "Russian", "tur": "Turkish",
        "por": "Portuguese", "chi": "Chinese", "zho": "Chinese"}


def audio_langs(file):
    """Tonsprachen einer vorhandenen Datei. Maßgeblich sind die echten Tonspuren (mediaInfo.audioLanguages);
    das Feld 'languages' stammt oft nur aus dem Dateinamen und dient als Ersatz."""
    raw = ((file.get("mediaInfo") or {}).get("audioLanguages") or "").lower()
    tracks = {_ISO.get(t.strip(), t.strip().capitalize()) for t in re.split(r"[/,; ]+", raw)
              if t.strip() and t.strip() not in ("und", "zxx", "mul", "unknown")}
    if tracks:
        return sorted(tracks)
    return sorted({l.get("name") for l in file.get("languages") or []
                   if isinstance(l, dict) and l.get("name") and l.get("name") != "Unknown"})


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
    return {"id": q.get("id"), "name": q.get("name") or "?", "resolution": int(q.get("resolution") or 0),
            "source": source_of(q)}


_RANK = {"bluray": 3, "webdl": 2, "web": 2, "webrip": 1, "tv": 0, "television": 0, "dvd": 0}


def source_of(q):
    """Quelle als Kurzform: remux, bluray, webdl, webrip, tv, dvd oder '' (unbrauchbar: Disc-Abbild, Cam, unbekannt)."""
    src, mod = str(q.get("source") or "").lower(), str(q.get("modifier") or "").lower()
    if mod == "remux" or src == "blurayraw":           # Sonarr führt Remux als Quelle "blurayRaw"
        return "remux"
    if mod in ("brdisk", "rawhd", "screener", "regional") or src == "televisionraw":
        return ""
    return {"web": "webdl"}.get(src, src) if src in _RANK else ""


def source_rank(source):
    return 3 if source == "remux" else _RANK.get(source, -1)


def source_ok(current, candidate):
    """Ersatz darf von Remux/BluRay auf BluRay oder WEB-DL gehen, aber nie unter WEB-DL fallen, wenn die Vorlage besser ist."""
    cand = source_rank(candidate)
    return cand >= 0 and cand >= min(max(source_rank(current), 0), 2)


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


_HDR = re.compile(r"(?<![a-z0-9])(hdr(10)?(\+|plus)?|dv|dovi|dolby[ ._-]?vision|hlg)(?![a-z0-9])", re.I)
_BAD_AUDIO = re.compile(r"(?<![a-z0-9])((ac3|dts|aac|eac3)?(md|ld)|(mic|line)[ ._-]?dubbed)(?![a-z0-9])", re.I)


_3D = re.compile(r"(?<![a-z0-9])(3d|h?[ ._-]?sbs|h[ ._-]?ou|half[ ._-]?(sbs|ou)|anaglyph)(?![a-z0-9])", re.I)


def is_3d(title):
    """3D-Fassung (Side-by-Side, Over-Under, Anaglyph) laut Release- oder Dateiname."""
    return bool(_3D.search(title or ""))


def compat_checks(title, ctx, cfg, target_bucket):
    """Prüfungen, die nichts mit Größe zu tun haben, aber die Wiedergabe verschlechtern können."""
    return [
        (cfg["allow_av1"] or codec_of(title) != "av1", "AV1 nicht erlaubt"),
        (not cfg["hdr_guard"] or ctx.get("hdr") or target_bucket == "2160" or not _HDR.search(title),
         "HDR-Release für SDR-Vorlage"),
        (not _BAD_AUDIO.search(title), "Ton aus Mitschnitt (MD/LD)"),
        (not is_3d(title), "3D-Fassung"),
    ]


def scope_check(r, ctx):
    """Film: alles. Staffel: nur Staffelpakete dieser Staffel. Einzelfolge (ctx['episode']): nur genau diese Folge."""
    if ctx.get("season") is None:
        return True, ""
    if ctx.get("episode") is None:
        return bool(r.get("fullSeason")) and r.get("seasonNumber") == ctx["season"], "kein Staffelpaket dieser Staffel"
    numbers = r.get("mappedEpisodeNumbers") or r.get("episodeNumbers")
    return (not r.get("fullSeason") and r.get("seasonNumber") == ctx["season"]
            and (numbers is None or list(numbers) == [ctx["episode"]])), "nicht genau diese Folge"


def _smallest(ok, cfg):
    """Kleinstes zulässiges Release; 'Deutsch bevorzugen' und 'Usenet bevorzugen' gewinnen auch gegen ein kleineres anderes."""
    usenet = lambda r: 0 if r.get("protocol") == "usenet" else 1
    ok.sort(key=lambda r: (0 if not cfg.get("prefer_german") or has_german(r) else 1,
                           usenet(r) if cfg.get("prefer_usenet") else 0, int(r["size"]), usenet(r)))
    return ok[0] if ok else None


def choose(releases, ctx, cfg):
    """Bestes Ersatz-Release oder None, dazu je Release der Grund der Ablehnung.

    ctx: cur_size, quality_id, resolution, source, runtime_sec, langs, season (nur Sonarr)
    Die Prüfungen laufen von grob nach fein; "stage" sagt, wie weit ein Release gekommen ist.
    """
    cur = ctx["cur_size"]
    max_size = cur * (1 - cfg["min_savings_pct"] / 100)
    min_size = cur * (1 - cfg["max_savings_pct"] / 100)
    mode = cfg["quality_mode"]
    ok, why = [], []
    for r in releases:
        title = r.get("title") or "?"
        size = int(r.get("size") or 0)
        q = quality_of(r)
        same_res = q["resolution"] and res_bucket(q["resolution"]) == res_bucket(ctx["resolution"])
        checks = [
            scope_check(r, ctx),
            (mode != "same_quality" or q["id"] == ctx["quality_id"], f"andere Qualitätsstufe ({q['name']})"),
            (mode == "same_quality" or same_res, f"andere Auflösung ({q['name']})"),
            (mode != "same_tier" or source_ok(ctx.get("source") or "", q["source"]), f"schlechtere Quelle ({q['name']})"),
            (r.get("downloadAllowed") is not False, "Download nicht erlaubt"),
            (language_ok(r, cfg["language_mode"], ctx.get("langs") or ()), "Sprache passt nicht"),
            *compat_checks(title, ctx, cfg, res_bucket(ctx["resolution"])),
            (size > 0, "Größe unbekannt"),
            (size <= max_size, "spart zu wenig"),
            (cur - size >= cfg["min_abs_savings_mb"] * 1024 * 1024, "spart absolut zu wenig"),
            (size >= min_size, "verdächtig klein"),
            (size >= floor_bytes(ctx["runtime_sec"], ctx["resolution"], codec_of(title), cfg.get("floors")),
             f"unter Mindestbitrate ({codec_of(title)})"),
            (r.get("protocol") != "torrent" or int(r.get("seeders") or 0) >= cfg["min_seeders"], "zu wenige Seeder"),
        ]
        stage, reason = next(((i, text) for i, (passed, text) in enumerate(checks) if not passed), (len(checks), None))
        if reason is None:
            blocked = blocking_rejections(r)
            if blocked:
                reason = "abgelehnt: " + blocked[0]
        if reason:
            why.append({"title": title, "size": size, "reason": reason, "stage": stage})
        else:
            ok.append(r)
    return _smallest(ok, cfg), why


def _choose_in_range(releases, ctx, cfg, target, lo, hi, quality_checks, no_av1=False, lang_check=None):
    """Kleinstes Release in der Zielauflösung zwischen lo und hi Byte. Gemeinsame Basis für Aufwerten und Codec-Ersatz."""
    if no_av1:
        cfg = dict(cfg, allow_av1=False)
    ok, why = [], []
    for r in releases:
        title = r.get("title") or "?"
        size = int(r.get("size") or 0)
        q = quality_of(r)
        checks = [
            scope_check(r, ctx),
            *quality_checks(q),
            (r.get("downloadAllowed") is not False, "Download nicht erlaubt"),
            ((lang_check or (lambda rel: language_ok(rel, cfg["language_mode"], ctx.get("langs") or ())))(r),
             "Sprache passt nicht"),
            *compat_checks(title, ctx, cfg, target),
            (size > 0, "Größe unbekannt"),
            (size <= hi, "über dem Größenbereich"),
            (size >= lo, "unter dem Größenbereich"),
            (size >= floor_bytes(ctx["runtime_sec"], int(target), codec_of(title), cfg.get("floors")),
             f"unter Mindestbitrate ({codec_of(title)})"),
            (r.get("protocol") != "torrent" or int(r.get("seeders") or 0) >= cfg["min_seeders"], "zu wenige Seeder"),
        ]
        stage, reason = next(((i, text) for i, (passed, text) in enumerate(checks) if not passed), (len(checks), None))
        if reason is None:
            blocked = blocking_rejections(r)
            if blocked:
                reason = "abgelehnt: " + blocked[0]
        if reason:
            why.append({"title": title, "size": size, "reason": reason, "stage": stage})
        else:
            ok.append(r)
    return _smallest(ok, cfg), why


def _range(ctx, cfg, prefix):
    n = max(int(ctx.get("episodes") or 1), 1)
    key = prefix + ("_ep" if ctx.get("season") is not None else "")
    return n, key


def choose_upgrade(releases, ctx, cfg):
    """Aufwerten: kleinstes Release in der Zielauflösung innerhalb des gewählten Größenbereichs (je Film bzw. je Folge)."""
    n, key = _range(ctx, cfg, "upgrade")
    target = cfg["upgrade_target"]
    return _choose_in_range(releases, ctx, cfg, target, cfg[key + "_min_gb"] * n * 1024 ** 3,
                            cfg[key + "_max_gb"] * n * 1024 ** 3, lambda q: [
        (q["resolution"] and res_bucket(q["resolution"]) == target, f"nicht die Zielauflösung ({q['name']})"),
        (source_rank(q["source"]) >= 2, f"Quelle unter WEB-DL ({q['name']})")])


def choose_recode(releases, ctx, cfg):
    """Codec-Ersatz: vorhandene AV1-Datei gegen das kleinste H.264/H.265-Release gleicher Auflösung tauschen."""
    n, key = _range(ctx, cfg, "recode")
    target = res_bucket(ctx["resolution"])
    return _choose_in_range(releases, ctx, cfg, target, 0, cfg[key + "_max_gb"] * n * 1024 ** 3, lambda q: [
        (q["resolution"] and res_bucket(q["resolution"]) == target, f"andere Auflösung ({q['name']})"),
        (source_ok(ctx.get("source") or "", q["source"]), f"schlechtere Quelle ({q['name']})")], no_av1=True)


def choose_german(releases, ctx, cfg):
    """Deutsch nachziehen: kleinstes Release mit deutscher Tonspur in gleicher Auflösung bis zur Obergrenze.
    Im Modus 'Sprachen erhalten' muss der vorhandene Originalton zusätzlich erhalten bleiben (DL)."""
    n, key = _range(ctx, cfg, "german")
    target = res_bucket(ctx["resolution"])
    need = tuple(set(ctx.get("langs") or ()) | {"German"})

    def lang(rel):
        return has_german(rel) and (cfg["language_mode"] != "keep" or language_ok(rel, "keep", need))
    return _choose_in_range(releases, ctx, cfg, target, 0, cfg[key + "_max_gb"] * n * 1024 ** 3, lambda q: [
        (q["resolution"] and res_bucket(q["resolution"]) == target, f"andere Auflösung ({q['name']})"),
        (source_ok(ctx.get("source") or "", q["source"]), f"schlechtere Quelle ({q['name']})")], lang_check=lang)


def lacks_german(file):
    """True nur, wenn die Tonsprachen bekannt sind und Deutsch fehlt."""
    langs = audio_langs(file)
    return bool(langs) and "German" not in langs


def summarize(why):
    """'12× Sprache passt nicht, 9× andere Auflösung': Klammerzusätze zusammengefasst, häufigste zuerst."""
    counts = {}
    for w in why:
        key = w["reason"].split(" (")[0].split(":")[0]
        counts[key] = counts.get(key, 0) + 1
    return ", ".join(f"{n}× {k}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1]))
