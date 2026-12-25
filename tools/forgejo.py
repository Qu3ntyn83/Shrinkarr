"""GitHub-Repos nach Forgejo spiegeln und lokale Klone auf Forgejo umstellen. GitHub bleibt das Hauptrepo.

  python3 tools/forgejo.py spiegeln      Pull-Spiegel für alle eigenen GitHub-Repos in Forgejo anlegen
  python3 tools/forgejo.py umstellen     Klone auf diesem Host suchen und origin auf Forgejo setzen
  python3 tools/forgejo.py pruefen       alle Spiegel mit Zeitpunkt des letzten Abgleichs zeigen, hängende markieren
  python3 tools/forgejo.py holen [Pfad]  Abgleich des Spiegels anstoßen, abwarten, dann git pull (Standard: aktueller Ordner)
Ohne LOS=ja zeigen spiegeln und umstellen nur an, was passieren würde. pruefen und holen laufen immer direkt.

Umgebung:
  FORGEJO_URL    Adresse der Forgejo-Instanz, z. B. https://forgejo.example.lan   (Pflicht)
  FORGEJO_TOKEN  Forgejo-Zugriffstoken mit write:repository und read:user          (spiegeln, pruefen; für holen freiwillig:
                 ohne Token holt holen nur den Stand, den Forgejo schon hat, also bis zu ein Intervall alt)
  FORGEJO_USER   dein Benutzername in Forgejo, unter dem die Spiegel liegen          (nur für umstellen)
  GITHUB_USER    GitHub-Benutzer, Standard Qu3ntyn83
  GITHUB_TOKEN   GitHub-Token mit Lesezugriff; nur nötig, damit auch private Repos gespiegelt werden
  INTERVALL      Abgleich-Intervall der Spiegel, Standard 10m0s
  WURZELN        Suchorte für umstellen, durch Doppelpunkt getrennt, Standard $HOME:/opt
  ALT_NACH       pruefen meldet Spiegel, deren letzter Abgleich länger her ist, in Minuten, Standard 60
Tokens nie in die Befehlszeile schreiben, sondern vorher mit  read -rs FORGEJO_TOKEN; export FORGEJO_TOKEN  einlesen.
"""
import datetime, json, os, re, subprocess, sys, time, urllib.error, urllib.request

GO = os.environ.get("LOS") == "ja"
BASE = os.environ.get("FORGEJO_URL", "").rstrip("/")
GH_USER = os.environ.get("GITHUB_USER", "Qu3ntyn83")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
GH_API = os.environ.get("GITHUB_API", "https://api.github.com").rstrip("/")


def http(url, token="", scheme="token", method="GET", body=None):
    headers = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": "forgejo-spiegel"}
    if token:
        headers["Authorization"] = f"{scheme} {token}"
    req = urllib.request.Request(url, method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        raw = urllib.request.urlopen(req, timeout=600).read()
        return 200, json.loads(raw) if raw.strip() else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")[:300]
    except (urllib.error.URLError, OSError) as e:          # nicht erreichbar, Name unbekannt, Zertifikat
        return 0, f"keine Verbindung zu {url.split('/api/')[0]}: {getattr(e, 'reason', e)}"


def github_repos():
    repos, page = [], 1
    while True:
        url = (f"{GH_API}/user/repos?affiliation=owner&per_page=100&page={page}" if GH_TOKEN
               else f"{GH_API}/users/{GH_USER}/repos?per_page=100&page={page}")
        code, data = http(url, GH_TOKEN, "Bearer")
        if code != 200:
            sys.exit(f"GitHub antwortet mit {code}: {data}")
        repos += data
        if len(data) < 100:
            return sorted(repos, key=lambda r: r["name"].lower())
        page += 1


def spiegeln():
    token = os.environ.get("FORGEJO_TOKEN", "")
    if not token:
        sys.exit("FORGEJO_TOKEN fehlt. Einlesen mit: read -rs FORGEJO_TOKEN; export FORGEJO_TOKEN")
    code, me = http(f"{BASE}/api/v1/user", token)
    if code != 200:
        sys.exit(f"Forgejo-Anmeldung fehlgeschlagen ({code}): {me}")
    owner, interval = me["login"], os.environ.get("INTERVALL", "10m0s")
    print(f"Forgejo-Benutzer: {owner} · GitHub: {GH_USER} · {'mit' if GH_TOKEN else 'ohne'} GitHub-Token"
          f"{'' if GH_TOKEN else ' (private Repos fehlen in der Liste)'}")
    made = skipped = failed = 0
    for r in github_repos():
        name, private = r["name"], bool(r.get("private"))
        code, existing = http(f"{BASE}/api/v1/repos/{owner}/{name}", token)
        if code == 200:
            kind = "Spiegel" if existing.get("mirror") else "KEIN Spiegel, eigenes Repo"
            print(f"  vorhanden ({kind})  {name}")
            skipped += 1
            continue
        if code != 404:                                    # nur 404 heißt sicher: gibt es noch nicht
            print(f"  FEHLER {code}          {name}: Abfrage in Forgejo gescheitert: {existing}")
            failed += 1
            continue
        tags = ", ".join(x for x in ("privat" if private else "öffentlich", "Fork" if r.get("fork") else "",
                                     "archiviert" if r.get("archived") else "") if x)
        if not GO:
            print(f"  würde anlegen       {name}  ({tags})")
            continue
        body = {"clone_addr": r["clone_url"], "repo_name": name, "repo_owner": owner, "service": "git", "mirror": True,
                "mirror_interval": interval, "private": private, "description": (r.get("description") or "")[:250],
                "wiki": False, "issues": False, "pull_requests": False, "releases": False, "labels": False, "milestones": False}
        if private:
            body.update(auth_username=GH_USER, auth_password=GH_TOKEN)
        code, res = http(f"{BASE}/api/v1/repos/migrate", token, method="POST", body=body)
        if code in (200, 201):
            print(f"  angelegt            {name}  ({tags})")
            made += 1
        else:
            print(f"  FEHLER {code}          {name}: {res}")
            failed += 1
    print(f"\n{made} angelegt, {skipped} schon vorhanden, {failed} Fehler." if GO
          else f"\nProbelauf: nichts angelegt, {skipped} schon vorhanden, {failed} Fehler. Mit LOS=ja ausführen.")


def git(path, *args):
    return subprocess.run(["git", "-C", path, *args], capture_output=True, text=True)


def umstellen():
    owner = os.environ.get("FORGEJO_USER", "")
    if not owner:
        sys.exit("FORGEJO_USER fehlt (dein Benutzername in Forgejo, unter dem die Spiegel liegen).")
    roots = [p for p in os.environ.get("WURZELN", f"{os.path.expanduser('~')}:/opt").split(":") if os.path.isdir(p)]
    pat = re.compile(rf"github\.com[:/]{re.escape(GH_USER)}/([^/\s]+?)(?:\.git)?/?$", re.I)
    found = changed = 0
    for root in roots:
        for dirpath, dirs, _ in os.walk(root):
            if dirpath[len(root):].count(os.sep) >= 3:
                dirs[:] = []
            if ".git" not in dirs:
                continue
            dirs[:] = []                                   # nicht in das Repo hinabsteigen
            url = git(dirpath, "remote", "get-url", "origin").stdout.strip()
            m = pat.search(url)
            if not m:
                continue
            found += 1
            new = f"{BASE}/{owner}/{m.group(1)}.git"
            ok = subprocess.run(["git", "ls-remote", "--heads", new], capture_output=True, text=True, timeout=60,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).returncode == 0
            if not ok:
                print(f"  NICHT erreichbar    {dirpath}\n                      {new}  (Spiegel fehlt oder Anmeldung nötig)")
                continue
            if not GO:
                print(f"  würde umstellen     {dirpath}\n                      {url} -> {new}")
                continue
            if git(dirpath, "remote", "get-url", "github").returncode != 0:
                git(dirpath, "remote", "add", "github", url)          # alter Weg bleibt als 'github' erhalten
            res = git(dirpath, "remote", "set-url", "origin", new)
            if res.returncode == 0:
                res = git(dirpath, "fetch", "origin")
            if res.returncode == 0:
                print(f"  umgestellt          {dirpath}")
                changed += 1
            else:
                git(dirpath, "remote", "set-url", "origin", url)
                print(f"  FEHLER, zurückgestellt  {dirpath}: {res.stderr.strip()}")
    print(f"\n{found} Klone gefunden in {', '.join(roots)}; {changed} umgestellt." if GO
          else f"\n{found} Klone gefunden in {', '.join(roots)}. Probelauf: nichts geändert. Mit LOS=ja ausführen.")


def zeit(text):
    """Zeitangabe aus der Forgejo-API als Sekunden seit 1970; 0, wenn noch nie abgeglichen."""
    try:
        t = datetime.datetime.fromisoformat((text or "").replace("Z", "+00:00")).timestamp()
        return t if t > 0 else 0
    except ValueError:
        return 0


def pruefen():
    token = os.environ.get("FORGEJO_TOKEN", "")
    if not token:
        sys.exit("FORGEJO_TOKEN fehlt. Einlesen mit: read -rs FORGEJO_TOKEN; export FORGEJO_TOKEN")
    limit, repos, page = int(os.environ.get("ALT_NACH", "60")), [], 1
    while True:
        code, data = http(f"{BASE}/api/v1/user/repos?limit=50&page={page}", token)
        if code != 200:
            sys.exit(f"Forgejo antwortet mit {code}: {data}")
        repos += data
        if len(data) < 50:
            break
        page += 1
    mirrors = sorted((r for r in repos if r.get("mirror")), key=lambda r: r["name"].lower())
    bad = 0
    for r in mirrors:
        t = zeit(r.get("mirror_updated"))
        age = (time.time() - t) / 60 if t else None
        note = "LEER" if r.get("empty") else "nie abgeglichen" if age is None else f"vor {age:.0f} min"
        hangs = bool(r.get("empty")) or age is None or age > limit
        bad += hangs
        print(f"  {'HÄNGT' if hangs else 'ok   '}  {r['name']:<32} {'privat' if r.get('private') else 'öffentlich':<10} {note}")
    print(f"\n{len(mirrors)} Spiegel, {bad} hängen (kein Abgleich seit über {limit} min, nie abgeglichen oder leer)."
          + (" Bei privaten Repos meist das GitHub-Token: abgelaufen oder von Forgejo nicht gespeichert." if bad else ""))
    sys.exit(1 if bad else 0)


def holen():
    path = sys.argv[2] if len(sys.argv) > 2 else "."
    url = git(path, "remote", "get-url", "origin").stdout.strip()
    m = re.match(rf"{re.escape(BASE)}/([^/]+)/([^/]+?)(?:\.git)?/?$", url)
    if not m:
        sys.exit(f"origin zeigt nicht auf {BASE}: {url or 'kein Git-Klon'}")
    token, api = os.environ.get("FORGEJO_TOKEN", ""), f"{BASE}/api/v1/repos/{m.group(1)}/{m.group(2)}"
    if not token:
        print("Ohne FORGEJO_TOKEN: kein Abgleich angestoßen, der Stand kann bis zu ein Intervall alt sein.")
    else:
        code, repo = http(api, token)
        if code != 200:
            sys.exit(f"Forgejo antwortet mit {code}: {repo}")
        if repo.get("mirror"):                             # eigenes Repo: nichts abzugleichen, direkt holen
            before = repo.get("mirror_updated")
            code, res = http(f"{api}/mirror-sync", token, method="POST")
            if code != 200:
                sys.exit(f"Abgleich nicht angestoßen ({code}): {res}")
            for _ in range(45):
                time.sleep(2)
                code, repo = http(api, token)
                if code == 200 and repo.get("mirror_updated") != before:
                    print("Spiegel abgeglichen.")
                    break
            else:
                print("Abgleich nach 90 s nicht bestätigt; hole den Stand, den Forgejo hat.")
    res = subprocess.run(["git", "-C", path, "pull", "--ff-only"])
    sys.exit(res.returncode)


if __name__ == "__main__":
    if not BASE.startswith("http"):
        sys.exit("FORGEJO_URL fehlt, z. B. FORGEJO_URL=https://forgejo.example.lan")
    {"spiegeln": spiegeln, "umstellen": umstellen, "pruefen": pruefen, "holen": holen}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
