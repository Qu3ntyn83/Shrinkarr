"""Schmaler Client für die v3-API von Radarr und Sonarr."""
import httpx

from . import db


class ArrError(Exception):
    pass


def enabled(system):
    return bool(db.get(f"{system}_url") and db.get(f"{system}_api_key"))


def call(system, method, path, body=None, timeout=60, **params):
    base = db.get(f"{system}_url").rstrip("/")
    name = system.capitalize()
    try:
        r = httpx.request(method, base + "/api/v3" + path, params=params or None, json=body,
                          headers={"X-Api-Key": db.get(f"{system}_api_key")}, timeout=timeout)
    except httpx.HTTPError as e:
        raise ArrError(f"{name} nicht erreichbar: {type(e).__name__}") from e
    if r.status_code in (401, 403):
        raise ArrError(f"{name}: API-Key ungültig")
    if r.status_code >= 400:
        detail = ""
        try:
            j = r.json()
            detail = "; ".join(x.get("errorMessage", "") for x in j) if isinstance(j, list) else j.get("message", "")
        except (ValueError, AttributeError):
            pass
        raise ArrError(f"{name}: HTTP {r.status_code} bei {path}" + (f" – {detail}" if detail else ""))
    try:
        return r.json()
    except ValueError:
        return None


def get(system, path, **params):
    return call(system, "GET", path, **params)


def test(system):
    if not enabled(system):
        return {"ok": False, "msg": "URL oder API-Key fehlt"}
    try:
        st = get(system, "/system/status")
        bin_path = recycle_bin(system)
    except ArrError as e:
        return {"ok": False, "msg": str(e)}
    return {"ok": True, "msg": f"{st.get('appName', system)} {st.get('version', '')}".strip(),
            "recycle_bin": bin_path}


def recycle_bin(system):
    return (get(system, "/config/mediamanagement") or {}).get("recycleBin") or ""


def excluded_tag_id(system, label):
    if not label:
        return None
    for t in get(system, "/tag") or []:
        if (t.get("label") or "").lower() == label.lower():
            return t["id"]
    return None


def releases(system, **params):
    """Interaktive Suche. Fragt die Indexer ab, deshalb langer Timeout und sparsam aufrufen."""
    return call(system, "GET", "/release", timeout=240, **params) or []


def grab(system, release):
    return call(system, "POST", "/release", body={"guid": release["guid"], "indexerId": release["indexerId"]},
                timeout=120)


def queue(system):
    key = "includeUnknownMovieItems" if system == "radarr" else "includeUnknownSeriesItems"
    return (get(system, "/queue", page=1, pageSize=1000, **{key: "false"}) or {}).get("records") or []
