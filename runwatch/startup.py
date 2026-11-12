"""What Windows starts at login, and which processes have a window.

Both explain a parentless process better than "orphan": a launcher script from
the Startup folder exits once its service is up, and an app opened from a
shortcut or a closed terminal keeps its window.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import subprocess
import time
from dataclasses import dataclass

REFRESH = 600  # seconds between re-reading startup entries
NO_WINDOW = 0x08000000
# Programs that only host a script; matching on them alone would claim every script.
HOSTS = {"python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "cmd.exe",
         "wscript.exe", "cscript.exe", "node.exe", "uv.exe"}
LOGIN_WINDOW = 300  # parentless processes started this soon after boot came from login

# One PowerShell call: Startup-folder shortcuts (resolved), HKCU Run values, and
# root-level scheduled tasks with a logon or boot trigger.
_PS = r"""
$out = @()
$sh = New-Object -ComObject WScript.Shell
foreach ($d in "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup",
               "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\Startup") {
  Get-ChildItem "$d\*.lnk" -ErrorAction SilentlyContinue | ForEach-Object {
    $l = $sh.CreateShortcut($_.FullName)
    $out += @{ name = $_.BaseName; text = "$($l.TargetPath) $($l.Arguments) $($l.WorkingDirectory)" } }
}
$run = Get-ItemProperty HKCU:\Software\Microsoft\Windows\CurrentVersion\Run -ErrorAction SilentlyContinue
if ($run) { $run.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } |
  ForEach-Object { $out += @{ name = $_.Name; text = "$($_.Value)" } } }
Get-ScheduledTask -TaskPath '\' -ErrorAction SilentlyContinue | Where-Object {
  $_.State -ne 'Disabled' -and ($_.Triggers | Where-Object { $_.CimClass.CimClassName -match 'Logon|Boot' }) } |
  ForEach-Object { $a = $_.Actions | Select-Object -First 1
    $out += @{ name = $_.TaskName; text = "$($a.Execute) $($a.Arguments) $($a.WorkingDirectory)" } }
ConvertTo-Json -InputObject $out -Compress
"""


@dataclass
class Entry:
    name: str
    text: str  # target, arguments and working folder, lowercased


_cache: tuple[float, list[Entry]] = (0.0, [])


def entries() -> list[Entry]:
    global _cache
    if time.time() - _cache[0] < REFRESH:
        return _cache[1]
    found: list[Entry] = []
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS],
                             capture_output=True, text=True, timeout=30,
                             creationflags=NO_WINDOW).stdout
        found = [Entry(e["name"], e["text"].lower()) for e in json.loads(out or "[]")]
    except (OSError, ValueError, subprocess.SubprocessError, KeyError, TypeError):
        pass
    _cache = (time.time(), found)
    return found


def match(cwd: str, cmd: str) -> str | None:
    """The startup entry that launches a process with this folder or command."""
    cwd, cmd = (cwd or "").lower().rstrip("\\"), (cmd or "").lower()
    for e in entries():
        if cwd and cwd in e.text:
            return e.name
        # Entries that run the program directly: their command shows up in ours.
        target = e.text.split(" ")[0]
        if target.rsplit("\\", 1)[-1] not in HOSTS and len(target) > 3 and target in cmd:
            return e.name
    return None


def boot_time() -> float:
    return time.time() - ctypes.windll.kernel32.GetTickCount64() / 1000


ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_uint64
_EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


def windowed_pids() -> set[int]:
    """Processes that own a visible top-level window."""
    user32 = ctypes.windll.user32
    pids: set[int] = set()

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pids.add(pid.value)
        return True

    user32.EnumWindows(_EnumProc(cb), 0)
    return pids
