"""A copy of the program is saved before every update, so a bad update can be undone in one step.

Each backup is a folder in %APPDATA%\\RAM_AI\\backups holding:
  app\\         the program files as they were (no .venv, no caches)
  data\\        a copy of the history database and settings at that moment (kept for safety; roll back does NOT overwrite
               your current history, so nothing done since the update is lost)
  RESTORE.bat   puts the program back even if the new version is too broken to start its own 'ramai rollback'
  backup.json   which version, when, which folder
The newest KEEP backups are kept. A development folder (one with .git) is never backed up over or restored into."""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

from .core import VERSION, data_dir

ROOT = Path(__file__).resolve().parents[1]
KEEP = 3
PARTS = ["ramai", "docs", "bin", "README.md", "HANDOVER.md", "requirements.txt", "requirements-workspace.txt", "Install_RAM_AI.bat",
         "Install_RAM_AI.ps1", "Uninstall_RAM_AI.bat", "Uninstall_RAM_AI.ps1", "Start_RAM_AI.bat", ".env.example", "get.ps1"]
SKIP = shutil.ignore_patterns("__pycache__", ".venv", ".pytest_cache", ".git", "*.pyc")


def is_dev(root: Path = ROOT) -> bool:
    return (root / ".git").exists()


def folder() -> Path:
    return data_dir() / "backups"


def _restore_bat(root: Path, version: str) -> str:
    r = str(root).rstrip("\\")
    stop = ("Get-CimInstance Win32_Process -Filter \\\"Name='pythonw.exe' OR Name='python.exe'\\\" | Where-Object { $_.ExecutablePath -and "
            f"$_.ExecutablePath.StartsWith('{r}\\', [StringComparison]::OrdinalIgnoreCase) -and $_.CommandLine -match '-m ramai(\\s|$)' }} | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    return ("@echo off\r\n"
            f"echo This puts RAM AI {version} back into {r}\r\n"
            "echo Your history and settings are not changed.\r\n"
            "pause\r\n"
            f"powershell -NoProfile -ExecutionPolicy Bypass -Command \"{stop}\"\r\n"
            f"robocopy \"%~dp0app\" \"{r}\" /E /NFL /NDL /NJH /NJS /NP\r\n"
            f"if exist \"{r}\\Start_RAM_AI.bat\" start \"\" \"{r}\\Start_RAM_AI.bat\"\r\n"
            "echo Done.\r\npause\r\n")


def make(root: Path = ROOT, reason: str = "before update", version: str = VERSION) -> Path:
    """Copy the program (and a snapshot of the data) into a new backup folder. Returns that folder."""
    if is_dev(root):
        raise RuntimeError("This is a development folder; it is not backed up or updated this way.")
    dest = folder() / f"RAM_AI_v{version}_{time.strftime('%Y%m%d_%H%M%S')}"
    n = 1
    while dest.exists():
        n += 1
        dest = dest.with_name(dest.name.rsplit("_n", 1)[0] + f"_n{n}")
    app = dest / "app"
    app.mkdir(parents=True)
    for part in PARTS:
        src = root / part
        if src.is_dir():
            shutil.copytree(src, app / part, ignore=SKIP)
        elif src.is_file():
            shutil.copy2(src, app / part)
    (dest / "data").mkdir()
    db = data_dir() / "ramai.db"
    if db.exists():   # sqlite's own backup: a consistent copy even while RAM AI is writing
        with sqlite3.connect(db) as s, sqlite3.connect(dest / "data" / "ramai.db") as d:
            s.backup(d)
    if (data_dir() / "settings.json").exists():
        shutil.copy2(data_dir() / "settings.json", dest / "data" / "settings.json")
    (dest / "RESTORE.bat").write_text(_restore_bat(root, version), encoding="ascii", errors="replace")
    (dest / "backup.json").write_text(json.dumps({"version": version, "made": time.time(), "reason": reason, "root": str(root)}, indent=2), "utf-8")
    prune()
    return dest


def listing() -> list[dict]:
    out = []
    for d in folder().glob("RAM_AI_v*") if folder().exists() else []:
        try:
            m = json.loads((d / "backup.json").read_text("utf-8"))
        except (OSError, ValueError):
            continue
        out.append({"name": d.name, "version": m.get("version"), "made": m.get("made", 0), "reason": m.get("reason"), "root": m.get("root"),
                    "made_text": time.strftime("%a %d %b %Y, %H:%M", time.localtime(m.get("made", 0))), "path": str(d)})
    return sorted(out, key=lambda b: b["made"], reverse=True)


def prune(keep: int = KEEP) -> None:
    for b in listing()[keep:]:
        shutil.rmtree(b["path"], ignore_errors=True)


def stop_running(root: Path = ROOT) -> None:
    """Stop the RAM AI started from this folder (not other copies, not this process)."""
    r = str(root).rstrip("\\") + "\\"
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" | Where-Object { $_.ExecutablePath -and "
          f"$_.ExecutablePath.StartsWith('{r}', [StringComparison]::OrdinalIgnoreCase) -and $_.CommandLine -match '-m ramai(\\s|$)' }} | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }")
    subprocess.call(["powershell", "-NoProfile", "-Command", ps])


def restore(name: str | None = None, root: Path = ROOT) -> dict:
    """Put a saved program back over `root`. History and settings are left as they are now."""
    if is_dev(root):
        raise RuntimeError("This is a development folder; use git there instead.")
    bs = listing()
    b = next((x for x in bs if x["name"] == name), None) if name else (bs[0] if bs else None)
    if not b:
        raise RuntimeError("No saved version to go back to." if not name else f"No saved version called {name}.")
    src = Path(b["path"]) / "app"
    for item in src.iterdir():
        if item.is_dir():
            shutil.copytree(item, root / item.name, dirs_exist_ok=True)
        else:
            shutil.copy2(item, root / item.name)
    return b
