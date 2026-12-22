"""Find files quickly: every drive at the same time, names first, nothing scanned twice, and no waiting for a network folder that is
not reachable. Words inside documents come from Windows' own index where it has one."""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path

from ..policy import is_blocked

# machine-made folders: huge, and never where a person keeps a document (searched when asked for by name with root=)
NOISE = {"node_modules", "__pycache__", "site-packages", ".git", ".venv", "venv", "$recycle.bin", "system volume information", "windows",
         "program files", "program files (x86)", "programdata", "appdata", "winsxs", "$windows.~bt", "windows.old", "recovery", "perflogs"}


def distinct(starts: list[str]) -> list[str]:
    """Without folders that lie inside another one of the list; the user's own folders first, network last."""
    norm = {s: os.path.normcase(os.path.abspath(s)).rstrip("\\") + "\\" for s in starts}
    keep: list[str] = []
    for s in sorted(norm, key=lambda x: len(norm[x])):
        if not any(norm[s].startswith(norm[k]) for k in keep):
            keep.append(s)
    return sorted(keep, key=is_network)


def is_network(p: str) -> bool:
    return p.startswith("\\\\")


class Walk:
    """One thread per start folder; breadth first, so things near the top are found first."""

    def __init__(self, starts: list[str], accept, stop, prune: bool = True):
        self.accept, self.stop, self.prune = accept, stop, prune
        self.hits: list = []
        self.scanned = 0
        self.closed = False
        self.bad: list[str] = []
        self.threads = {s: threading.Thread(target=self._one, args=(s,), daemon=True) for s in starts}

    def _one(self, start: str) -> None:
        todo = deque([start])
        while todo and not self.closed and not self.stop():
            d = todo.popleft()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if self.closed:
                            return
                        try:
                            if e.is_dir(follow_symlinks=False):
                                if not e.is_junction() and not (self.prune and e.name.lower() in NOISE) and not is_blocked(e.path):
                                    todo.append(e.path)
                                continue
                            self.scanned += 1
                            hit = self.accept(e)
                        except OSError:
                            continue
                        if hit and not is_blocked(e.path):
                            self.hits.append(hit)
            except OSError:
                if d == start:
                    self.bad.append(start)           # not there right now (network off, drive unplugged)
                continue             # no permission, or gone

    def run(self, seconds: float, network_extra: float = 2.0) -> list[str]:
        """Returns the start folders that were not searched to the end."""
        for t in self.threads.values():
            t.start()
        end = time.monotonic() + seconds
        for s, t in self.threads.items():
            if not is_network(s):
                t.join(max(0.0, end - time.monotonic()))
        soon = min(end, time.monotonic() + network_extra)      # a network folder gets a fair chance, not the whole time
        for s, t in self.threads.items():
            if is_network(s):
                t.join(max(0.0, soon - time.monotonic()))
        left = [s for s, t in self.threads.items() if t.is_alive() or s in self.bad]
        self.closed = True
        return left


def names(starts: list[str], terms: list[str], exts: set[str], after, before, limit: int, stop, seconds: float = 12.0, prune: bool = True) -> dict:
    def accept(e):
        name = e.name.lower()
        if exts and os.path.splitext(name)[1] not in exts:
            return None
        in_name = all(t in name for t in terms)
        if not in_name and not all(t in e.path.lower() for t in terms):
            return None
        st = e.stat()
        if (after and st.st_mtime < after) or (before and st.st_mtime > before):
            return None
        return (not in_name, -st.st_mtime, e.path, st.st_size)

    w = Walk(distinct(starts), accept, stop, prune)
    left = w.run(seconds)
    hits = sorted(list(w.hits))      # the words in the file's own name first, then newest first
    return {"hits": [(p, size, -m) for _f, m, p, size in hits[:limit]], "found": len(hits), "scanned": w.scanned, "left": left}


def _esc(s: str) -> str:
    return s.replace("'", "''")


def indexed_text(starts: list[str], terms: list[str], limit: int = 60) -> tuple[list[str], list[str]]:
    """(files whose text has all the words, start folders Windows has an index of). Empty when the index cannot be used."""
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        con = win32com.client.Dispatch("ADODB.Connection")
        con.CommandTimeout = 8
        con.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
    except Exception:
        return [], []

    def ask(sql: str, n: int) -> list[str]:
        rs = win32com.client.Dispatch("ADODB.Recordset")
        rs.Open(sql, con)
        out = []
        while not rs.EOF and len(out) < n:
            out.append(str(rs.Fields.Item(0).Value or ""))
            rs.MoveNext()
        rs.Close()
        return out

    words = [t.replace('"', "") for t in terms if t.replace('"', "").strip()]
    files, covered = [], []
    try:
        for s in starts:
            if is_network(s):
                continue
            scope = f"SCOPE='file:{_esc(s)}'"
            try:
                if not ask(f"SELECT TOP 1 System.ItemPathDisplay FROM SystemIndex WHERE {scope}", 1):
                    continue
                covered.append(s)
                if words:
                    cond = " AND ".join(f"CONTAINS(System.Search.Contents,'\"{_esc(w)}*\"')" for w in words)
                    files += ask(f"SELECT TOP {limit} System.ItemPathDisplay FROM SystemIndex WHERE {scope} AND {cond} ORDER BY System.DateModified DESC", limit)
            except Exception:
                continue
    finally:
        try:
            con.Close()
        except Exception:
            pass
    return [f for f in files if f and not is_blocked(Path(f))], covered
