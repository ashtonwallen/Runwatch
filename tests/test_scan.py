"""Scanner rules on a fake process table (no real processes involved)."""

import time

import pytest

from runwatch import scan


class FakeProc:
    def __init__(self, pid, cwd):
        self.pid = pid
        self._cwd = cwd

    def cpu_percent(self, _):
        return 0.0

    def memory_info(self):
        return type("M", (), {"rss": 10 * 2**20})()

    def is_running(self):
        return True

    def cwd(self):
        return self._cwd


def proc(pid, ppid, name, cmd, age, cwd=r"C:\Program Files\App"):
    return {"pid": pid, "ppid": ppid, "name": name, "cmd": cmd, "cmdline": cmd.split(),
            "exe": "", "create_time": time.time() - age, "proc": FakeProc(pid, cwd)}


SIM = r"D:\Projects\Simulations\Test"


@pytest.fixture
def scanner(monkeypatch):
    s = scan.Scanner()
    monkeypatch.setattr(scan, "ignore_patterns", lambda: [])
    monkeypatch.setattr(scan.startup, "match", lambda cwd, cmd: None)
    monkeypatch.setattr(scan.startup, "boot_time", lambda: 0.0)
    monkeypatch.setattr(scan.startup, "windowed_pids", lambda: set())
    return s


def run(scanner, monkeypatch, procs, denied=()):
    infos = {p["pid"]: p for p in procs}
    monkeypatch.setattr(scanner, "_snapshot", lambda: infos)
    scanner._static = {**infos, **{d: {"pid": d, "denied": True, "name": n} for d, n in denied}}
    return scanner.scan(min_age=15)


CODEX_APP = r"C:\codex.exe -c x app-server --analytics-default-enabled"
CODEX_EXEC = r"C:\codex.exe -c x exec-server --concurrent"


def test_codex_boot_helpers_are_not_jobs(scanner, monkeypatch):
    jobs = run(scanner, monkeypatch, [
        proc(1, 0, "chatgpt.exe", "ChatGPT.exe", 3600),
        proc(10, 1, "codex.exe", CODEX_APP, 3600),
        proc(11, 10, "cmd.exe", "cmd /c call launch_codex_app_tools_mcp.cmd", 3595),
        proc(12, 11, "node.exe", "node ./server.mjs", 3595),
        proc(13, 10, "codex-code-mode-host.exe", "codex-code-mode-host.exe", 3590),
    ])
    assert jobs == []


def test_codex_command_started_later_is_a_job(scanner, monkeypatch):
    jobs = run(scanner, monkeypatch, [
        proc(1, 0, "chatgpt.exe", "ChatGPT.exe", 3600),
        proc(20, 1, "codex.exe", CODEX_EXEC, 3600),
        proc(21, 20, "pwsh.exe", "pwsh -Command python sim.py", 600, SIM),
        proc(22, 21, "python.exe", "python sim.py --headless", 600, SIM),
    ])
    assert len(jobs) == 1
    assert jobs[0].kind == "codex"
    assert jobs[0].label == "python sim.py --headless"
    assert jobs[0].project == "Simulations/Test"
    assert set(jobs[0].pids) == {21, 22}


def test_orphan_in_project_folder_is_a_job(scanner, monkeypatch):
    jobs = run(scanner, monkeypatch, [
        proc(41, 999, "python.exe", "python worker.py", 600, SIM),
    ])
    assert [j.kind for j in jobs] == ["orphan"]


def test_sandboxed_codex_command_is_a_job(scanner, monkeypatch):
    jobs = run(scanner, monkeypatch, [
        proc(31, 30, "godot.exe", "godot --headless --path .", 300, SIM),
    ], denied=[(30, "codex-windows-sandbox-service.exe")])
    assert [j.kind for j in jobs] == ["codex"]


def test_young_codex_command_waits_for_min_age(scanner, monkeypatch):
    jobs = run(scanner, monkeypatch, [
        proc(1, 0, "chatgpt.exe", "ChatGPT.exe", 3600),
        proc(20, 1, "codex.exe", CODEX_EXEC, 3600),
        proc(21, 20, "rg.exe", "rg foo", 2),
    ])
    assert jobs == []


CODEX_RT = r"C:\Users\x\AppData\Local\OpenAI\Codex\runtimes\cua_node\bin"


def test_codex_tool_runtimes_are_not_jobs(scanner, monkeypatch):
    jobs = run(scanner, monkeypatch, [
        proc(1, 0, "chatgpt.exe", "ChatGPT.exe", 7200),
        proc(10, 1, "codex.exe", CODEX_APP, 7200),
        proc(11, 10, "node_repl.exe", CODEX_RT + r"\node_repl.exe", 600, SIM),
        proc(12, 10, "cmd.exe", "cmd /c npx @coding-solo/godot-mcp", 600, SIM),
        proc(13, 12, "node.exe", "node godot-mcp/build/index.js", 600, SIM),
        proc(14, 13, "godot.exe", "godot.exe --headless --path D:/Projects/Sim", 300, SIM),
    ])
    assert len(jobs) == 1
    assert jobs[0].kind == "mcp"
    assert jobs[0].title == "Godot headless: Sim"


@pytest.mark.parametrize("cmd,title", [
    ("python sim.py --headless", "sim.py (python)"),
    ("node --import file:///x/require.mjs C:/bin/cua-repl.mjs", "cua-repl.mjs (node)"),
    ("python -m http.server 8000", "http.server (python)"),
    ("npx @coding-solo/godot-mcp", "@coding-solo/godot-mcp (npx)"),
    ("nvidia-smi --query-gpu=temp -lms 1000", "nvidia-smi"),
])
def test_titles_name_the_script(cmd, title):
    assert scan._title({"cmdline": cmd.split(), "name": cmd.split()[0]}) == title


def test_sleep_in_a_bash_wait_loop_is_not_an_orphan(scanner, monkeypatch):
    loop = ("bash -c eval 'until grep -q DONE f; do sleep 60; done' < /dev/null "
            "&& pwd -P >| /tmp/claude-4eaa-cwd")
    sleep = proc(30, 999, "sleep.exe", r"C:\Program Files\Git\usr\bin\sleep.exe 60", 20, SIM)
    sleep["exe"] = r"C:\Program Files\Git\usr\bin\sleep.exe"
    jobs = run(scanner, monkeypatch, [
        proc(1, 0, "claude.exe", "claude.exe", 7200),
        proc(2, 1, "bash.exe", loop, 600, SIM),
        sleep,
    ])
    assert len(jobs) == 1
    assert jobs[0].kind == "shell"
    assert jobs[0].title == "Wait loop"


def test_startup_service_is_not_an_orphan(scanner, monkeypatch):
    monkeypatch.setattr(scan.startup, "match",
                        lambda cwd, cmd: "Homebase PC agent" if cwd == SIM else None)
    jobs = run(scanner, monkeypatch, [proc(40, 999, "python.exe", "python -m homebase.pc_agent", 600, SIM)])
    assert [(j.kind, j.why) for j in jobs] == [("startup", "Starts with Windows (Homebase PC agent)")]


def test_windowed_app_is_not_an_orphan(scanner, monkeypatch):
    monkeypatch.setattr(scan.startup, "windowed_pids", lambda: {41})
    jobs = run(scanner, monkeypatch, [proc(41, 999, "python.exe", "python -m sdrmt", 600, SIM)])
    assert [j.kind for j in jobs] == ["app"]
