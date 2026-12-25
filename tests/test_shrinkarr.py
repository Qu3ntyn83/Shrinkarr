"""Regeln einzeln, dann der ganze Ablauf gegen die nachgebildete API."""
import json
import os
import tempfile
import threading
import time

import httpx
import pytest
import uvicorn

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="shrinkarr-test-")

from app import db, engine, rules  # noqa: E402
from tests import mock_arr  # noqa: E402

PORT = 18999
MOCK = f"http://127.0.0.1:{PORT}"
GB = 1024 ** 3
CFG = dict(db.DEFAULTS, quality_mode="same_quality")


# ---------- Regeln ----------

def r(title, gb, qid=7, res=1080, langs=("German",), source="bluray", modifier="none", **kw):
    return {"guid": title, "indexerId": 1, "title": title, "size": int(gb * GB),
            "quality": {"quality": {"id": qid, "name": "Q", "resolution": res, "source": source, "modifier": modifier}},
            "languages": [{"name": n} for n in langs], "protocol": "usenet", **kw}


CTX = {"cur_size": 40 * GB, "quality_id": 7, "resolution": 1080, "runtime_sec": 9300, "langs": ["German", "English"]}


def test_codec_and_floor():
    assert rules.codec_of("Film.1080p.BluRay.x265-GRP") == "h265"
    assert rules.codec_of("Film.1080p.H.265") == "h265" and rules.codec_of("HEVC") == "h265"
    assert rules.codec_of("Film.1080p.AV1") == "av1" and rules.codec_of("Film.x264") == "h264"
    assert rules.codec_of(None) == "h264"
    # 2 h bei 2500 kbit/s = 2,25 GB (dezimal)
    assert rules.floor_bytes(7200, 1080, "h265") == 7200 * 2500 * 1000 // 8
    assert rules.res_bucket(2160) == "2160" and rules.res_bucket(576) == "480" and rules.res_bucket(0) == "480"


def test_german_detection():
    assert rules.has_german({"title": "Film.2020.German.DL.1080p", "languages": []})
    assert rules.has_german({"title": "Film.2020.1080p", "languages": [{"name": "German"}]})
    assert not rules.has_german({"title": "Film.2020.1080p", "languages": [{"name": "English"}]})
    assert not rules.has_german({"title": "Film.2020.German.Subbed.1080p", "languages": [{"name": "German"}]})
    assert not rules.has_german({"title": "The.Germans.Burger.2020.1080p", "languages": []})


def test_keep_languages():
    rel = lambda title, *langs: {"title": title, "languages": [{"name": n} for n in langs]}
    cur = ("German", "English")
    assert rules.language_ok(rel("F.German.DL.1080p", "German"), "keep", cur)
    assert rules.language_ok(rel("F.1080p", "German", "English"), "keep", cur)
    assert not rules.language_ok(rel("F.German.AC3.1080p", "German"), "keep", cur)       # Originalton ginge verloren
    assert not rules.language_ok(rel("F.S03.1080p.x265.English-JBENT", "English"), "keep", cur)   # Deutsch ginge verloren
    assert not rules.language_ok(rel("F.DL.1080p", "English"), "keep", cur)
    assert not rules.language_ok(rel("F.MULTi.1080p", "French"), "keep", cur)
    assert rules.language_ok(rel("F.German.1080p"), "keep", ("German",))
    assert rules.language_ok(rel("F.1080p", "English"), "keep", ("English",))            # rein englische Vorlage
    assert not rules.language_ok(rel("F.1080p", "English"), "keep", ())                  # unbekannt -> Deutsch Pflicht
    assert rules.language_ok(rel("F.German.1080p"), "keep", ())
    # echte Tonspuren schlagen das Feld aus dem Dateinamen
    f = {"languages": [{"name": "English"}], "mediaInfo": {"audioLanguages": "ger/eng"}}
    assert rules.audio_langs(f) == ["English", "German"]
    assert rules.audio_langs({"languages": [{"name": "English"}], "mediaInfo": {"audioLanguages": "deu"}}) == ["German"]
    assert rules.audio_langs({"languages": [{"name": "English"}], "mediaInfo": {"audioLanguages": "und"}}) == ["English"]
    assert rules.audio_langs({"languages": [], "mediaInfo": {}}) == []
    assert rules.lowest_floor_bytes(6000, 1080, None, av1=False) == rules.floor_bytes(6000, 1080, "h265")


def test_rejections():
    assert rules.blocking_rejections({"rejections": ["Existing file meets cutoff: Bluray-1080p"]}) == []
    assert rules.blocking_rejections({"rejections": [{"reason": "Not an upgrade for existing movie file"}]}) == []
    assert rules.blocking_rejections({"rejections": ["Release in queue is of equal or higher preference"]})
    assert rules.blocking_rejections({"rejections": ["Release is blocklisted"]})
    assert rules.blocking_rejections({"rejections": ["Sample"]})


def test_choose_picks_smallest_valid():
    best, why = rules.choose([
        r("ok.German.x265", 9), r("mid.German.x264", 12), r("english.x265", 6, langs=("English",)),
        r("tiny.German.x265", 1.5), r("other.German.x265", 7, qid=3), r("big.German.x264", 38),
        r("h264-under-floor.German.x264", 4.5), r("gone.German.x265", 0.9),
    ], CTX, CFG)
    assert best["title"] == "ok.German.x265"
    reasons = {w["title"]: w["reason"] for w in why}
    assert reasons["english.x265"] == "Sprache passt nicht"
    assert reasons["gone.German.x265"] == "verdächtig klein"
    assert reasons["tiny.German.x265"] == "verdächtig klein"
    assert "Qualitätsstufe" in reasons["other.German.x265"]
    assert reasons["big.German.x264"] == "spart zu wenig"
    assert "Mindestbitrate" in reasons["h264-under-floor.German.x264"]


def test_choose_modes_and_torrents():
    cfg = dict(CFG, quality_mode="same_resolution")
    assert rules.choose([r("web.German.x265", 7, qid=3, source="tv")], CTX, cfg)[0]
    assert rules.choose([r("720.German.x265", 7, qid=5, res=720)], CTX, cfg)[0] is None
    assert rules.choose([r("t.German.x265", 9, protocol="torrent", seeders=1)], CTX, CFG)[0] is None
    assert rules.choose([r("t.German.x265", 9, protocol="torrent", seeders=9)], CTX, CFG)[0]
    assert rules.choose([r("e.x265", 9, langs=("English",))], CTX, dict(CFG, language_mode="any"))[0]
    assert rules.choose([r("e.x265", 9, langs=("English",))], CTX, dict(CFG, language_mode="keep"))[0] is None
    season = dict(CTX, season=1)
    assert rules.choose([r("ep.German.x265", 9, fullSeason=False, seasonNumber=1)], season, CFG)[0] is None
    assert rules.choose([r("s2.German.x265", 9, fullSeason=True, seasonNumber=2)], season, CFG)[0] is None
    assert rules.choose([r("s1.German.x265", 9, fullSeason=True, seasonNumber=1)], season, CFG)[0]


def test_same_tier_source_rules():
    cfg = dict(CFG, quality_mode="same_tier")
    remux = dict(CTX, source="remux", quality_id=30)
    pick = lambda rel, ctx=remux: rules.choose([rel], ctx, cfg)
    assert pick(r("enc.German.x264", 9))[0]                                   # Remux -> BluRay-Encode
    assert pick(r("web.German.x264", 9, qid=3, source="webdl"))[0]             # Remux -> WEB-DL
    assert pick(r("tv.German.x264", 9, qid=9, source="tv"))[1][0]["reason"].startswith("schlechtere Quelle")
    assert pick(r("rip.German.x264", 9, qid=15, source="webrip"))[0] is None
    assert pick(r("720.German.x264", 9, qid=6, res=720))[1][0]["reason"].startswith("andere Auflösung")
    assert pick(r("unk.German.x264", 9, qid=0, res=0, source="unknown"))[0] is None
    assert pick(r("disk.German", 9, qid=22, modifier="brdisk"))[0] is None
    hdtv = dict(CTX, source="tv", quality_id=9)
    assert pick(r("tv.German.x264", 9, qid=9, source="tv"), hdtv)[0]
    assert pick(r("rip.German.x264", 9, qid=15, source="webrip"), dict(CTX, source="webrip"))[0]
    assert rules.source_of({"source": "blurayRaw"}) == "remux" and rules.source_of({"source": "web"}) == "webdl"
    assert rules.summarize([{"reason": "andere Auflösung (DVD)"}, {"reason": "andere Auflösung (X)"},
                            {"reason": "abgelehnt: Sample"}]) == "2× andere Auflösung, 1× abgelehnt"


def test_compat_guards():
    pick = lambda title, ctx=CTX, **cfg: rules.choose([r(title, 9)], ctx, dict(CFG, **cfg))
    assert pick("F.German.DL.1080p.BluRay.AV1-G")[1][0]["reason"] == "AV1 nicht erlaubt"
    assert pick("F.German.DL.1080p.BluRay.AV1-G", allow_av1=True)[0]
    assert pick("F.German.DL.1080p.HDR.UHD.BDRip.x265-G")[1][0]["reason"] == "HDR-Release für SDR-Vorlage"
    assert pick("F.German.DL.DV.1080p.x265-G")[0] is None and pick("F.German.Dolby.Vision.1080p.x265-G")[0] is None
    assert pick("F.German.DL.1080p.HDR.x265-G", dict(CTX, hdr=True))[0]
    assert pick("F.German.DL.1080p.HDR.x265-G", hdr_guard=False)[0]
    assert pick("F.German.AC3MD.1080p.x265-G")[1][0]["reason"].startswith("Ton aus Mitschnitt")
    assert pick("F.German.LD.1080p.x265-G")[0] is None and pick("F.German.Line.Dubbed.1080p.x265-G")[0] is None
    assert pick("F.German.AC3D.DL.1080p.x265-G")[0] and pick("Old.Dvd.Hdready.German.1080p.x265-G")[0]
    from app.engine import _resolution
    assert _resolution(480, "1920x1080") == 1080 and _resolution(1080, "1920x800") == 1080
    assert _resolution(1080, "1440x1080") == 1080 and _resolution(720, "") == 720 and _resolution(0, "3840x1600") == 2160


# ---------- Ablauf ----------

@pytest.fixture(scope="module", autouse=True)
def server():
    srv = uvicorn.Server(uvicorn.Config(mock_arr.app, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        try:
            httpx.post(MOCK + "/_reset")
            break
        except httpx.HTTPError:
            time.sleep(0.05)
    yield
    srv.should_exit = True


@pytest.fixture
def fresh():
    httpx.post(MOCK + "/_reset")
    db.init()
    for t in ("items", "events", "settings"):
        db.conn().execute(f"DELETE FROM {t}")
    db.save_settings({"radarr_url": MOCK + "/radarr", "radarr_api_key": "testkey",
                      "sonarr_url": MOCK + "/sonarr", "sonarr_api_key": "testkey", "import_wait_min": 0})


def by_title():
    return {i["title"]: i for i in db.items()}


def test_dry_run_only_proposes(fresh):
    assert "Vorschläge" in engine.run()
    it = by_title()
    assert it["Dune (2021)"]["state"] == "vorschlag"
    assert json.loads(it["Dune (2021)"]["cand"])["guid"] == "d4"      # WEB-DL 7 GB schlägt BluRay 9 GB
    assert json.loads(it["Remux (2015)"]["cand"])["guid"] == "r1"     # HDTV 5 GB fällt als schlechtere Quelle raus
    assert "schlechtere Quelle" in it["Remux (2015)"]["note"]
    assert it["Blockiert (2020)"]["state"] == "vorschlag"
    assert it["Nur Englisch (2018)"]["state"] == "kein_treffer"
    assert it["Kurzfilm (2019)"]["eligible"] == 0 and it["Kurzfilm (2019)"]["skip_reason"] == "unter Mindestgröße"
    assert it["Geschützt (2017)"]["skip_reason"] == "Tag no-shrink"
    assert it["Schon klein (2022)"]["skip_reason"] == "schon nah an der Mindestbitrate"
    assert it["Dark – Staffel 1"]["state"] == "vorschlag"
    assert json.loads(it["Dark – Staffel 1"]["cand"])["guid"] == "s1"
    assert it["Dark – Staffel 2"]["skip_reason"] == "Staffel unvollständig"
    state = httpx.get(MOCK + "/_state").json()
    assert state["grabs"] == []
    assert state["searches"] == 5          # Dune, Blockiert, Nur Englisch, Remux, Dark S1: keine Suche für Ausgeschlossene
    # zweiter Lauf: Abklingzeit, keine neuen Indexer-Suchen
    engine.run()
    assert httpx.get(MOCK + "/_state").json()["searches"] == 5


def test_auto_replaces_and_verifies(fresh):
    db.save_settings({"dry_run": False, "quality_mode": "same_quality"})
    assert "3 geladen" in engine.run()
    assert sorted(httpx.get(MOCK + "/_state").json()["grabs"]) == ["b1", "d1", "s1"]
    assert all(i["state"] == "geladen" for i in db.items("state='geladen'")) and len(db.items("state='geladen'")) == 3
    httpx.post(MOCK + "/_advance")
    cfg = db.settings()
    engine.track_all(cfg)
    it = by_title()
    dune = it["Dune (2021)"]
    assert dune["state"] == "importiert" and dune["saved"] == 31 * GB and dune["new_size"] == 9 * GB
    dark = it["Dark – Staffel 1"]
    assert dark["state"] == "importiert" and abs(dark["saved"] - 42 * GB) < 100
    # Film 3: Import blockiert -> erster Durchgang merkt es sich, zweiter setzt ihn durch, dritter schließt ab
    assert it["Blockiert (2020)"]["state"] == "geladen" and it["Blockiert (2020)"]["blocked_ts"] > 0
    engine.track_all(cfg)
    cmds = httpx.get(MOCK + "/_state").json()["commands"]
    assert cmds and cmds[0]["name"] == "ManualImport" and cmds[0]["files"][0]["movieId"] == 3
    engine.track_all(cfg)
    b = by_title()["Blockiert (2020)"]
    assert b["state"] == "importiert" and b["forced"] == 1 and b["saved"] == 22 * GB
    # ersetzte Titel werden nicht erneut angefasst
    engine.run()        # holt nach, was im ersten Lauf wegen der Download-Grenze nicht mehr gesucht wurde
    before = httpx.get(MOCK + "/_state").json()["searches"]
    engine.run()
    assert httpx.get(MOCK + "/_state").json()["searches"] == before


def test_limits_recycle_bin_and_language_check(fresh):
    db.save_settings({"dry_run": False, "max_grabs": 1, "sonarr_url": ""})     # nur Filme
    assert "1 geladen" in engine.run()
    assert len(httpx.get(MOCK + "/_state").json()["grabs"]) == 1
    # falsche Tonspur nach dem Import -> Warnung statt Erfolg
    mock_arr.S["new_audio"] = "eng"
    for m in mock_arr.S["movies"].values():
        m["movieFile"]["languages"] = [mock_arr.EN]
    httpx.post(MOCK + "/_advance")
    engine.track_all(db.settings())
    warned = db.items("state='warnung'")
    assert len(warned) == 1 and "deutsche Tonspur" in warned[0]["note"]
    # ohne Papierkorb wird nichts geladen
    mock_arr.S["recycle"] = ""
    grabs = len(httpx.get(MOCK + "/_state").json()["grabs"])
    engine.run()
    assert len(httpx.get(MOCK + "/_state").json()["grabs"]) == grabs
    assert any("Papierkorb" in e["msg"] for e in db.conn().execute("SELECT msg FROM events"))


def test_upgrade_low_quality(fresh):
    engine.run()
    assert by_title()["Alt (1999)"]["skip_reason"] == "unter Mindestgröße"      # Aufwerten aus: bleibt liegen
    db.save_settings({"upgrade_enabled": True, "dry_run": False, "max_grabs": 10, "max_active": 10})
    engine.run()
    alt = by_title()["Alt (1999)"]
    assert alt["kind"] == "upgrade" and alt["state"] == "geladen"
    assert "u1" in httpx.get(MOCK + "/_state").json()["grabs"]       # kleinstes 1080p im Bereich 2-10 GB
    reasons = {w["title"].split("-")[-1]: w["reason"] for w in json.loads(alt["rejected"])}
    assert reasons["BIG"] == "über dem Größenbereich" and reasons["TINY"] == "unter dem Größenbereich"
    assert reasons["NOPE"].startswith("abgelehnt") and "Zielauflösung" in reasons["GRP"]
    httpx.post(MOCK + "/_advance")
    engine.track_all(db.settings())
    engine.track_all(db.settings()); engine.track_all(db.settings())
    alt = by_title()["Alt (1999)"]
    assert alt["state"] == "importiert" and alt["saved"] < 0 and "aufgewertet" in alt["note"]
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        st = c.get("/api/status").json()
        assert st["upgraded"] == 1 and st["saved"] > 0 and abs(st["grown"] - 1.6 * GB) < 100
        sizes = [i["cur_size"] for i in c.get("/api/items?sort=groesse").json()]
        assert sizes == sorted(sizes, reverse=True) and len(sizes) > 5
        sizes = [i["cur_size"] for i in c.get("/api/items?sort=groesse_auf").json()]
        assert sizes == sorted(sizes)
        assert c.put("/api/settings", json={"upgrade_min_gb": 5, "upgrade_max_gb": 2}).status_code == 422


def test_replace_av1(fresh):
    engine.run()
    assert by_title()["Avfilm (2023)"]["kind"] == "shrink" and httpx.get(MOCK + "/_state").json()["searches"] == 5
    db.save_settings({"recode_enabled": True, "dry_run": False, "max_grabs": 10, "max_active": 10, "allow_av1": True})
    engine.run()
    av = by_title()["Avfilm (2023)"]
    assert av["kind"] == "recode" and av["state"] == "geladen"
    assert "a1" in httpx.get(MOCK + "/_state").json()["grabs"]       # x265 5 GB; AV1 trotz allow_av1 ausgeschlossen
    reasons = {w["title"].split(".")[-1]: w["reason"] for w in json.loads(av["rejected"])}
    assert reasons["AV1-GRP"] == "AV1 nicht erlaubt" and reasons["x264-BIG"] == "über dem Größenbereich"
    httpx.post(MOCK + "/_advance")
    for _ in range(3):
        engine.track_all(db.settings())
    av = by_title()["Avfilm (2023)"]
    assert av["state"] == "importiert" and av["note"].startswith("AV1 ersetzt durch H265") and av["saved"] < 0
    engine.run()                                                     # jetzt x265: kein AV1-Kandidat mehr
    assert by_title()["Avfilm (2023)"]["state"] == "importiert"


def test_keep_mode_never_drops_german(fresh):
    """Sonarr führt die Staffel als 'English', die Dateien haben aber deutsche und englische Tonspur."""
    for f in mock_arr.S["epfiles"]:
        f["languages"] = [mock_arr.EN]
        f["mediaInfo"]["audioLanguages"] = "ger/eng"
    db.save_settings({"language_mode": "keep", "radarr_url": ""})
    engine.run()
    dark = by_title()["Dark – Staffel 1"]
    assert json.loads(dark["cand"])["guid"] == "s1"                 # German.DL, nicht das kleinere englische s3
    assert "Sprache passt nicht" in dark["note"]


def test_english_only_season_prefers_german_and_mixed_season_requires_it(fresh):
    db.save_settings({"language_mode": "keep", "radarr_url": ""})
    for f in mock_arr.S["epfiles"]:                                 # rein englische Staffel
        f["languages"] = [mock_arr.EN]
        f["mediaInfo"]["audioLanguages"] = "eng"
    engine.run()
    assert json.loads(by_title()["Dark – Staffel 1"]["cand"])["guid"] == "s1"     # deutsch 18 GB vor englisch 14 GB
    db.save_settings({"prefer_german": False})
    db.conn().execute("UPDATE items SET state='neu', last_search=0")
    engine.run()
    assert json.loads(by_title()["Dark – Staffel 1"]["cand"])["guid"] == "s3"     # ohne Vorrang: das kleinere englische
    mock_arr.S["epfiles"][0]["mediaInfo"]["audioLanguages"] = "ger/eng"           # eine Folge mit Deutsch genügt
    db.conn().execute("UPDATE items SET state='neu', last_search=0")
    engine.run()
    assert json.loads(by_title()["Dark – Staffel 1"]["cand"])["guid"] == "s1"


def _english(files):
    for f in files:
        f["languages"] = [mock_arr.EN]
        f["mediaInfo"]["audioLanguages"] = "eng"


def _ep_rel(ep, gb=2.0, german=True, guid=None):
    title = f"Dark.S01E{ep:02d}.{'German.DL.' if german else ''}1080p.WEB.x265-GRP"
    return mock_arr.rel(guid or f"e{ep}{'g' if german else 'x'}", title, gb, quality=mock_arr.WEBDL, rejections=(),
                        fullSeason=False, seasonNumber=1, episodeNumbers=[ep], langs=(mock_arr.DE,) if german else (mock_arr.EN,))


def test_german_fix_mixed_season_episode_by_episode(fresh):
    s1 = [f for f in mock_arr.S["epfiles"] if f["seasonNumber"] == 1]
    _english(s1[7:])                                            # Folgen 8, 9, 10 ohne Deutsch
    mock_arr.S["episode_rel"] = {1008: [_ep_rel(8), _ep_rel(8, 1.0, german=False)],
                                 1009: [_ep_rel(9, 30.0), _ep_rel(9, 2.5, guid="e9ok")],     # 30 GB über der Grenze
                                 1010: [_ep_rel(10, german=False)]}                           # nichts Deutsches
    db.save_settings({"radarr_url": "", "german_enabled": True, "dry_run": False})
    engine.run()
    dark = by_title()["Dark – Staffel 1"]
    assert dark["kind"] == "german" and dark["foreign_n"] == 3 and dark["state"] == "geladen"
    st = httpx.get(MOCK + "/_state").json()
    assert sorted(st["grabs"]) == ["e8g", "e9ok"] and st["searches"] == 3       # je Folge eine Suche, kein Staffelpaket
    assert json.loads(dark["old_files"]) == [s1[7]["id"], s1[8]["id"]]
    httpx.post(MOCK + "/_advance")
    engine.track_all(db.settings())
    dark = by_title()["Dark – Staffel 1"]
    assert dark["state"] == "kein_treffer" and dark["foreign_n"] == 1 and "1 Folge(n) weiter ohne" in dark["note"]
    files = [f for f in mock_arr.S["epfiles"] if f["seasonNumber"] == 1]
    assert sum(f["mediaInfo"]["audioLanguages"] == "eng" for f in files) == 1 and len(files) == 10
    engine.run()                                                # Abklingzeit: keine neue Suche für Folge 10
    assert httpx.get(MOCK + "/_state").json()["searches"] == 3


def test_german_fix_whole_season_uses_pack_and_budget_carries_over(fresh):
    s1 = [f for f in mock_arr.S["epfiles"] if f["seasonNumber"] == 1]
    _english(s1)
    db.save_settings({"radarr_url": "", "german_enabled": True})
    engine.run()
    dark = by_title()["Dark – Staffel 1"]
    assert dark["kind"] == "german" and json.loads(dark["cand"])["guid"] == "s1"    # deutsches Staffelpaket
    assert httpx.get(MOCK + "/_state").json()["searches"] == 1
    # ohne deutsches Staffelpaket: folgenweise, aber nur so weit das Suchkontingent reicht
    mock_arr.S["series_rel"] = [r for r in mock_arr.S["series_rel"] if r["guid"] != "s1"]
    mock_arr.S["episode_rel"] = {1000 + n: [_ep_rel(n)] for n in range(1, 11)}
    db.save_settings({"max_searches": 8})                           # Sonderarten bekommen die Hälfte: 4
    db.conn().execute("UPDATE items SET state='neu', last_search=0, cand=''")
    engine.run()
    cand = json.loads(by_title()["Dark – Staffel 1"]["cand"])
    assert len(cand["multi"]) == 3 and cand["unsearched"] == 7                   # 1 Staffelsuche + 3 Folgen = 4
    assert httpx.get(MOCK + "/_state").json()["searches"] == 1 + 4


def test_german_fix_movie_and_opt_out(fresh):
    m = mock_arr.S["movies"][1]["movieFile"]
    m["languages"], m["mediaInfo"]["audioLanguages"] = [mock_arr.EN], "eng"
    db.save_settings({"sonarr_url": "", "german_enabled": True, "language_mode": "keep", "prefer_german": False})
    engine.run()
    dune = by_title()["Dune (2021)"]
    assert dune["kind"] == "german" and json.loads(dune["cand"])["guid"] == "d4"     # kleinstes German.DL, nicht d2 (englisch)
    db.save_settings({"german_movies": False})
    engine.run()
    assert by_title()["Dune (2021)"]["kind"] == "shrink"
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        assert c.get("/api/status").json()["foreign_titles"] == 1
        assert [i["title"] for i in c.get("/api/items?state=deutsch").json()] == []      # Dune ist Vorschlag, nicht offen


def test_german_fix_gives_up_after_probe_and_keeps_half_budget(fresh):
    s1 = [f for f in mock_arr.S["epfiles"] if f["seasonNumber"] == 1]
    _english(s1)                                                    # ganze Staffel englisch, kein deutsches Paket,
    mock_arr.S["series_rel"] = [r for r in mock_arr.S["series_rel"] if r["guid"] != "s1"]
    mock_arr.S["episode_rel"] = {1000 + n: [_ep_rel(n, german=False)] for n in range(1, 11)}   # keine deutsche Folge
    db.save_settings({"german_enabled": True, "max_searches": 40})
    engine.run()
    dark = by_title()["Dark – Staffel 1"]
    assert dark["state"] == "kein_treffer" and "nach 3 Folgen ohne Treffer abgebrochen" in dark["note"]
    # 1 Staffelsuche + 3 Folgen für Deutsch, dazu die Film-Suchen fürs Verkleinern (Dune, Blockiert, Nur Englisch, Remux)
    assert httpx.get(MOCK + "/_state").json()["searches"] == 4 + 4
    assert by_title()["Dune (2021)"]["state"] == "vorschlag"


def test_stale_proposals_are_dropped(fresh):
    engine.run()
    assert by_title()["Dark – Staffel 1"]["state"] == "vorschlag"
    _english([f for f in mock_arr.S["epfiles"] if f["seasonNumber"] == 1][:2])
    for f in mock_arr.S["epfiles"]:
        f["size"] += 1                                              # Größe geändert -> Staffel wird neu eingelesen
    db.save_settings({"german_enabled": True, "max_searches": 0})   # Art wechselt auf Deutsch nachziehen
    engine.run()
    dark = by_title()["Dark – Staffel 1"]
    assert dark["kind"] == "german" and dark["state"] == "neu" and not dark["cand"]
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        assert by_title()["Dune (2021)"]["state"] == "vorschlag"
        c.put("/api/settings", json={"max_searches": 5})            # neutral: Vorschläge bleiben
        assert by_title()["Dune (2021)"]["state"] == "vorschlag"
        c.put("/api/settings", json={"min_savings_pct": 40})        # Regel geändert: Vorschläge verfallen
        assert by_title()["Dune (2021)"]["state"] == "neu"


def test_german_fix_order_whole_seasons_first(fresh):
    cfg = dict(db.settings(), german_enabled=True)
    row = dict(title="x", kind="german", eligible=1, resolution=1080, cur_size=1, floor_size=0)
    db.upsert_item("sonarr", "1:1", **dict(row, title="gemischt 5/10", episodes=10, foreign_n=5))
    db.upsert_item("sonarr", "2:1", **dict(row, title="ganz 8", episodes=8, foreign_n=8))
    db.upsert_item("sonarr", "3:1", **dict(row, title="gemischt 1/24", episodes=24, foreign_n=1))
    db.upsert_item("sonarr", "4:1", **dict(row, title="ganz 22", episodes=22, foreign_n=22))
    db.upsert_item("radarr", "9", **dict(row, title="Film", episodes=1, foreign_n=1))
    order = [i["title"] for i in engine.candidates(cfg, 20)]
    assert order == ["ganz 22", "ganz 8", "Film", "gemischt 1/24", "gemischt 5/10"]


def test_missing_recycle_bin_blocks_only_that_system(fresh):
    db.save_settings({"dry_run": False, "max_grabs": 10, "max_active": 10})
    mock_arr.S["recycle"] = "/x"
    import app.arr as arr_mod
    orig = arr_mod.recycle_bin
    arr_mod.recycle_bin = lambda system: "" if system == "sonarr" else "/x"
    try:
        engine.run()
    finally:
        arr_mod.recycle_bin = orig
    grabs = httpx.get(MOCK + "/_state").json()["grabs"]
    assert "s1" not in grabs and len(grabs) >= 3                   # Filme laufen trotz gesperrter Serien


def test_max_active_blocks_new_grabs(fresh):
    db.save_settings({"dry_run": False, "max_active": 2})
    engine.run()
    assert len(db.items("state='geladen'")) == 2
    engine.run()
    assert len(httpx.get(MOCK + "/_state").json()["grabs"]) == 2


def test_api_masks_keys(fresh):
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        s = c.get("/api/settings").json()
        assert "radarr_api_key" not in s and s["radarr_api_key_set"] is True
        assert c.put("/api/settings", json={"radarr_api_key": "", "max_grabs": 7}).status_code == 200
        assert db.get("radarr_api_key") == "testkey" and db.get("max_grabs") == 7
        assert c.put("/api/settings", json={"run_at": "25:99"}).status_code == 422
        assert c.post("/api/test/radarr").json()["ok"] is True
        assert c.get("/api/status").json()["dry_run"] is True
        assert c.get("/").status_code == 200
        db.upsert_item("radarr", "99", title="X", state="kein_treffer", last_search=time.time())
        assert c.post("/api/reset?state=kein_treffer").json() == {"reset": 1}
        assert db.items("ref='99'")[0]["state"] == "neu" and c.post("/api/reset?state=importiert").status_code == 422


def test_force_import_skips_sample_and_retry(fresh):
    """Liegt im Download ein Sample, wird nur dieses übergangen; ein alter Importfehler lässt sich ohne Neuladen wiederholen."""
    db.save_settings({"dry_run": False, "quality_mode": "same_quality"})
    engine.run()
    httpx.post(MOCK + "/_advance")
    mock_arr.S["with_sample"] = True
    cfg = db.settings()
    try:
        engine.track_all(cfg)
        b = by_title()["Blockiert (2020)"]
        # Zustand wie vor 0.6.4: Import am Sample gescheitert
        db.update_item(b["id"], state="fehler", note="Import blockiert: Sample")
        from fastapi.testclient import TestClient
        from app.main import app
        with TestClient(app) as c:
            assert c.post(f"/api/items/{b['id']}/retry-import").json()["state"] == "geladen"
            assert c.post(f"/api/items/{by_title()['Dune (2021)']['id']}/retry-import").status_code == 409
        engine.track_all(cfg)
        cmds = httpx.get(MOCK + "/_state").json()["commands"]
        assert cmds[0]["name"] == "ManualImport" and len(cmds[0]["files"]) == 1 and "ample" not in cmds[0]["files"][0]["path"]
        engine.track_all(cfg)       # Sample hält den Eintrag in der Warteschlange fest: trotzdem abschließen und aufräumen
        assert by_title()["Blockiert (2020)"]["state"] == "importiert"
        cmds = httpx.get(MOCK + "/_state").json()["commands"]
        assert cmds[-1]["name"] == "QueueDelete" and cmds[-1]["removeFromClient"] == "true"
    finally:
        mock_arr.S.pop("with_sample", None)


def test_progress_note_from_queue(fresh):
    """Unterwegs zeigt den Stand aus der Warteschlange von Sonarr/Radarr statt nur 'übergeben'."""
    db.save_settings({"dry_run": False, "quality_mode": "same_quality"})
    engine.run()
    for rec in mock_arr.S["queue"]["radarr"]:
        rec.update(size=4 * GB, sizeleft=1 * GB, timeleft="00:07:54")
    engine.track_all(db.settings())
    assert by_title()["Dune (2021)"]["note"] == "lädt 75 % · noch 00:07:54"
    assert engine._progress([{"status": "queued"}]) == "wartet im Download-Client"
    assert engine._progress([{"status": "completed", "trackedDownloadState": "importPending"}]) == "fertig geladen, Import steht an"
    assert engine._queue_msg({"statusMessages": [{"title": "x", "messages": ["Not an upgrade"]}]}) == "Not an upgrade"


def test_prefer_usenet():
    a = {"size": 3 * GB, "protocol": "torrent", "title": "X.German.DL.1080p"}
    b = {"size": 5 * GB, "protocol": "usenet", "title": "X.German.DL.1080p"}
    assert rules._smallest([a, b], {"prefer_usenet": True}) is b
    assert rules._smallest([a, b], {"prefer_usenet": False}) is a
    assert rules._smallest([a], {"prefer_usenet": True}) is a          # nur Torrent vorhanden: wird genommen


def test_3d_releases_rejected():
    for t in ("Avatar.2009.3D.German.DL.1080p.BluRay.x264-GRP", "Film.2012.German.DL.1080p.HSBS.x264", "Film.2012.H-SBS.1080p",
              "Film.2012.German.Half-OU.1080p.BluRay", "Film.2013.German.DL.1080p.BluRay.HOU.x264", "Film.3D.HOU.German"):
        assert rules.is_3d(t), t
        assert not all(ok for ok, _ in rules.compat_checks(t, {}, {"allow_av1": False, "hdr_guard": True}, "1080"))
    for t in ("Layer.Cake.2004.German.DL.1080p.BDRip.h265-WOTT", "Hours.2013.German.DL.1080p.BluRay.x264", "3.Days.to.Kill.2014.German.DL.1080p",
              "Soul.2020.German.DL.1080p.BluRay.x265", "Oui.ou.non.2010.German.1080p"):
        assert not rules.is_3d(t), t


def test_vanished_download_and_self_import(fresh):
    """Verschwindet ein Download ohne Import, meldet der Verlauf den Fehlschlag; hat Sonarr/Radarr selbst importiert und
    der Eintrag hängt nur noch blockiert, wird abgeschlossen. Torrents bleiben dabei im Client."""
    from datetime import datetime, timezone
    db.save_settings({"dry_run": False, "quality_mode": "same_quality"})
    engine.run()
    dune = by_title()["Dune (2021)"]
    rec = next(r for r in mock_arr.S["queue"]["radarr"] if str(r["movieId"]) == dune["ref"])
    # a) Radarr importiert selbst, der Torrent bleibt als blockierter Eintrag stehen
    mock_arr.S["with_sample"] = True
    try:
        mock_arr._import("radarr", rec)
        rec["protocol"] = "torrent"
        engine.track_all(db.settings())
    finally:
        mock_arr.S.pop("with_sample", None)
    assert by_title()["Dune (2021)"]["state"] == "importiert"
    last = httpx.get(MOCK + "/_state").json()["commands"][-1]
    assert last["name"] == "QueueDelete" and last["removeFromClient"] == "false"
    # b) anderer Film: Download verschwindet, Verlauf meldet Fehlschlag
    other = next(i for i in db.items("state='geladen' AND system='radarr'"))
    mock_arr.S["queue"]["radarr"] = [r for r in mock_arr.S["queue"]["radarr"] if str(r["movieId"]) != other["ref"]]
    db.update_item(other["id"], grab_ts=time.time() - 3600)
    mock_arr.S["history"] = [{"eventType": "downloadFailed", "date": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                              "data": {"message": "Unpacking failed"}}]
    try:
        it = db.item(other["id"])
        assert engine._failed_in_history(it, "radarr") == "Download fehlgeschlagen: Unpacking failed"
        mock_arr.S["history"][0]["date"] = "2020-01-01T00:00:00Z"
        assert engine._failed_in_history(it, "radarr") == ""            # alter Fehlschlag vor dem Laden zählt nicht
    finally:
        mock_arr.S.pop("history", None)
