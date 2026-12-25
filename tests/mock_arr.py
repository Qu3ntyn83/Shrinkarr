"""Nachgebildete Radarr-/Sonarr-API für Tests und Demo. Kein Ersatz für einen Test gegen echte Instanzen."""
import copy

from fastapi import FastAPI, HTTPException, Request

GB = 1024 ** 3
app = FastAPI()
S = {}


def q(qid, name, res, source, modifier="none"):
    return {"quality": {"id": qid, "name": name, "resolution": res, "source": source, "modifier": modifier},
            "revision": {"version": 1}}


BLURAY, WEBDL = q(7, "Bluray-1080p", 1080, "bluray"), q(3, "WEBDL-1080p", 1080, "webdl")
DVD, HD720 = q(2, "DVD", 480, "dvd"), q(6, "Bluray-720p", 720, "bluray")
REMUX, HDTV = q(30, "Remux-1080p", 1080, "bluray", "remux"), q(9, "HDTV-1080p", 1080, "tv")
DE, EN = {"id": 4, "name": "German"}, {"id": 1, "name": "English"}


def movie(mid, title, year, gb, runtime, codec="x264", tags=(), langs=(DE, EN), quality=None):
    return {"id": mid, "title": title, "year": year, "hasFile": True, "runtime": runtime, "tags": list(tags),
            "movieFile": {"id": 100 + mid, "size": int(gb * GB), "quality": copy.deepcopy(quality or BLURAY),
                          "languages": list(langs),
                          "mediaInfo": {"videoCodec": codec, "runTime": f"{runtime // 60}:{runtime % 60:02d}:00",
                                        "resolution": "720x576" if (quality or BLURAY)["quality"]["resolution"] < 700 else "1920x1080",
                                        "audioLanguages": "ger/eng"}}}


def rel(guid, title, gb, quality=BLURAY, langs=(DE,), rejections=("Existing file meets cutoff: Bluray-1080p",), **kw):
    return {"guid": guid, "indexerId": 1, "indexer": "MockIndexer", "title": title, "size": int(gb * GB),
            "quality": copy.deepcopy(quality), "languages": list(langs), "rejected": bool(rejections),
            "rejections": list(rejections), "protocol": "usenet", "downloadAllowed": True, **kw}


def reset():
    S.clear()
    S["movies"] = {m["id"]: m for m in [
        movie(1, "Dune", 2021, 40, 155),
        movie(2, "Kurzfilm", 2019, 2, 90),
        movie(3, "Blockiert", 2020, 30, 120),
        movie(4, "Nur Englisch", 2018, 25, 110),
        movie(5, "Geschützt", 2017, 35, 130, tags=[9]),
        movie(6, "Schon klein", 2022, 3.2, 240, codec="x265"),
        movie(7, "Remux", 2015, 28, 120, quality=REMUX),
        movie(8, "Alt", 1999, 1.4, 100, codec="xvid", quality=DVD),
        movie(9, "Avfilm", 2023, 2.9, 100, codec="AV1"),
    ]}
    S["movie_rel"] = {
        1: [rel("d1", "Dune.2021.German.DL.1080p.BluRay.x265-GRP", 9),
            rel("d2", "Dune.2021.1080p.BluRay.x265-ENG", 6, langs=(EN,)),
            rel("d3", "Dune.2021.German.1080p.BluRay.x265-TINY", 1.5),
            rel("d4", "Dune.2021.German.DL.1080p.WEB.h264-GRP", 7, quality=WEBDL),
            rel("d5", "Dune.2021.German.DL.1080p.BluRay.x264-BIG", 38),
            rel("d6", "Dune.2021.German.Subbed.1080p.BluRay.x265-SUB", 8, langs=()),
            rel("d7", "Dune.2021.German.DL.1080p.BluRay.x265-QUEUE", 8.5,
                rejections=("Release in queue is of equal or higher preference",)),
            rel("d8", "Dune.2021.German.DL.1080p.BluRay.x264-MID", 12)],
        3: [rel("b1", "Blockiert.2020.German.DL.1080p.BluRay.x265-GRP", 8)],
        7: [rel("r1", "Remux.2015.German.DL.1080p.BluRay.x264-GRP", 9, rejections=()),
            rel("r2", "Remux.2015.German.DL.1080p.HDTV.x264-GRP", 5, quality=HDTV, rejections=()),
            rel("r3", "Remux.2015.German.DL.1080p.BluRay.REMUX.AVC-GRP", 27, quality=REMUX, rejections=())],
        8: [rel("u1", "Alt.1999.German.DL.1080p.BluRay.x265-GRP", 3, rejections=()),
            rel("u2", "Alt.1999.German.DL.1080p.BluRay.x264-BIG", 12, rejections=()),
            rel("u3", "Alt.1999.German.DL.1080p.BluRay.x265-TINY", 1.2, rejections=()),
            rel("u4", "Alt.1999.German.DL.720p.BluRay.x264-GRP", 2.5, quality=HD720, rejections=()),
            rel("u5", "Alt.1999.German.1080p.HDTV.x264-GRP", 2.5, quality=HDTV, rejections=()),
            rel("u6", "Alt.1999.German.DL.1080p.BluRay.x265-NOPE", 2.8,
                rejections=("Bluray-1080p is not wanted in profile",))],
        9: [rel("a1", "Avfilm.2023.German.DL.1080p.BluRay.x265-GRP", 5),
            rel("a2", "Avfilm.2023.German.DL.1080p.BluRay.AV1-GRP", 2.5),
            rel("a3", "Avfilm.2023.German.DL.1080p.BluRay.x264-BIG", 20),
            rel("a4", "Avfilm.2023.German.DL.720p.BluRay.x265-GRP", 4, quality=HD720),
            rel("a5", "Avfilm.2023.German.DL.1080p.HDTV.x265-GRP", 4, quality=HDTV)],
        4: [rel("n1", "Nur.Englisch.2018.1080p.BluRay.x265-GRP", 7, langs=(EN,))],
    }
    eps = [{"id": 500 + i, "_ep": i + 1, "seriesId": 10, "seasonNumber": 1, "size": 6 * GB, "quality": copy.deepcopy(WEBDL),
            "languages": [DE], "mediaInfo": {"videoCodec": "h264", "runTime": "50:00", "resolution": "1920x1080",
                                             "audioLanguages": "ger"}} for i in range(10)]
    eps += [{"id": 600 + i, "_ep": i + 1, "seriesId": 10, "seasonNumber": 2, "size": 6 * GB, "quality": copy.deepcopy(WEBDL),
             "languages": [DE], "mediaInfo": {"videoCodec": "h264", "runTime": "50:00"}} for i in range(4)]
    S["epfiles"] = eps
    S["series_rel"] = [
        rel("s1", "Dark.S01.German.DL.1080p.WEB.x265-GRP", 18, quality=WEBDL, fullSeason=True, seasonNumber=1,
            rejections=("Existing file on disk is of equal or higher preference: WEBDL-1080p v1",)),
        rel("s2", "Dark.S01E01.German.DL.1080p.WEB.x265-GRP", 1.5, quality=WEBDL, fullSeason=False, seasonNumber=1),
        rel("s3", "Dark.S01.1080p.WEB.x265-ENG", 14, quality=WEBDL, langs=(EN,), fullSeason=True, seasonNumber=1),
    ]
    S["episode_rel"] = {}           # episodeId -> Releases für die folgenweise Suche
    S["queue"] = {"radarr": [], "sonarr": []}
    S["grabs"], S["commands"], S["searches"] = [], [], 0
    S["recycle"] = "/config/papierkorb"
    S["next_file"] = 900


reset()


def _series():
    def stats(season, total):
        files = [f for f in S["epfiles"] if f["seasonNumber"] == season]
        return {"episodeFileCount": len(files), "episodeCount": len(files), "totalEpisodeCount": total,
                "sizeOnDisk": sum(f["size"] for f in files)}
    return [{"id": 10, "title": "Dark", "runtime": 50, "tags": [],
             "seasons": [{"seasonNumber": 0, "statistics": stats(0, 0)}, {"seasonNumber": 1, "statistics": stats(1, 10)},
                         {"seasonNumber": 2, "statistics": stats(2, 8)}]}]


@app.get("/{system}/api/v3/system/status")
def status(system: str, request: Request):
    if request.headers.get("x-api-key") != "testkey":
        raise HTTPException(401)
    return {"appName": system.capitalize(), "version": "9.9.9"}


@app.get("/{system}/api/v3/config/mediamanagement")
def mm(system: str):
    return {"recycleBin": S["recycle"]}


@app.get("/{system}/api/v3/tag")
def tags(system: str):
    return [{"id": 9, "label": "no-shrink"}]


@app.get("/radarr/api/v3/movie")
def movies():
    return list(S["movies"].values())


@app.get("/radarr/api/v3/movie/{mid}")
def one_movie(mid: int):
    return S["movies"][mid]


@app.get("/sonarr/api/v3/series")
def series():
    return _series()


@app.get("/sonarr/api/v3/episodefile")
def episodefile(seriesId: int):
    return [{k: v for k, v in f.items() if k != "_ep"} for f in S["epfiles"]]


@app.get("/sonarr/api/v3/episode")
def episodes(seriesId: int, seasonNumber: int):
    files = sorted((f for f in S["epfiles"] if f["seasonNumber"] == seasonNumber), key=lambda f: f["_ep"])
    return [{"id": 1000 + f["_ep"], "episodeNumber": f["_ep"], "seasonNumber": seasonNumber, "episodeFileId": f["id"]}
            for f in files]


@app.get("/{system}/api/v3/release")
def release(system: str, movieId: int = 0, seriesId: int = 0, seasonNumber: int = -1, episodeId: int = 0):
    S["searches"] += 1
    if episodeId:
        return S["episode_rel"].get(episodeId, [])
    return S["movie_rel"].get(movieId, []) if system == "radarr" else S["series_rel"]


@app.post("/{system}/api/v3/release")
async def grab(system: str, request: Request):
    body = await request.json()
    pool = [r for rs in S["movie_rel"].items() for r in rs[1]] if system == "radarr" else \
        S["series_rel"] + [r for rs in S["episode_rel"].values() for r in rs]
    r = next((x for x in pool if x["guid"] == body["guid"]), None)
    if r is None:
        raise HTTPException(404, "Release nicht im Cache")
    S["grabs"].append(r["guid"])
    rec = {"downloadId": "DL" + r["guid"], "title": r["title"], "trackedDownloadState": "downloading",
           "trackedDownloadStatus": "ok", "status": "downloading", "_rel": r}
    if system == "radarr":
        rec["movieId"] = next(m for m, rs in S["movie_rel"].items() if r in rs)
    else:
        rec.update(seriesId=10, seasonNumber=r["seasonNumber"])
        if not r.get("fullSeason"):
            rec["episodeId"] = next(e for e, rs in S["episode_rel"].items() if r in rs)
    rec["id"] = 9000 + len(S["grabs"]) + len(S["queue"][system])
    S["queue"][system].append(rec)
    return r


@app.get("/{system}/api/v3/queue")
def queue(system: str):
    return {"records": [{k: v for k, v in r.items() if k != "_rel"} for r in S["queue"][system]]}


def _import(system, rec):
    r = rec["_rel"]
    S["next_file"] += 1
    codec = "x265" if "x265" in r["title"] else "x264"
    if system == "radarr":
        m = S["movies"][rec["movieId"]]
        m["movieFile"] = {**m["movieFile"], "id": S["next_file"], "size": r["size"],
                          "quality": copy.deepcopy(r["quality"]),
                          "mediaInfo": {**m["movieFile"]["mediaInfo"], "videoCodec": codec, "resolution": "1920x1080",
                                        "audioLanguages": S.get("new_audio", "ger/eng")}}
    elif rec.get("episodeId"):          # Einzelfolge: genau eine Datei ersetzen
        german = "german" in r["title"].lower()
        for i, f in enumerate(S["epfiles"]):
            if f["seasonNumber"] == rec["seasonNumber"] and f["_ep"] == rec["episodeId"] - 1000:
                S["epfiles"][i] = {**f, "id": S["next_file"] * 100, "size": r["size"],
                                   "languages": [DE, EN] if german else [EN],
                                   "mediaInfo": {**f["mediaInfo"], "videoCodec": codec,
                                                 "audioLanguages": "ger/eng" if german else "eng"}}
    else:
        old = [f for f in S["epfiles"] if f["seasonNumber"] == rec["seasonNumber"]]
        S["epfiles"] = [f for f in S["epfiles"] if f not in old] + [
            {**f, "id": S["next_file"] * 100 + i, "size": r["size"] // len(old),
             "languages": [DE, EN] if "german" in r["title"].lower() else [EN],
             "mediaInfo": {**f["mediaInfo"], "videoCodec": codec,
                           "audioLanguages": "ger/eng" if "german" in r["title"].lower() else "eng"}}
            for i, f in enumerate(old)]
    if S.get("with_sample"):            # Sample bleibt übrig: Eintrag hängt weiter blockiert in der Warteschlange
        rec.update(trackedDownloadState="importBlocked", trackedDownloadStatus="warning")
    else:
        S["queue"][system].remove(rec)


@app.post("/_advance")
def advance():
    """Download fertig: importieren, außer Film 3, dessen Import Radarr blockiert."""
    for system in ("radarr", "sonarr"):
        for rec in list(S["queue"][system]):
            if rec.get("movieId") == 3:
                rec.update(trackedDownloadState="importBlocked", trackedDownloadStatus="warning")
            else:
                _import(system, rec)
    return {"ok": True}


@app.get("/{system}/api/v3/history/{kind}")
def history(system: str, kind: str):
    return S.get("history", [])


@app.delete("/{system}/api/v3/queue/{qid}")
def queue_delete(system: str, qid: int, removeFromClient: str = "false"):
    S["queue"][system] = [r for r in S["queue"][system] if r["id"] != qid]
    S["commands"].append({"name": "QueueDelete", "id": qid, "removeFromClient": removeFromClient})
    return {}


@app.get("/{system}/api/v3/manualimport")
def manualimport(system: str, downloadId: str):
    rec = next(r for r in S["queue"][system] if r["downloadId"] == downloadId)
    return [{"path": "/downloads/" + rec["title"] + ".mkv", "movie": {"id": rec["movieId"]},
             "quality": BLURAY, "languages": [DE], "releaseGroup": "GRP",
             "rejections": [{"reason": "Not an upgrade for existing movie file", "type": "permanent"}]}] + ([
            {"path": "/downloads/" + rec["title"] + "/Sample/sample.mkv", "movie": {"id": rec["movieId"]},
             "quality": BLURAY, "languages": [DE], "rejections": [{"reason": "Sample", "type": "permanent"}]}]
            if S.get("with_sample") else [])


@app.post("/{system}/api/v3/command")
async def command(system: str, request: Request):
    body = await request.json()
    S["commands"].append(body)
    if body["name"] == "ManualImport":
        for f in body["files"]:
            rec = next(r for r in S["queue"][system] if r["downloadId"] == f["downloadId"])
            _import(system, rec)
    return {"id": 1}


@app.post("/_reset")
def do_reset():
    reset()
    return {"ok": True}


@app.get("/_state")
def state():
    return {"grabs": S["grabs"], "commands": S["commands"], "searches": S["searches"]}
