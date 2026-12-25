"""Diagnose, liest nur: was hängt in der Sonarr-/Radarr-Warteschlange, und welche Filme liegen als 3D-Fassung vor.

  SK=<Sonarr-Key> RK=<Radarr-Key> python3 tools/diagnose.py
"""
import collections, json, os, re, sys, urllib.request

G = 1024 ** 3
TRASH = "/opt/mediarr/filme/!Trash!"
D3 = re.compile(r"(?<![a-z0-9])(3d|h?[ ._-]?sbs|h[ ._-]?ou|half[ ._-]?(sbs|ou)|anaglyph)(?![a-z0-9])", re.I)
VIDEO = (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".m2ts")


def get(base, key, path):
    req = urllib.request.Request(base + path, headers={"X-Api-Key": key})
    return json.load(urllib.request.urlopen(req, timeout=300))


def shrinkarr(state):
    try:
        return json.load(urllib.request.urlopen(f"http://127.0.0.1:8586/api/items?state={state}&limit=1000", timeout=60))
    except Exception as e:
        print(f"  (Shrinkarr nicht erreichbar: {e})")
        return []


def queue(name, base, key, unknown):
    recs = get(base, key, f"/api/v3/queue?page=1&pageSize=1000&{unknown}=true").get("records") or []
    groups = collections.defaultdict(list)
    for r in recs:
        groups[r.get("downloadId") or r.get("title")].append(r)
    print(f"\n== {name}: {len(recs)} Einträge in {len(groups)} Downloads")
    for rs in sorted(groups.values(), key=lambda rs: -len(rs)):
        r = rs[0]
        msgs = [r.get("errorMessage") or ""] + [m for sm in r.get("statusMessages") or [] for m in sm.get("messages") or []]
        msg = next((m.strip() for m in msgs if m and m.strip()), "")
        left = sum(x.get("sizeleft") or 0 for x in rs) / max(1, len(rs))
        print(f"  {len(rs):3d}×  {r.get('status')} / {r.get('trackedDownloadState')} / {r.get('trackedDownloadStatus')}"
              f"  {r.get('protocol')}  Rest {left / G:.1f} GB  seit {str(r.get('added') or '')[:16]}\n        {(r.get('title') or '')[:90]}"
              + (f"\n        Meldung: {msg[:200]}" if msg else ""))
    return recs


sk, rk = os.environ.get("SK"), os.environ.get("RK")
if not sk or not rk:
    sys.exit("SK und RK setzen (Sonarr- und Radarr-Key).")
queue("Sonarr", "http://127.0.0.1:8989", sk, "includeUnknownSeriesItems")
queue("Radarr", "http://127.0.0.1:7878", rk, "includeUnknownMovieItems")

print("\n== Shrinkarr: unterwegs und Fehler")
for state in ("geladen", "fehler"):
    for i in shrinkarr(state):
        print(f"  {state:8s} {i.get('title')} | {i.get('note') or ''}")

print("\n== Filme, die laut Dateiname als 3D-Fassung vorliegen")
replaced = {i.get("ref"): i for s in ("fertig",) for i in shrinkarr(s) if i.get("system") == "radarr"}
norm = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())
trash = [(os.path.getsize(os.path.join(root, x)), os.path.relpath(os.path.join(root, x), TRASH))
         for root, _, files in os.walk(TRASH) for x in files if x.lower().endswith(VIDEO)] if os.path.isdir(TRASH) else []
print(f"  Papierkorb {TRASH}: {len(trash)} Videodateien, {sum(t[0] for t in trash) / G:.0f} GB")
n = 0
for m in sorted(get("http://127.0.0.1:7878", rk, "/api/v3/movie"), key=lambda m: m.get("title") or ""):
    f = m.get("movieFile") or {}
    name = " ".join(str(f.get(k) or "") for k in ("relativePath", "sceneName", "edition"))
    if not f or not D3.search(name):
        continue
    n += 1
    by = "von Shrinkarr ersetzt" if str(m["id"]) in replaced else "nicht von Shrinkarr"
    key, title = norm(os.path.basename((m.get("path") or "").rstrip("/"))), norm(m.get("title"))
    old = [(sz, rel) for sz, rel in trash if (key and key in norm(rel)) or (len(title) > 4 and title in norm(rel))]
    print(f"  [{m['id']}] {m.get('title')} ({m.get('year')}) · {f.get('size', 0) / G:.1f} GB · {by}\n        {f.get('relativePath')}")
    print("        Papierkorb: " + (", ".join(f"{s / G:.1f} GB {x}" for s, x in sorted(old, reverse=True)[:2]) if old else "nichts gefunden"))
print(f"  Summe: {n} Filme")
