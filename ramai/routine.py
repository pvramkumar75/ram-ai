"""Routine steps that run without an approval prompt.

A command counts as routine only if RAM AI can see that it just LOOKS at the PC: the date, running programs, memory,
the power plan, which files and folders exist. Or that it opens a document from one of your approved folders.
Anything else asks, as before: changing, deleting, copying or moving anything, reading what is inside files, anything
that reaches the network or another computer, starting other programs, or anything RAM AI cannot fully read.
This is an allow-list: a command is routine only if every part of it is on the list, so the doubtful cases ask.

Mails, WhatsApp messages, changes to routines, mouse and keyboard control and Python scripts always ask as before."""
from __future__ import annotations

import re
from pathlib import Path

# verb-noun commands that only read (some read-verbs are left out on purpose: they read file contents or secrets)
VERBS = {"get", "select", "where", "sort", "format", "measure", "group", "compare", "foreach", "resolve", "split", "join"}
EXTRA = {"test-path", "out-string", "out-null", "out-host", "write-output", "write-host", "convertto-json", "convertto-csv",
         "convertto-html", "start-sleep"}
DENY = {"get-content", "get-clipboard", "get-credential", "get-history", "get-secret", "get-storedcredential", "get-psreadlineoption",
        "get-pfxcertificate", "get-authenticodesignature", "select-string", "format-hex"}
ALIASES = {"ls", "dir", "gci", "gps", "ps", "gsv", "gcim", "gwmi", "gi", "gp", "gdr", "gl", "pwd", "select", "where", "?", "%", "foreach",
           "sort", "ft", "fl", "fw", "measure", "group", "echo", "write", "hostname", "whoami", "systeminfo", "tasklist", "ipconfig",
           "powercfg", "ver", "date", "sleep", "if", "else", "elseif", "for", "foreach", "while", "switch", "try", "catch", "finally",
           "return", "break", "continue", "exit", "in", "true", "false", "null", "where.exe", "hostname.exe", "whoami.exe",
           "systeminfo.exe", "tasklist.exe", "ipconfig.exe", "powercfg.exe"}
EXE_ARGS = {   # programs allowed only with these switches
    "powercfg": re.compile(r"^(/(query|q|getactivescheme|list|l|requests|a|availablesleepstates|lastwake)\b|scheme_current\b|sub_\w+\b|[0-9a-f-]{8,}\b|\s)+$", re.I),
    "ipconfig": re.compile(r"^(/all|\s)*$", re.I),
    "tasklist": re.compile(r"^(/(v|svc|fo|nh|fi)\b|\s|\"[^\"]*\"|csv|table|list)*$", re.I),
}
METHODS = {"tostring", "trim", "trimend", "trimstart", "toupper", "tolower", "substring", "replace", "split", "contains", "startswith",
           "endswith", "padleft", "padright", "gettype", "indexof", "toshortdatestring", "tolongdatestring", "toshorttimestring",
           "adddays", "addhours", "addminutes", "addseconds", "tolocaltime", "touniversaltime", "equals", "compareto", "round",
           "floor", "ceiling", "max", "min", "abs", "getfolderpath", "getfilename", "getextension", "getdirectoryname",
           "getfilenamewithoutextension", "combine", "join", "isnullorempty", "isnullorwhitespace", "format", "parse", "tryparse",
           "now", "today", "getenvironmentvariable"}
STATIC = re.compile(r"\[(system\.)?(math|datetime|timespan|string|int|int32|int64|double|decimal|environment|io\.path|char|convert|"
                    r"globalization\.cultureinfo)\]::\s*(\w+)", re.I)
ENV_READ = {"getfolderpath", "getenvironmentvariable", "osversion", "machinename", "username", "processorcount", "is64bitoperatingsystem",
            "userdomainname", "systemdirectory", "tickcount", "tickcount64", "newline", "currentdirectory", "version"}
NEVER = re.compile(r"\\\\|[`]|-computername\b|-cimsession\b|-session\b|-encodedcommand\b|\b(iex|icm|saps|spps|kill|del|erase|rd|rmdir|ri|rm|"
                   r"mv|move|cp|copy|cpi|mi|ni|md|mkdir|sc|set|sv|nal|sal|ise|curl|wget|iwr|irm|start|ii|cd|chdir|sl|pushd|popd|"
                   r"reg|wmic|net|netsh|sc\.exe|schtasks|bitsadmin|certutil|mshta|rundll32|regsvr32|cmd|powershell|pwsh|"
                   r"msiexec|winget|choco|pip|python|py|node|git)\b(?!-)", re.I)
DOCS = {".xlsx", ".xls", ".xlsm", ".csv", ".docx", ".doc", ".pdf", ".pptx", ".ppt", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".bmp"}
OPEN = re.compile(r"^\s*(?:Start-Process|Invoke-Item)\s+(?:-FilePath\s+|-Path\s+)?(['\"])([^'\"$`]+)\1\s*$", re.I)


def _open_doc(app, seg: str) -> bool:
    """`Start-Process "C:\\...\\report.xlsx"`: open a document from an approved folder in its usual program."""
    m = OPEN.match(seg)
    if not m:
        return False
    p = Path(m.group(2))
    if p.suffix.lower() not in DOCS:
        return False
    try:
        app.policy.resolve(str(p), must_exist=True)       # raises unless it is inside a folder you approved
        return True
    except Exception:
        return False


def _subexpressions(inner: str) -> list[str] | None:
    """The code inside each $( ) of a double-quoted text. None if it holds quotes or does not close (cannot be split safely)."""
    if "'" in inner or '""' in inner:
        return None
    subs, i = [], 0
    while (k := inner.find("$(", i)) >= 0:
        depth, j = 0, k + 1
        while j < len(inner):
            depth += {"(": 1, ")": -1}.get(inner[j], 0)
            if depth == 0:
                break
            j += 1
        if depth:
            return None
        subs.append(inner[k + 2:j])
        i = j + 1
    return subs


def _mask(s: str) -> str | None:
    """Quoted text replaced by empty quotes and comments removed, so only real code is checked. Text in double quotes is
    kept when it holds $( ), because that part runs. None when the command uses something this cannot read reliably."""
    if re.search(r"@['\"]|--%|[`\u2018\u2019\u201a\u201b\u201c\u201d\u201e]", s):    # here-strings, escapes, curly quotes
        return None
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c in "'\"":
            j = i + 1
            while True:
                k = s.find(c, j)
                if k < 0:
                    return None
                if k + 1 < n and s[k + 1] == c:        # '' or "" inside the text
                    j = k + 2
                    continue
                break
            inner = s[i + 1:k]
            if c == '"' and "$(" in inner:                 # only the $( … ) parts of "text $(code) text" run
                subs = _subexpressions(inner)
                if subs is None:
                    return None
                out.append(" " + " ".join(f"({x})" for x in subs) + " ")
            else:
                out.append(c + c)
            i = k + 1
        elif c == "#":
            k = s.find("\n", i)
            i = n if k < 0 else k
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _segments(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[|;\n{}()]", text) if s.strip()]


def why(app, name: str, args) -> str | None:
    """A short reason when this step is routine (runs without asking), else None."""
    if name != "run_command" or not app.settings.get("auto_routine", True):
        return None
    cmd = (getattr(args, "command", "") or "").strip()
    if not cmd or len(cmd) > 3000 or getattr(args, "cwd", None):
        return None
    shell = getattr(args, "shell", "powershell")
    if shell == "cmd":
        first, _, rest = cmd.partition(" ")
        first = first.lower().removesuffix(".exe")
        ok = first in ("ver", "hostname", "whoami", "systeminfo") and not rest.strip() or \
            first in EXE_ARGS and EXE_ARGS[first].match(rest) and not re.search(r"[&|<>^%]", cmd)
        return "routine: only reads information" if ok else None
    # each line of the form `Start-Process "file"` may open a document from an approved folder; the rest must only read
    opened, rest = 0, []
    for stmt in re.split(r"[;\n]", cmd):
        if _open_doc(app, stmt):
            opened += 1
        elif stmt.strip():
            rest.append(stmt)
    if "\\\\" in cmd:                                     # \\server paths reach other computers
        return None
    lit = _mask("\n".join(rest))
    if lit is None:
        return None
    lit = re.sub(r"\d?\*?>\s*\$null|2>&1", " ", lit, flags=re.I)
    if re.search(r"[<>&]|::\s*\w+\s*=", lit) or NEVER.search(lit):
        return None
    for m in re.finditer(r"\[[\w.]+\]::\s*(\w+)", lit):
        s = STATIC.match(lit, m.start())
        if not s or (s.group(2).lower() == "environment" and s.group(3).lower() not in ENV_READ):
            return None
    for m in re.finditer(r"\.(\w+)\s*\(", lit):
        if m.group(1).lower() not in METHODS:
            return None
    for m in re.finditer(r"(?<![\w$-])([A-Za-z]+)-([A-Za-z][A-Za-z0-9]*)\b", lit):
        word = f"{m.group(1)}-{m.group(2)}".lower()
        if word in DENY or not (m.group(1).lower() in VERBS or word in EXTRA):
            return None
    for seg in _segments(lit):
        seg = re.sub(r"^(\$[\w:]+(\.\w+)*|\w+)\s*[+\-*/]?=\s*", "", seg).strip()   # `$x = …` or `Name = …` in @{…}
        if not seg:
            continue
        words = seg.split()
        head = words[0].lower().strip(",")
        if not head:
            continue
        if head in ("%", "foreach", "foreach-object") and any(not w.startswith("-") for w in words[1:]):
            return None                                        # `% Kill` runs a method on every item
        if head != "." and head[0] in "$[\"'@0123456789-,+!:=/*." or head in ALIASES or "-" in head:
            exe = head.removesuffix(".exe")
            if exe in EXE_ARGS and not EXE_ARGS[exe].match(seg[len(head):]):
                return None
            continue
        return None
    if opened and not rest:
        return "routine: opens a document from your folders"
    return "routine: only reads information" + (" and opens a document from your folders" if opened else "")
