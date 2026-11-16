"""Tray icon: grey ring when idle, amber badge with a count while jobs run.

Hover for a summary, right-click for one entry per job (stop it, open its folder,
copy its command, ignore it). It never shows notifications.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import time
import urllib.request
import threading
import webbrowser

import pystray
from PIL import Image, ImageDraw, ImageFont

from .board import URL as BOARD_URL, JobFeed, serve
from .scan import IGNORE_FILE, Job, Scanner, add_ignore, fmt_age, stop

POLL_SECONDS = 5
SIZE = 64


def _font(size: int):
    try:
        return ImageFont.truetype("segoeuib.ttf", size)
    except OSError:
        return ImageFont.load_default()


def make_icon(count: int, busy: bool) -> Image.Image:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if count == 0:
        d.ellipse((10, 10, 54, 54), outline=(150, 150, 150, 255), width=6)
        return img
    # Amber when jobs are idle, hot orange-red when something is burning CPU.
    fill = (235, 90, 40, 255) if busy else (245, 170, 30, 255)
    d.ellipse((2, 2, 62, 62), fill=fill)
    text = str(count) if count < 10 else "9+"
    font = _font(40 if count < 10 else 30)
    d.text((SIZE / 2, SIZE / 2 + 1), text, font=font, fill=(20, 20, 20, 255), anchor="mm")
    return img


def _copy(text: str) -> None:
    subprocess.run("clip", input=text.encode("utf-16le"), check=False,
                   creationflags=subprocess.CREATE_NO_WINDOW)


class Tray:
    def __init__(self, min_age: float) -> None:
        self.min_age = min_age
        self.scanner = Scanner()
        self.jobs: list[Job] = []
        self.feed = JobFeed()
        self.stop_event = threading.Event()
        self.icon = pystray.Icon("runwatch", make_icon(0, False), "Runwatch: nothing running",
                                 menu=pystray.Menu(self._menu))

    # -- menu -----------------------------------------------------------------

    def _menu(self):
        items = [
            pystray.MenuItem("Sessions board", self._open_board, default=True),
            pystray.Menu.SEPARATOR,
        ]
        if not self.jobs:
            items.append(pystray.MenuItem("Nothing running", None, enabled=False))
        for job in self.jobs:
            items.append(pystray.MenuItem(self._line(job), pystray.Menu(
                pystray.MenuItem(f"{job.kind} · session: {job.session}", None, enabled=False),
                pystray.MenuItem(f"{job.cpu:.0f}% CPU · {job.mem_mb:.0f} MB · {len(job.pids)} procs",
                                 None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Stop", self._on(stop_job=job)),
                pystray.MenuItem("Open folder", self._on(open_dir=job), enabled=bool(job.cwd)),
                pystray.MenuItem("Copy command", self._on(copy=job)),
                pystray.MenuItem("Ignore from now on", self._on(ignore=job)),
            )))
        items += [
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Edit ignore list", self._edit_ignore),
            pystray.MenuItem("Quit", self._quit),
        ]
        return items

    @staticmethod
    def _line(job: Job) -> str:
        label = job.label if len(job.label) <= 50 else job.label[:49] + "…"
        return f"{fmt_age(job.age):>5}  {job.project} — {label}"

    def _on(self, stop_job=None, open_dir=None, copy=None, ignore=None):
        def handler(icon, item):
            if stop_job:
                stop(stop_job)
            if open_dir:
                os.startfile(open_dir.cwd)
            if copy:
                _copy(copy.label)
            if ignore:
                add_ignore(ignore)
            self.refresh()
        return handler

    def _open_board(self, icon, item) -> None:
        webbrowser.open(BOARD_URL)

    def _edit_ignore(self, icon, item) -> None:
        IGNORE_FILE.parent.mkdir(parents=True, exist_ok=True)
        if not IGNORE_FILE.exists():
            IGNORE_FILE.write_text("# One substring per line; matching jobs are hidden.\n",
                                   encoding="utf-8")
        os.startfile(IGNORE_FILE)

    def _quit(self, icon, item) -> None:
        self.stop_event.set()
        icon.stop()

    # -- polling --------------------------------------------------------------

    def refresh(self) -> None:
        jobs = self.scanner.scan(self.min_age)
        self.jobs = jobs
        self.feed.set(jobs)

        busy = any(j.cpu >= 20 for j in jobs)
        self.icon.icon = make_icon(len(jobs), busy)
        if jobs:
            lines = [f"{len(jobs)} running"] + [f"{j.project} ({fmt_age(j.age)})" for j in jobs]
            title = "\n".join(lines)
        else:
            title = "Runwatch: nothing running"
        self.icon.title = title[:127]  # Windows tooltip limit
        self.icon.update_menu()

    def _loop(self, icon) -> None:
        icon.visible = True
        while not self.stop_event.is_set():
            try:
                self.refresh()
            except Exception as e:  # keep the light on even if one scan fails
                icon.title = f"Runwatch: scan failed ({e})"[:127]
            self.stop_event.wait(POLL_SECONDS)

    def run(self) -> None:
        try:
            serve(self.feed, on_change=self.refresh)
        except OSError:
            if _runwatch_running():
                print("Runwatch is already running.")
                return  # one tray is enough
            # Something else holds the port: run the tray without the board.
        self._quit_on_console_close()
        self.icon.run(setup=self._loop)

    def _quit_on_console_close(self) -> None:
        """Ctrl+C, Ctrl+Break or closing the console window quits the tray cleanly.

        Python's own Ctrl+C handling raises KeyboardInterrupt inside the tray's
        window callback (a traceback, and the icon left behind). Windows calls
        this handler on its own thread instead, so it works while the tray waits.
        """
        if os.name != "nt":
            return

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_uint)
        def handler(_event):
            self._quit(self.icon, None)
            time.sleep(1)  # on console close Windows ends us when this returns
            return True  # handled: Python never sees it
        self._console_handler = handler  # keep it alive
        ctypes.windll.kernel32.SetConsoleCtrlHandler(handler, True)


def _runwatch_running() -> bool:
    try:
        with urllib.request.urlopen(BOARD_URL + "api/state", timeout=3) as r:
            return "sessions" in json.load(r)
    except (OSError, ValueError):
        return False


def run(min_age: float) -> None:
    Tray(min_age).run()
