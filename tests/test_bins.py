"""Papierkorb-Ordner vor Emby verstecken: Ignore-Dateien anlegen und frisch halten."""
import os
import time

import pytest

from app import bins, db


@pytest.fixture
def root(tmp_path, monkeypatch):
    db.init()
    db.conn().execute("DELETE FROM events")
    monkeypatch.setattr(bins, "ROOT", str(tmp_path))
    monkeypatch.setattr(bins, "_last", {})
    for name in ("RADARR_BIN", "SONARR_BIN", "EXTRA_BIN"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def events():
    return [(r["level"], r["msg"]) for r in db.conn().execute("SELECT level, msg FROM events ORDER BY id")]


def test_marks_configured_bin_for_emby(root, monkeypatch):
    monkeypatch.setenv("RADARR_BIN", "/opt/mediarr/filme/!Trash!")
    (root / "radarr").mkdir()
    bins.protect()
    assert (root / "radarr" / ".ignore").read_text() == ""            # Emby bis 4.8, Jellyfin
    assert (root / "radarr" / ".embyignore").read_text() == "*\n"     # Emby ab 4.9
    assert [lvl for lvl, _ in events()] == ["info"]


def test_unconfigured_slot_stays_untouched(root):
    (root / "sonarr").mkdir()                                         # Platzhalter-Mount ohne SONARR_BIN
    bins.protect()
    assert os.listdir(root / "sonarr") == []
    assert events() == []


def test_recreates_files_after_bin_was_emptied(root, monkeypatch):
    monkeypatch.setenv("EXTRA_BIN", "/opt/mediarr/serien/!Aufraeumen!")
    (root / "extra").mkdir()
    bins.protect()
    os.remove(root / "extra" / ".ignore")
    os.remove(root / "extra" / ".embyignore")
    bins.protect()
    assert sorted(os.listdir(root / "extra")) == [".embyignore", ".ignore"]


def test_refreshes_age_so_arr_cleanup_keeps_files(root, monkeypatch):
    """Radarr/Sonarr löschen im Papierkorb alles, was älter ist als die eingestellte Frist."""
    monkeypatch.setenv("RADARR_BIN", "/x")
    (root / "radarr").mkdir()
    bins.protect()
    old = time.time() - 2 * 86400
    for name in (".ignore", ".embyignore"):
        os.utime(root / "radarr" / name, (old, old))
    bins.protect()
    for name in (".ignore", ".embyignore"):
        assert time.time() - os.path.getmtime(root / "radarr" / name) < 60


def test_fresh_files_are_left_alone(root, monkeypatch):
    monkeypatch.setenv("RADARR_BIN", "/x")
    (root / "radarr").mkdir()
    bins.protect()
    stamp = time.time() - 3600
    os.utime(root / "radarr" / ".ignore", (stamp, stamp))
    bins.protect()
    assert abs(os.path.getmtime(root / "radarr" / ".ignore") - stamp) < 1
    assert len(events()) == 1                                         # kein zweiter Eintrag ohne Änderung


def test_repairs_wrong_content(root, monkeypatch):
    monkeypatch.setenv("RADARR_BIN", "/x")
    (root / "radarr").mkdir()
    (root / "radarr" / ".embyignore").write_text("")                  # leer wirkt in Emby 4.9 nicht
    bins.protect()
    assert (root / "radarr" / ".embyignore").read_text() == "*\n"


def test_missing_mount_warns_once_and_does_not_raise(root, monkeypatch):
    monkeypatch.setenv("SONARR_BIN", "/opt/mediarr/serien/!Trash!")   # gesetzt, aber Ordner nicht eingebunden
    bins.protect()
    bins.protect()
    warns = [msg for lvl, msg in events() if lvl == "warn"]
    assert len(warns) == 1 and "/opt/mediarr/serien/!Trash!" in warns[0]


def test_read_only_mount_warns_and_recovers(root, monkeypatch):
    monkeypatch.setenv("RADARR_BIN", "/x")
    (root / "radarr").mkdir()
    real_open = open

    def deny(path, mode="r", *a, **kw):
        if "w" in mode and str(path).startswith(str(root)):
            raise PermissionError(13, "Permission denied")
        return real_open(path, mode, *a, **kw)

    monkeypatch.setattr("builtins.open", deny)
    bins.protect()
    assert [lvl for lvl, _ in events()] == ["warn"]
    monkeypatch.setattr("builtins.open", real_open)
    bins.protect()
    assert (root / "radarr" / ".embyignore").read_text() == "*\n"
    assert [lvl for lvl, _ in events()] == ["warn", "info"]


def test_scheduler_tick_protects_even_without_nightly_run(root, monkeypatch):
    """Nach „Papierkorb leeren“ in Radarr sollen die Dateien binnen einer Minute zurück sein, nicht erst nachts."""
    from app import main
    db.conn().execute("DELETE FROM settings")
    db.conn().execute("DELETE FROM items")
    db.save_settings({"auto_enabled": False})
    monkeypatch.setenv("RADARR_BIN", "/x")
    (root / "radarr").mkdir()
    main._tick("")
    assert (root / "radarr" / ".embyignore").read_text() == "*\n"


def test_scheduler_tick_survives_bin_failure(root, monkeypatch):
    from app import main
    db.conn().execute("DELETE FROM settings")
    db.conn().execute("DELETE FROM items")
    db.save_settings({"auto_enabled": False})
    monkeypatch.setattr(bins, "protect", lambda: 1 / 0)
    assert main._tick("gestern") == "gestern"                         # Zeitplan läuft weiter
    assert any("ZeroDivisionError" in msg for _, msg in events())
