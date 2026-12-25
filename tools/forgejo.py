"""GitHub-Repos nach Forgejo spiegeln und lokale Klone auf Forgejo umstellen. GitHub bleibt das Hauptrepo.

  python3 tools/forgejo.py spiegeln      Pull-Spiegel für alle eigenen GitHub-Repos in Forgejo anlegen
  python3 tools/forgejo.py umstellen     Klone auf diesem Host suchen und origin auf Forgejo setzen
Ohne LOS=ja wird nur angezeigt, was passieren würde.

Umgebung:
  FORGEJO_URL    Adresse der Forgejo-Instanz, z. B. https://forgejo.example.lan   (Pflicht)
  FORGEJO_TOKEN  Forgejo-Zugriffstoken mit write:repository und read:user          (nur für spiegeln)
  FORGEJO_USER   dein Benutzername in Forgejo, unter dem die Spiegel liegen          (nur für umstellen)
  GITHUB_USER    GitHub-Benutzer, Standard Qu3ntyn83
  GITHUB_TOKEN   GitHub-Token mit Lesezugriff; nur nötig, damit auch private Repos gespiegelt werden
  INTERVALL      Abgleich-Intervall der Spiegel, Standard 10m0s
  WURZELN        Suchorte für umstellen, durch Doppelpunkt getrennt, Standard $HOME:/opt
Tokens nie in die Befehlszeile schreiben, sondern vorher mit  read -rs FORGEJO_TOKEN; export FORGEJO_TOKEN  einlesen.
"""
import json, os, re, subprocess, sys, urllib.error, urllib.request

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
          else "\nProbelauf: nichts angelegt. Mit LOS=ja ausführen.")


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
            if res.returncode == 0 and git(dirpath, "fetch", "origin").returncode == 0:
                print(f"  umgestellt          {dirpath}")
                changed += 1
            else:
                git(dirpath, "remote", "set-url", "origin", url)
                print(f"  FEHLER, zurückgestellt  {dirpath}: {res.stderr.strip()}")
    print(f"\n{found} Klone gefunden in {', '.join(roots)}; {changed} umgestellt." if GO
          else f"\n{found} Klone gefunden in {', '.join(roots)}. Probelauf: nichts geändert. Mit LOS=ja ausführen.")


if __name__ == "__main__":
    if not BASE.startswith("http"):
        sys.exit("FORGEJO_URL fehlt, z. B. FORGEJO_URL=https://forgejo.example.lan")
    {"spiegeln": spiegeln, "umstellen": umstellen}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: sys.exit(__doc__))()
