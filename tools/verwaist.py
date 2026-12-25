"""Bericht verwaister Serien-Dateien neu erzeugen: Videodateien in Serienordnern, die Sonarr nicht verwaltet.

  SK=<Sonarr-API-Key> python3 tools/verwaist.py
Schreibt /var/tmp/verwaist.tsv (übersteht einen Neustart) für tools/aufraeumen.py. Ändert nichts, liest nur.
"""
import collections, json, os, unicodedata, urllib.request
G = 1024 ** 3
BASE, OUT = "/opt/mediarr/serien", "/var/tmp/verwaist.tsv"
VIDEO = {".mkv", ".mp4", ".avi", ".m4v", ".mpg", ".mpeg", ".wmv", ".ts", ".mov", ".divx", ".m2ts", ".flv", ".webm"}
nf = lambda p: unicodedata.normalize("NFC", p)
def api(path):
    req = urllib.request.Request("http://127.0.0.1:8989/api/v3" + path, headers={"X-Api-Key": os.environ["SK"]})
    return json.load(urllib.request.urlopen(req, timeout=300))
rows, stat, known = [], collections.Counter(), set()
allseries = api("/series")
for n, s in enumerate(allseries, 1):
    key = "/".join(s["path"].rstrip("/").split("/")[-2:]); folder = os.path.join(BASE, key); known.add(nf(key))
    if not os.path.isdir(folder): stat["Serienordner fehlt auf der Platte"] += 1; continue
    managed = {nf(os.path.join(folder, f["relativePath"])) for f in api(f"/episodefile?seriesId={s['id']}")}
    for root, _, names in os.walk(folder):
        for name in names:
            p = os.path.join(root, name)
            if os.path.splitext(name)[1].lower() in VIDEO and nf(p) not in managed:
                rows.append(("Serie: zusätzliche Datei im verwalteten Ordner", os.path.getsize(p), p))
    if n % 100 == 0: print(f"  {n}/{len(allseries)} Serien geprüft", flush=True)
for group in sorted(os.listdir(BASE)):                       # Ordner, die Sonarr gar nicht kennt
    gp = os.path.join(BASE, group)
    if group.startswith("!") or not os.path.isdir(gp): continue
    for name in sorted(os.listdir(gp)):
        sp = os.path.join(gp, name)
        if not os.path.isdir(sp) or nf(group + "/" + name) in known: continue
        for root, _, names in os.walk(sp):
            for f in names:
                if os.path.splitext(f)[1].lower() in VIDEO:
                    rows.append(("Serie: Ordner kennt Sonarr nicht", os.path.getsize(os.path.join(root, f)), os.path.join(root, f)))
with open(OUT, "w") as fh:
    for label, size, p in rows: fh.write(f"{label}\t{size}\t{p}\n")
for label in sorted({r[0] for r in rows}):
    sel = [r for r in rows if r[0] == label]
    print(f"{label}: {len(sel)} Dateien, {sum(r[1] for r in sel) / G:.0f} GB")
for k, v in stat.items(): print(f"{k}: {v}")
print(f"Bericht: {OUT}")
