"""Every update first saves the current program; a bad update is undone with one command (or RESTORE.bat)."""
import json
import types

import pytest

from ramai import backup, cli


@pytest.fixture()
def install(home, tmp_path):
    """A fake installed RAM AI (not a git folder) plus a data folder with a database."""
    root = tmp_path / "RAM_AI_app"
    (root / "ramai" / "ui").mkdir(parents=True)
    (root / "ramai" / "core.py").write_text("VERSION = '1.0'\n")
    (root / "ramai" / "ui" / "app.js").write_text("// one\n")
    (root / "README.md").write_text("readme 1\n")
    (root / ".venv").mkdir()
    (root / ".venv" / "big.bin").write_text("not copied")
    (root / "ramai" / "__pycache__").mkdir()
    (root / "ramai" / "__pycache__" / "x.pyc").write_text("cache")
    home.mkdir(parents=True, exist_ok=True)
    import sqlite3
    with sqlite3.connect(home / "ramai.db") as c:
        c.execute("CREATE TABLE t(x)"); c.execute("INSERT INTO t VALUES (42)")
    (home / "settings.json").write_text('{"a": 1}')
    return root


def test_a_backup_holds_the_program_and_a_data_snapshot(install, home):
    d = backup.make(install, version="1.0")
    assert (d / "app" / "ramai" / "core.py").read_text() == "VERSION = '1.0'\n"
    assert not (d / "app" / ".venv").exists() and not (d / "app" / "ramai" / "__pycache__").exists()
    assert (d / "data" / "ramai.db").exists() and (d / "data" / "settings.json").exists()
    bat = (d / "RESTORE.bat").read_text()
    assert str(install) in bat and "robocopy" in bat
    assert json.loads((d / "backup.json").read_text())["version"] == "1.0"
    assert backup.listing()[0]["version"] == "1.0"


def test_restore_puts_the_old_program_back_and_leaves_history_alone(install, home):
    backup.make(install, version="1.0")
    (install / "ramai" / "core.py").write_text("VERSION = '2.0' broken\n")
    (install / "ramai" / "new_in_2.py").write_text("x = 1\n")
    (home / "settings.json").write_text('{"a": 2}')
    b = backup.restore(root=install)
    assert b["version"] == "1.0" and (install / "ramai" / "core.py").read_text() == "VERSION = '1.0'\n"
    assert (home / "settings.json").read_text() == '{"a": 2}'          # today's settings are not rolled back
    assert (install / ".venv" / "big.bin").exists()


def test_only_the_newest_three_are_kept(install, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(backup.time, "strftime", lambda f, *a: f"stamp{int(t[0])}")
    for v in ("1", "2", "3", "4", "5"):
        backup.make(install, version=v)
        t[0] += 1
    assert [b["version"] for b in backup.listing()] == ["5", "4", "3"]


def test_a_development_folder_is_never_backed_up_or_restored_into(tmp_path, home):
    dev = tmp_path / "dev"
    (dev / ".git").mkdir(parents=True)
    with pytest.raises(RuntimeError):
        backup.make(dev)
    with pytest.raises(RuntimeError):
        backup.restore(root=dev)


def test_restore_with_nothing_saved_says_so(install):
    with pytest.raises(RuntimeError, match="No saved version"):
        backup.restore(root=install)


def test_update_saves_first_and_refuses_while_a_task_runs(install, monkeypatch):
    ran = []
    monkeypatch.setattr(cli, "ROOT", install)
    monkeypatch.setattr(cli.subprocess, "call", lambda *a, **k: ran.append(a) or 0)
    monkeypatch.setattr(cli, "_busy", lambda: ["summarise today's mail"])
    assert cli.cmd_update(None) == 1 and ran == [] and backup.listing() == []
    monkeypatch.setattr(cli, "_busy", lambda: [])
    assert cli.cmd_update(None) == 0 and len(ran) == 1 and len(backup.listing()) == 1


def test_rollback_command(install, monkeypatch):
    monkeypatch.setattr(cli, "ROOT", install)
    monkeypatch.setattr(cli, "_busy", lambda: [])
    stopped, started = [], []
    monkeypatch.setattr(backup, "stop_running", lambda root: stopped.append(root))
    monkeypatch.setattr(cli.subprocess, "Popen", lambda *a, **k: started.append(a))
    args = types.SimpleNamespace(list=False, name=None, yes=True, no_start=False)
    assert cli.cmd_rollback(args) == 1                                     # nothing saved yet
    backup.make(install, version="1.0")
    (install / "ramai" / "core.py").write_text("VERSION = '2.0'\n")
    assert cli.cmd_rollback(args) == 0
    assert (install / "ramai" / "core.py").read_text() == "VERSION = '1.0'\n" and stopped == [install] and len(started) == 1


def test_rollback_from_the_window_is_refused_in_a_development_copy(app):
    from fastapi.testclient import TestClient

    from ramai.server import create_api

    h = {"X-RAM-Token": "T"}
    with TestClient(create_api(app, "T", 8765), base_url="http://127.0.0.1:8765") as c:
        r = c.get("/api/update/backups", headers=h).json()
        assert r["dev"] is True                                            # the tests run from the git checkout
        assert c.post("/api/update/rollback", headers=h).status_code == 409
