"""Find long-running processes started by Claude Code sessions.

A Claude Code session is a claude.exe (or the npm CLI under node). Every Bash or
PowerShell tool call runs inside a wrapper shell that is a direct child of the
session; anything still alive under those wrappers is a job. MCP servers are the
other direct children and are ignored, except apps they launch (Godot, Blender).
Processes whose parent died while their working folder is inside a project root
are reported as orphans: detached jobs that outlived their shell or session.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import psutil

from . import startup

PROJECT_ROOTS = [
    Path(r"D:\Projects"),
    Path.home() / "Documents" / "Projects",
]
# Plumbing that never counts as a job on its own.
SHELLS = {
    "bash.exe", "sh.exe", "cmd.exe", "pwsh.exe", "powershell.exe", "conhost.exe",
    "chcp.com", "tail.exe", "tee.exe", "head.exe", "timeout.exe",
}
PIPE_TOOLS = {"grep.exe", "sed.exe", "awk.exe", "gawk.exe", "cat.exe", "sort.exe", "uniq.exe",
              "wc.exe", "xargs.exe", "cut.exe", "tr.exe", "sleep.exe"}
# Git Bash's own programs. Each command in a bash loop is started through a fork
# process that exits at once, so these always look parentless.
MSYS_TOOL = re.compile(r"[\\/]Git[\\/](usr[\\/])?bin[\\/]", re.I)
LOOP = re.compile(r"\b(until|while|for)\b")
MCP_APPS = re.compile(r"godot|blender", re.I)
RUNWATCH_SELF = re.compile(r"-m runwatch (tray|board)")
CODEX_BOOT = 60  # seconds after a Codex server starts during which its children are its own helpers
CONFIG_DIR = Path(os.environ.get("APPDATA", Path.home())) / "Runwatch"
IGNORE_FILE = CONFIG_DIR / "ignore.txt"
WRAPPER_MARK = re.compile(r"__claudeCodeScript|claude-[0-9a-f]{4}-cwd")
BASH_EVAL = re.compile(r"eval '(.*)' < /dev/null", re.S)
# Codex's own tool runtimes (JS REPL, computer use, bundled plugins, MCP servers).
# They come and go with its threads, so they are plumbing, not jobs.
CODEX_TOOL = re.compile(r"[\\/]OpenAI[\\/]Codex[\\/]|[\\/]\.codex[\\/]plugins|mcp", re.I)
SCRIPT = re.compile(r"\.(py|pyw|mjs|cjs|js|ts|ps1|sh|bat|cmd|jar|rb|gd|lua)$", re.I)
VALUE_FLAGS = {"--import", "-r", "--require", "--loader", "-c", "--directory", "--project"}
WHY = {
    "shell": "Started by a Claude session in {session}",
    "mcp": "Opened by an MCP server ({session})",
    "codex": "Started by Codex",
    "orphan": "Orphan: whatever started it has exited, so nothing will stop it",
    "startup": "Starts with Windows ({session})",
    "app": "App with an open window (its launcher has exited)",
}


@dataclass
class Job:
    key: str  # stable across scans: root pid + create time
    root: int  # pid whose tree "Stop" kills
    label: str
    project: str
    session: str
    kind: str  # "shell", "mcp", "codex", "startup", "app" or "orphan"
    started: float
    pids: list[int] = field(default_factory=list)
    cpu: float = 0.0
    mem_mb: float = 0.0
    cwd: str = ""
    title: str = ""  # short readable name, e.g. "sim.py (python)"
    command: str = ""  # the full command line
    why: str = ""  # where it came from, in plain words

    @property
    def age(self) -> float:
        return time.time() - self.started


def short_path(p: str | None) -> str:
    if not p:
        return "?"
    path = Path(p)
    for root in PROJECT_ROOTS:
        try:
            rel = path.relative_to(root)
        except ValueError:
            continue
        return root.name if rel == Path(".") else str(rel).replace("\\", "/")
    return path.name or str(path)


def ignore_patterns() -> list[str]:
    try:
        lines = IGNORE_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    return [ln.strip() for ln in lines if ln.strip() and not ln.startswith("#")]


def ignored(job: "Job") -> bool:
    """A job is ignored when any line of ignore.txt is a substring of its label."""
    return any(pat in job.label for pat in ignore_patterns())


def add_ignore(job: "Job") -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with IGNORE_FILE.open("a", encoding="utf-8") as f:
        f.write(job.label + "\n")


def fmt_age(seconds: float) -> str:
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86400:
        return f"{s // 3600}h{s % 3600 // 60:02d}m"
    return f"{s // 86400}d{s % 86400 // 3600}h"


def _bash_label(cmdline: str) -> str | None:
    m = BASH_EVAL.search(cmdline)
    if not m:
        return None
    cmd = m.group(1).replace("'\"'\"'", "'")
    cmd = re.sub(r"^((cd|mkdir -p|mkdir) (\"[^\"]*\"|'[^']*'|\S+) && )+", "", cmd)
    cmd = re.sub(r"^time ", "", cmd)
    first = cmd.strip().splitlines()[0] if cmd.strip() else cmd
    return first + (" …" if "\n" in cmd.strip() else "")


def _proc_label(info: dict) -> str:
    cmd = info["cmdline"] or [info["name"]]
    exe = Path(cmd[0]).name
    args = " ".join(a if " " not in a else f'"{a}"' for a in cmd[1:])
    return f"{exe} {args}".strip()


def _title(info: dict) -> str:
    """A short name: the script or project a program runs, not just the exe."""
    cmd = info["cmdline"] or [info["name"]]
    exe = Path(cmd[0]).stem
    args = cmd[1:]
    if MCP_APPS.search(exe):
        app = "Godot" if "godot" in exe.lower() else "Blender"
        mode = " headless" if {"--headless", "-b", "--background"} & set(args) else ""
        proj = next((Path(args[i + 1]).name for i, a in enumerate(args[:-1]) if a == "--path"), "")
        return f"{app}{mode}" + (f": {proj}" if proj else "")
    skip = False
    for i, a in enumerate(args):
        if skip:
            skip = False
            continue
        if a in VALUE_FLAGS:
            skip = True
            continue
        if a == "-m" and i + 1 < len(args):
            return f"{args[i + 1]} ({exe})"
        if SCRIPT.search(a.strip('"')):
            return f"{Path(a.strip(chr(34))).name} ({exe})"
    if exe.lower() in {"npx", "uvx", "pnpx", "bunx"}:
        pkg = next((a for a in args if not a.startswith("-")), "")
        return f"{pkg} ({exe})" if pkg else exe
    return exe


class Scanner:
    def __init__(self) -> None:
        # pid -> static details plus the Process object, which must persist
        # across scans for cpu_percent deltas.
        self._static: dict[int, dict] = {}
        self._self = os.getpid()

    def _snapshot(self) -> dict[int, dict]:
        # Process.ppid() and create_time() on Windows each take a full system
        # snapshot, which makes a naive scan take ~15s. Read the parent map once,
        # and fetch a process's static details only the first time we see it.
        # A cached entry is reused while the pid keeps the same parent, which
        # catches pid reuse in practice.
        ppids = psutil._psplatform.ppid_map()  # type: ignore[attr-defined]
        infos: dict[int, dict] = {}
        for pid, ppid in ppids.items():
            info = self._static.get(pid)
            if info is None or info["ppid"] != ppid:
                try:
                    p = psutil.Process(pid)
                    with p.oneshot():
                        info = {
                            "pid": pid, "ppid": ppid, "proc": p,
                            "name": p.name().lower(),
                            "create_time": p.create_time(),
                        }
                        try:
                            info["exe"] = p.exe()
                            info["cmdline"] = p.cmdline()
                        except psutil.Error:
                            info["exe"], info["cmdline"] = "", []
                except psutil.Error:
                    # Protected system process: remember it so we don't retry.
                    try:
                        name = psutil.Process(pid).name().lower()
                    except psutil.Error:
                        name = ""
                    info = {"pid": pid, "ppid": ppid, "denied": True, "name": name}
                    self._static[pid] = info
                    continue
                info["cmd"] = " ".join(info["cmdline"])
                self._static[pid] = info
            if info.get("denied"):
                continue
            infos[pid] = info
        for pid in list(self._static):
            if pid not in ppids:
                del self._static[pid]
        return infos

    @staticmethod
    def _is_session(info: dict) -> bool:
        if info["name"] == "claude.exe":
            exe = info["exe"] or ""
            return "WindowsApps" not in exe and "--type=" not in info["cmd"]
        return info["name"] == "node.exe" and "claude-code" in info["cmd"] and "cli" in info["cmd"]

    def scan(self, min_age: float = 15.0) -> list[Job]:
        infos = self._snapshot()
        kids: dict[int, list[int]] = {}
        for pid, info in infos.items():
            kids.setdefault(info["ppid"], []).append(pid)

        def subtree(pid: int) -> list[int]:
            out, stack = [], [pid]
            while stack:
                cur = stack.pop()
                out.append(cur)
                # Guard against pid reuse making a child older than its parent.
                stack.extend(
                    c for c in kids.get(cur, [])
                    if infos[c]["create_time"] >= infos[cur]["create_time"] - 1
                )
            return out

        jobs: list[Job] = []
        claimed: set[int] = set()
        # wrapper pid -> (session label, pids in its tree)
        wrappers: dict[int, tuple[str, list[int]]] = {}

        for spid, sinfo in infos.items():
            if not self._is_session(sinfo):
                continue
            session = short_path(self._cwd(sinfo))
            for child in kids.get(spid, []):
                tree = subtree(child)
                claimed.update(tree)
                if any(WRAPPER_MARK.search(infos[p]["cmd"]) for p in tree):
                    wrappers[child] = (session, tree)
                    continue
                for p in tree:
                    if MCP_APPS.search(infos[p]["name"]) and "mcp" not in infos[p]["name"]:
                        jobs.append(self._job(infos, p, subtree(p), _proc_label(infos[p]),
                                              session, "mcp", p))
                        break

        # Codex: its app-server and exec-server start their own helpers (MCP servers,
        # code-mode host) at boot; anything they start later is a command it ran.
        # Sandboxed commands hang off the protected sandbox service instead.
        sandbox = {pid for pid, s in self._static.items()
                   if s.get("denied") and "codex-windows-sandbox" in s.get("name", "")}
        for rpid, rinfo in list(infos.items()) + [(p, None) for p in sandbox]:
            if rinfo is not None and not (
                    rinfo["name"] == "codex.exe"
                    and ("app-server" in rinfo["cmd"] or "exec-server" in rinfo["cmd"])):
                continue
            for child in kids.get(rpid, []):
                if child in claimed or child not in infos or infos[child]["name"] == "conhost.exe":
                    continue
                if rinfo is not None and infos[child]["create_time"] < rinfo["create_time"] + CODEX_BOOT:
                    claimed.update(subtree(child))
                    continue
                tree = subtree(child)
                claimed.update(tree)
                if any(CODEX_TOOL.search(infos[p]["cmd"]) for p in tree):
                    # Its own tooling. Only an app that an MCP server opened counts.
                    app = next((p for p in tree if MCP_APPS.search(infos[p]["name"])
                                and "mcp" not in infos[p]["cmd"].lower()), None)
                    if app is not None:
                        jobs.append(self._job(infos, app, subtree(app), _proc_label(infos[app]),
                                              "Codex", "mcp", app))
                    continue
                work = [p for p in tree if infos[p]["name"] not in SHELLS] or tree
                top = self._top(infos, work)
                jobs.append(self._job(infos, child, tree, _proc_label(infos[top]), "Codex", "codex", top))

        # Processes whose parent is gone. Git Bash runs pipelines through short-lived
        # fork processes, so `timeout 900 godot … | grep` loses its parent right away.
        # Those belong to the wrapper that started in the same moment; anything else
        # is a true orphan, reported only if it runs inside a project folder.
        orphans: list[list[int]] = []
        for pid, info in sorted(infos.items(), key=lambda kv: kv[1]["create_time"]):
            if pid in claimed or pid == self._self:
                continue
            parent = infos.get(info["ppid"])
            if parent and parent["create_time"] <= info["create_time"]:
                continue
            tree = subtree(pid)
            claimed.update(tree)
            t = info["create_time"]
            owner = max(
                (w for w in wrappers if 0 <= t - infos[w]["create_time"] <= 3),
                key=lambda w: infos[w]["create_time"], default=None,
            )
            if owner is None and MSYS_TOOL.search(info.get("exe") or info["cmd"]):
                # A later step of a long-running bash command (say a `sleep 60`
                # in a wait loop): it belongs to the live tool call in the same folder.
                cwd = self._cwd(info)
                owner = max(
                    (w for w in wrappers
                     if infos[w]["create_time"] <= t and self._cwd(infos[w]) == cwd),
                    key=lambda w: infos[w]["create_time"], default=None,
                )
            if owner is not None:
                wrappers[owner][1].extend(tree)
            else:
                orphans.append(tree)

        for wpid, (session, tree) in wrappers.items():
            work = [p for p in tree if infos[p]["name"] not in SHELLS and p != self._self]
            if not work:
                continue
            top = self._top(infos, work)
            label = None
            for p in tree:
                if infos[p]["name"] == "bash.exe":
                    label = _bash_label(infos[p]["cmd"])
                    if label:
                        break
            job = self._job(infos, wpid, tree, label or _proc_label(infos[top]),
                            session, "shell", top)
            if label and infos[top]["name"] in PIPE_TOOLS:
                # The busiest process is only a sleep or grep; name the command instead.
                job.title = "Wait loop" if LOOP.search(label) else label.split()[0]
            jobs.append(job)

        windows: set[int] | None = None
        for tree in orphans:
            work = [p for p in tree if infos[p]["name"] not in SHELLS]
            if not work:
                continue
            top = self._top(infos, work)
            cwd = self._cwd(infos[top])
            if not cwd or not any(_inside(cwd, r) for r in PROJECT_ROOTS):
                continue
            # Its parent is gone, but that doesn't make it a leftover: services from
            # the Startup folder and apps opened from a launcher both look like this.
            kind, session = "orphan", "(no session)"
            source = startup.match(cwd, infos[top]["cmd"])
            if source is None and infos[tree[0]]["create_time"] - startup.boot_time() < startup.LOGIN_WINDOW:
                source = "login"
            if source is not None:
                kind, session = "startup", source
            else:
                if windows is None:
                    windows = startup.windowed_pids()
                if windows & set(tree):
                    kind = "app"
            jobs.append(self._job(infos, tree[0], tree, _proc_label(infos[top]), session, kind, top))

        jobs = [j for j in jobs
                if j.age >= min_age and self._self not in j.pids and not ignored(j)
                and not any(RUNWATCH_SELF.search(infos[p]["cmd"]) for p in j.pids if p in infos)]
        jobs.sort(key=lambda j: j.started)
        return jobs

    @staticmethod
    def _top(infos, work: list[int]) -> int:
        """The process that best names a job: prefer real programs over pipe tools."""
        real = [p for p in work if infos[p]["name"] not in PIPE_TOOLS] or work
        return max(real, key=lambda p: infos[p]["proc"].memory_info().rss
                   if infos[p]["proc"].is_running() else 0)

    def _job(self, infos, root, pids, label, session, kind, top) -> Job:
        cpu = mem = 0.0
        for p in pids:
            proc = infos[p]["proc"]
            try:
                cpu += proc.cpu_percent(None)
                mem += proc.memory_info().rss
            except psutil.Error:
                pass
        cwd = self._cwd(infos[top]) or ""
        return Job(
            key=f"{root}:{infos[root]['create_time']:.0f}",
            root=root,
            label=label,
            project=short_path(cwd),
            session=session,
            kind=kind,
            started=infos[root]["create_time"],
            pids=pids,
            cpu=cpu / (psutil.cpu_count() or 1),
            mem_mb=mem / 2**20,
            cwd=cwd,
            title=_title(infos[top]),
            command=_proc_label(infos[top]) if label == _proc_label(infos[top]) else label,
            why=WHY[kind].format(session=session),
        )

    @staticmethod
    def _cwd(info: dict) -> str | None:
        try:
            return info["proc"].cwd()
        except psutil.Error:
            return None


def _inside(path: str, root: Path) -> bool:
    try:
        Path(path).relative_to(root)
        return True
    except ValueError:
        return False


def stop(job: Job) -> None:
    """Kill every process the job owns, including adopted pipeline pieces."""
    found: dict[int, psutil.Process] = {}
    for pid in job.pids:
        try:
            p = psutil.Process(pid)
            for c in [p, *p.children(recursive=True)]:
                found[c.pid] = c
        except psutil.Error:
            pass
    procs = list(found.values())
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=3)
