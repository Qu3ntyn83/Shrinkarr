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
CFG = dict(db.DEFAULTS)


# ---------- Regeln ----------

def r(title, gb, qid=7, res=1080, langs=("German",), **kw):
    return {"guid": title, "indexerId": 1, "title": title, "size": int(gb * GB),
            "quality": {"quality": {"id": qid, "name": "Q", "resolution": res}},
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
    assert rules.choose([r("web.German.x265", 7, qid=3)], CTX, cfg)[0]
    assert rules.choose([r("720.German.x265", 7, qid=5, res=720)], CTX, cfg)[0] is None
    assert rules.choose([r("t.German.x265", 9, protocol="torrent", seeders=1)], CTX, CFG)[0] is None
    assert rules.choose([r("t.German.x265", 9, protocol="torrent", seeders=9)], CTX, CFG)[0]
    assert rules.choose([r("e.x265", 9, langs=("English",))], CTX, dict(CFG, language_mode="any"))[0]
    assert rules.choose([r("e.x265", 9, langs=("English",))], CTX, dict(CFG, language_mode="keep"))[0] is None
    season = dict(CTX, season=1)
    assert rules.choose([r("ep.German.x265", 9, fullSeason=False, seasonNumber=1)], season, CFG)[0] is None
    assert rules.choose([r("s2.German.x265", 9, fullSeason=True, seasonNumber=2)], season, CFG)[0] is None
    assert rules.choose([r("s1.German.x265", 9, fullSeason=True, seasonNumber=1)], season, CFG)[0]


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
    assert json.loads(it["Dune (2021)"]["cand"])["guid"] == "d1"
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
    assert state["searches"] == 4          # Dune, Blockiert, Nur Englisch, Dark S1: keine Suche für Ausgeschlossene
    # zweiter Lauf: Abklingzeit, keine neuen Indexer-Suchen
    engine.run()
    assert httpx.get(MOCK + "/_state").json()["searches"] == 4


def test_auto_replaces_and_verifies(fresh):
    db.save_settings({"dry_run": False})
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
    before = httpx.get(MOCK + "/_state").json()["searches"]
    engine.run()
    assert httpx.get(MOCK + "/_state").json()["searches"] == before


def test_limits_recycle_bin_and_language_check(fresh):
    db.save_settings({"dry_run": False, "max_grabs": 1})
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
