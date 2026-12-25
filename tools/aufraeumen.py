"""Verwaiste Serien-Dateien aufräumen: alte Fassungen, zu denen Sonarr bereits eine andere Datei verwaltet.

Liest /var/tmp/verwaist.tsv (erzeugt von tools/verwaist.py) und fragt Sonarr. Ohne LOS=ja wird nichts verschoben.
  SK=<Sonarr-API-Key> python3 tools/aufraeumen.py                      Übersicht je Serie
  SK=... SERIE="Outlander" python3 tools/aufraeumen.py                 eine Serie im Detail
  sudo SK=... SERIE="Outlander" LOS=ja python3 tools/aufraeumen.py     diese Serie verschieben
  SK=... SERIE="Outlander" REPARIEREN=ja python3 tools/aufraeumen.py  Samples aus Sonarr entfernen, Serie neu einlesen
  SK=... ALLE=ja REPARIEREN=ja python3 tools/aufraeumen.py            dasselbe für alle Serien, mit Kontrolle danach
Ziel ist /opt/mediarr/serien/!Aufraeumen!/, nicht Sonarrs Papierkorb. Serien mit abweichender Zählung bleiben außen vor.
"""
import collections, json, os, re, sys, time, unicodedata, urllib.request
G = 1024 ** 3
BASE, DEST = "/opt/mediarr/serien", "/opt/mediarr/serien/!Aufraeumen!"
ONLY, GO = os.environ.get("SERIE", ""), os.environ.get("LOS") == "ja"
nf = lambda p: unicodedata.normalize("NFC", p)
def api(path, method="GET", body=None):
    req = urllib.request.Request("http://127.0.0.1:8989/api/v3" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Api-Key": os.environ["SK"], "Content-Type": "application/json"})
    raw = urllib.request.urlopen(req, timeout=300).read()
    return json.loads(raw) if raw.strip() else None
REPORT = next((f for f in ("/var/tmp/verwaist.tsv", "/tmp/verwaist.tsv") if os.path.isfile(f)), None)
if not REPORT: sys.exit("Bericht fehlt. Erst erzeugen: SK=$SK python3 ~/shrinkarr/tools/verwaist.py")
if not os.environ.get("SK"): sys.exit("SK ist leer. Erst: SK=$(sudo docker exec sonarr sed -n 's:.*<ApiKey>\\(.*\\)</ApiKey>.*:\\1:p' /config/config.xml)")
rows = [l.rstrip("\n").split("\t") for l in open(REPORT)]
series = {nf("/".join(s["path"].rstrip("/").split("/")[-2:])): s for s in api("/series")}
rows = [(int(s), p) for label, s, p in rows if label.startswith("Serie: zusätzliche")]
pat = [re.compile(r"[Ss](\d{1,2})[ ._-]?[Ee](\d{1,3})"), re.compile(r"(?<!\d)(\d{1,2})x(\d{2,3})(?!\d)")]
info, dup, suspect, managed = {}, collections.defaultdict(list), set(), 0
for size, p in rows:
    rel = nf(p[len(BASE) + 1:]); key = "/".join(rel.split("/")[:2]); s = series.get(key)
    m = next((x.search(os.path.basename(rel)) for x in pat if x.search(os.path.basename(rel))), None)
    if not s or not m: continue
    if s["id"] not in info:
        files = {f["id"]: f for f in api(f"/episodefile?seriesId={s['id']}")}
        info[s["id"]] = {(e["seasonNumber"], e["episodeNumber"]): files.get(e.get("episodeFileId"))
                         for e in api(f"/episode?seriesId={s['id']}")}
    k = (int(m.group(1)), int(m.group(2)))
    if k not in info[s["id"]]: suspect.add(key)          # Zählung passt nicht zu Sonarr
    elif info[s["id"]][k]:
        t = info[s["id"]][k]
        # Bericht kann älter sein als der Sonarr-Stand: was Sonarr inzwischen selbst verwaltet, ist kein Altbestand
        if nf(os.path.join(BASE, key, t.get("relativePath") or "")) == nf(p): managed += 1
        else: dup[key].append((size, p, t, k))
GER = re.compile(r"(?<![a-z])(german|deutsch|ger)(?![a-z])", re.I)
def keep(p, t):
    """Altdatei ist laut Name deutsch, die verwaltete hat laut Sonarr keine deutsche Tonspur: nicht wegräumen."""
    audio = ((t.get("mediaInfo") or {}).get("audioLanguages") or "").lower()
    return bool(GER.search(os.path.basename(p)) or GER.search(os.path.basename(os.path.dirname(p)))) \
        and bool(audio) and not re.search(r"ger|deu", audio)
def sample(size, t):
    """Sonarr verwaltet für die Folge nur das Sample; die 'verwaiste' Datei ist die echte Folge."""
    return "sample" in (t.get("relativePath") or "").lower() or (t.get("size", 0) < 200 * 1024 ** 2 and size > 3 * t.get("size", 0))
RES = re.compile(r"(?<!\d)(2160|1080|720|576|480)[pi]", re.I)
def res(text):
    m = RES.search(text or ""); return int(m.group(1)) if m else 0
def better(p, t):
    """Altdatei ist laut Name höher aufgelöst als die verwaltete: nicht wegräumen, erst ansehen."""
    mine = (((t.get("quality") or {}).get("quality") or {}).get("resolution")) or res(t.get("relativePath"))
    old = res(os.path.basename(p)) or res(os.path.basename(os.path.dirname(p)))
    return bool(old and mine and old > mine)
FIX, ALL = os.environ.get("REPARIEREN") == "ja", os.environ.get("ALLE") == "ja"
pending = []
moved = same = total = kept = samples = higher = 0
log = open("/var/tmp/aufraeumen-log.tsv", "a") if GO else None
for key in sorted(dup, key=lambda k: -sum(x[0] for x in dup[k])):
    if key in suspect or (ONLY and ONLY.lower() not in key.lower()): continue
    items = dup[key]; ident = sum(1 for s, _, t, _ in items if t.get("size") == s)
    german = sum(1 for _, p, t, _ in items if keep(p, t))
    smp = [x for x in items if sample(x[0], x[2])]
    print(f"{sum(x[0] for x in items) / G:6.1f} GB {len(items):4d} Dateien, {ident:3d} bytegleich, {german:3d} deutsch statt "
          f"fremdsprachig, {len(smp):3d} ECHTE FOLGE (verwaltet ist nur das Sample)  {key}")
    if FIX and (ONLY or ALL) and smp:
        sid = series[key]["id"]
        # gelöscht wird nur, was auch dem Namen nach ein Sample ist; reine Größenfunde bleiben zur Ansicht stehen
        named = [x for x in smp if "sample" in (x[2].get("relativePath") or "").lower()]
        if len(named) < len(smp):
            print(f"   {len(smp) - len(named)} auffällig kleine verwaltete Dateien ohne 'sample' im Namen bleiben unangetastet")
        smp = named
        if smp:
            for fid in sorted({x[2]["id"] for x in smp}):
                api(f"/episodefile/{fid}", "DELETE")          # Sample wandert in Sonarrs Papierkorb
            cmd = api("/command", "POST", {"name": "RescanSeries", "seriesId": sid}) or {}
            pending.append((key, sid, cmd.get("id"), {x[3] for x in smp}))
            print(f"   {len(smp)} Samples aus Sonarr entfernt, Neueinlesen der Serie angestoßen")
    for size, p, t, _ in items:
        total += size; same += t.get("size") == size
        if sample(size, t):
            samples += 1
            if ONLY and not GO and not FIX:
                print(f"  ECHTE FOLGE {size / G:5.1f} GB  {os.path.basename(p)}\n        verwaltet ist das Sample: {t.get('relativePath')}")
            continue
        if keep(p, t):
            kept += 1
            if ONLY and not GO:
                print(f"  BEHALTEN (deutsch) {size / G:5.1f} GB  {os.path.basename(p)}\n        verwaltet: "
                      f"{(t.get('mediaInfo') or {}).get('audioLanguages')}  {t.get('relativePath')}")
            continue
        if better(p, t):
            higher += 1
            if ONLY and not GO:
                print(f"  BEHALTEN (höher aufgelöst) {size / G:5.1f} GB  {os.path.basename(p)}\n        verwaltet: {t.get('size', 0) / G:5.1f} GB  {t.get('relativePath')}")
            continue
        if ONLY and not GO:
            print(f"     {size / G:5.1f} GB  {p[len(BASE) + 1 + len(key) + 1:]}\n        verwaltet: {t.get('size', 0) / G:5.1f} GB  {t.get('relativePath')}")
        if GO and os.path.isfile(p):
            target = os.path.join(DEST, p[len(BASE) + 1:])
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.rename(p, target); log.write(f"{p}\t{target}\n"); moved += 1
if pending:
    # warten, bis Sonarr alle Serien neu eingelesen hat, dann je betroffener Folge prüfen, was jetzt verwaltet wird
    end = time.time() + 1800
    for key, sid, cid, eps in pending:
        while cid and time.time() < end and (api(f"/command/{cid}") or {}).get("status") not in ("completed", "failed", "aborted"):
            time.sleep(3)
    print("\nKontrolle nach dem Neueinlesen:")
    bad = 0
    for key, sid, cid, eps in pending:
        files = {f["id"]: f for f in api(f"/episodefile?seriesId={sid}")}
        now = {(e["seasonNumber"], e["episodeNumber"]): files.get(e.get("episodeFileId")) for e in api(f"/episode?seriesId={sid}")}
        miss = sorted(k for k in eps if not now.get(k))
        still = sorted(k for k in eps if now.get(k) and "sample" in (now[k].get("relativePath") or "").lower())
        bad += len(miss) + len(still)
        print(f"  {'OK    ' if not miss and not still else 'PRÜFEN'} {len(eps) - len(miss) - len(still):3d}/{len(eps):3d} Folgen zugeordnet  {key}")
        for label, ks in (("ohne Datei", miss), ("weiter Sample", still)):
            if ks: print(f"         {label}: " + " ".join("S%02dE%02d" % k for k in ks))
    print(f"Ergebnis: {bad} Folgen brauchen einen Blick." if bad else "Ergebnis: alle betroffenen Folgen haben jetzt eine echte Datei.")
print(f"\nAusgelassen wegen abweichender Zählung: {len(suspect & set(dup))} Serien")
print(f"Summe: {total / G:.0f} GB, davon bytegleiche Dateien: {same}")
print(f"Laut Bericht verwaist, von Sonarr inzwischen selbst verwaltet (übersprungen): {managed} Dateien")
print(f"Nicht angefasst, weil echte Folge und Sonarr nur das Sample verwaltet: {samples} Dateien")
print(f"Nicht angefasst, weil deutsch und die verwaltete Datei nicht: {kept} Dateien (gehören importiert statt weggeräumt)")
print(f"Nicht angefasst, weil höher aufgelöst als die verwaltete Datei: {higher} Dateien")
print(f"{moved} Dateien verschoben nach {DEST}, Protokoll /var/tmp/aufraeumen-log.tsv" if GO else "Probelauf: nichts verschoben.")
