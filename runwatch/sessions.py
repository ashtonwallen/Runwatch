"""Read Claude desktop Code sessions and work out what state each one is in.

Two sources:
- The app's per-session metadata (%APPDATA%\\Claude\\claude-code-sessions\\…\\local_*.json):
  title, archived, starred, timestamps, and the app's own one-line summary of the
  last finished turn (postTurnSummary: completed / blocked / review_ready).
- The CLI transcript (~/.claude/projects/*/<cliSessionId>.jsonl): its tail shows
  whether a turn is still in flight, the last prompt and reply, and which project
  folders the session has been touching.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA", "")) / "Claude" / "claude-code-sessions"
DISMISS_FILE = Path(os.environ.get("APPDATA", "")) / "Runwatch" / "dismissed.json"
PIN_FILE = Path(os.environ.get("APPDATA", "")) / "Runwatch" / "back_burner.json"
TRANSCRIPTS = Path.home() / ".claude" / "projects"
TAIL_BYTES = 400_000
WORKING_WINDOW = 120  # transcript written this recently → a turn is live
LONG_TOOL = 30 * 60  # mid-turn and idle longer than this → interrupted
STALE_AFTER = 3 * 86400

ROOTS = [Path(r"D:\Projects"), Path.home() / "Documents" / "Projects"]
PROJECT_MARKERS = (".git", "pyproject.toml", "package.json", "project.godot", "Cargo.toml",
                   "go.mod", "CLAUDE.md", "README.md")
PATH_RE = re.compile(r"(?:[CD]:|/[cd])[\\/]+(?:Users[\\/]+[^\\/]+[\\/]+Documents[\\/]+)?Projects"
                     r"[\\/]+([\w .-]+)(?:[\\/]+([\w .-]+))?", re.I)
ASK_TOOLS = {"AskUserQuestion", "ExitPlanMode"}
TAG_BLOCK = re.compile(r"<([\w-]+)[^>]*>.*?</\1>", re.S)
INTERRUPT_MARK = "[Request interrupted"  # what the transcript records when you press stop
SESSION_ID = re.compile(r"^local_[0-9a-f-]{36}$")
CODEX_ID = re.compile(r"^codex_[0-9a-f-]{36}$")

# status → sort order on the board
STATUSES = ["needs", "unread", "working", "pinned", "review", "done", "interrupted", "stale", "archived"]
# A pinned session sits in "Back burner" while it's quiet. If it asks something,
# has an unread reply or is working, it shows there instead, then comes back.
PIN_OVERRIDES = ("done", "stale", "archived")


@dataclass
class Session:
    id: str
    title: str
    status: str
    detail: str
    project: str
    activity: float  # epoch seconds
    created: float
    starred: bool
    archived: bool
    last_prompt: str
    last_reply: str
    pending_tool: str
    cwd: str
    spawned_from: str
    scheduled: str  # scheduled task id, if this is one run of a recurring task
    runs: int = 1  # how many runs of that task are folded into this card
    agent: str = "claude"  # "claude" or "codex"
    pinned: bool = False  # in "Back burner"

    def to_json(self) -> dict:
        return asdict(self)


def _is_root(p: str) -> bool:
    try:
        rp = Path(p).resolve()
    except OSError:
        return True
    return rp in ROOTS or rp == Path.home()


_project_cache: dict[tuple[str, str], str] = {}


def _project_name(first: str, second: str | None) -> str:
    """'Simulations', 'Strata' → 'Simulations/Strata' when Simulations is a grouping folder."""
    key = (first, second or "")
    if key in _project_cache:
        return _project_cache[key]
    name = first
    if second:
        for root in ROOTS:
            top = root / first
            if top.is_dir():
                if not any((top / m).exists() for m in PROJECT_MARKERS) and (top / second).is_dir():
                    name = f"{first}/{second}"
                break
    _project_cache[key] = name
    return name


def _project_from_cwd(cwd: str) -> str:
    p = Path(cwd)
    for root in ROOTS:
        try:
            parts = p.relative_to(root).parts
        except ValueError:
            continue
        if parts:
            return _project_name(parts[0], parts[1] if len(parts) > 1 else None)
    return p.name


@dataclass
class _Tail:
    finished: bool = True  # last main-chain message ended the turn
    pending_tool: str = ""
    last_prompt: str = ""
    last_reply: str = ""
    paths: Counter = field(default_factory=Counter)
    title: str = ""


_tail_cache: dict[str, tuple[float, _Tail]] = {}


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if c.get("type") == "text")
    return ""


def _prompt_of(d: dict) -> str:
    """The user's own words in a transcript entry, or '' for tool results and meta."""
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta") \
            or d.get("isCompactSummary"):
        return ""
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list) and any(c.get("type") == "tool_result" for c in content):
        return ""
    # Prompts arrive wrapped in <system-reminder> and similar blocks.
    text = TAG_BLOCK.sub("", _text_of(content)).strip()
    return "" if text.startswith(INTERRUPT_MARK) else text


def _find_prompt(path: Path, size: int, limit: int = 8_000_000) -> str:
    """Walk backwards past a long run of tool output to the last real prompt."""
    with path.open("rb") as f:
        f.seek(max(0, size - limit))
        lines = f.read(limit - TAIL_BYTES).decode("utf-8", "replace").splitlines()
    for ln in reversed(lines):
        if '"type":"user"' not in ln.replace(" ", ""):
            continue
        try:
            text = _prompt_of(json.loads(ln))
        except ValueError:
            continue
        if text:
            return text
    return ""


def _read_tail(path: Path) -> _Tail:
    mtime = path.stat().st_mtime
    hit = _tail_cache.get(str(path))
    if hit and hit[0] == mtime:
        return hit[1]
    size = path.stat().st_size
    with path.open("rb") as f:
        f.seek(max(0, size - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    if size > TAIL_BYTES:
        lines = lines[1:]  # first line is probably cut
    tail = _Tail()
    last_main = None
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        t = d.get("type")
        if t == "custom-title":
            tail.title = d.get("customTitle", "")
            continue
        # isMeta entries are bookkeeping the app appends after a turn ends.
        if t not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta"):
            continue
        msg = d.get("message") or {}
        content = msg.get("content")
        if t == "user":
            text = _prompt_of(d)
            if text:
                tail.last_prompt = text
        else:
            text = _text_of(content).strip()
            if text:
                tail.last_reply = text
            if isinstance(content, list):
                for c in content:
                    if c.get("type") == "tool_use":
                        for m in PATH_RE.finditer(json.dumps(c.get("input", ""))):
                            tail.paths[(m.group(1), m.group(2))] += 1
        last_main = d
    if not tail.last_prompt and size > TAIL_BYTES:
        tail.last_prompt = _find_prompt(path, size)
    if last_main is not None:
        msg = last_main.get("message") or {}
        if last_main["type"] == "user" and _text_of(msg.get("content")).startswith(INTERRUPT_MARK):
            tail.finished = True  # you pressed stop; nothing is running
        elif last_main["type"] == "assistant":
            tail.finished = msg.get("stop_reason") in ("end_turn", "stop_sequence", "max_tokens")
            if not tail.finished and isinstance(msg.get("content"), list):
                uses = [c["name"] for c in msg["content"] if c.get("type") == "tool_use"]
                tail.pending_tool = uses[-1] if uses else ""
        else:
            tail.finished = False
    _tail_cache[str(path)] = (mtime, tail)
    return tail


def _transcript_index() -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in TRANSCRIPTS.glob("*/*.jsonl"):
        prev = out.get(p.stem)
        if prev is None or p.stat().st_mtime > prev.stat().st_mtime:
            out[p.stem] = p
    return out


def _clip(s: str, n: int) -> str:
    s = s.strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def load_sessions() -> list[Session]:
    now = time.time()
    index = _transcript_index()
    dismissals = _load_dismissals()
    sessions: list[Session] = []
    for meta_path in APP_DIR.glob("*/*/local_*.json"):
        try:
            m = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sid = m.get("sessionId") or meta_path.stem
        transcript = index.get(m.get("lastAssistantCliSessionId") or "") or index.get(
            m.get("cliSessionId") or "")
        tail = _Tail()
        t_mtime = 0.0
        if transcript:
            try:
                tail = _read_tail(transcript)
                t_mtime = transcript.stat().st_mtime
            except OSError:
                pass

        activity = max((m.get("lastActivityAt") or m.get("createdAt") or 0) / 1000, t_mtime)
        idle = now - activity
        summary = m.get("postTurnSummary") or {}
        fresh = summary and m.get("postTurnSummaryFor") == m.get("lastAssistantUuid")
        detail = ""

        # You've looked at the session since its last turn ended (or since its
        # error), so whatever it asked has been seen.
        focused = m.get("lastFocusedAt") or 0
        seen = focused >= (m.get("lastTurnEdgeAt") or m.get("lastActivityAt") or 0)

        live = t_mtime and now - t_mtime < WORKING_WINDOW
        if m.get("isArchived"):
            status = "archived"
        elif not tail.finished and live:
            status = "working"
        elif not tail.finished and tail.pending_tool in ASK_TOOLS:
            # A pending question blocks the session even if you've glanced at it.
            status, detail = "needs", "asked you a question"
        elif not tail.finished and idle < LONG_TOOL:
            # Quiet but mid-turn: a long command, or waiting on the model.
            status = "working"
            detail = f"running {tail.pending_tool}" if tail.pending_tool else "thinking"
        elif m.get("error") and (m.get("errorAt") or 0) / 1000 >= activity - 60:
            status, detail = ("done" if focused >= m["errorAt"] else "needs"), m["error"]
        elif not tail.finished and transcript:
            status, detail = "interrupted", "stopped mid-turn"
        elif fresh and (summary.get("status_category") == "blocked" or summary.get("needs_action")):
            status = "done" if seen else "needs"
        elif m.get("interruptedAwaitingPerson"):
            status = "done" if seen else "needs"
        elif fresh and summary.get("status_category") == "review_ready":
            status = "done" if seen else "review"
        else:
            status = "done"

        # Scheduled runs (morning brief, watchdogs) are never opened, and the app
        # doesn't mark them unread either.
        if status == "done" and not seen and tail.finished and not m.get("scheduledTaskId"):
            status = "unread"
        if dismissals.get(sid) == (m.get("lastAssistantUuid") or "") \
                and status in ("needs", "review", "interrupted", "unread"):
            status = "done"
        if status not in ("working", "archived") and idle > STALE_AFTER:
            status = "stale"

        if not detail:
            detail = (
                (fresh and (summary.get("needs_action") or summary.get("status_detail")))
                or (m.get("turnWrapUp") or {}).get("description")
                or m.get("lastTurnReport")
                or tail.last_reply
                or ""
            )

        cwd = m.get("cwd") or ""
        spawned = (m.get("spawnedFrom") or {})
        if cwd and not _is_root(cwd):
            project = _project_from_cwd(cwd)
        else:
            project = next(
                (_project_name(a, b) for (a, b), _ in tail.paths.most_common()
                 if any((r / a).is_dir() for r in ROOTS)),
                spawned.get("name") or "",
            )

        sessions.append(Session(
            id=sid,
            title=m.get("title") or tail.title or "Untitled",
            status=status,
            detail=_clip(str(detail).replace("\u23ce", " "), 240),
            project=project,
            activity=activity,
            created=(m.get("createdAt") or 0) / 1000,
            starred=bool(m.get("isStarred")),
            archived=bool(m.get("isArchived")),
            last_prompt=_clip(tail.last_prompt, 600),
            last_reply=_clip(tail.last_reply, 1200),
            pending_tool=tail.pending_tool,
            cwd=cwd,
            spawned_from=spawned.get("title", ""),
            scheduled=m.get("scheduledTaskId") or "",
        ))

    from .codex import load_threads  # local import: codex.py builds on this module
    sessions.extend(load_threads())

    pins = set(_load_pins())
    for s in sessions:
        s.pinned = s.id in pins
        if s.pinned and s.status in PIN_OVERRIDES:
            s.status = "pinned"

    # A recurring task (morning brief, watchdog) makes a session per run; keep the
    # newest run of each and count the rest.
    latest: dict[str, Session] = {}
    folded: list[Session] = []
    for s in sorted(sessions, key=lambda s: -s.activity):
        if not s.scheduled or s.archived:
            folded.append(s)
        elif s.scheduled in latest:
            latest[s.scheduled].runs += 1
        else:
            latest[s.scheduled] = s
            folded.append(s)
    folded.sort(key=lambda s: (STATUSES.index(s.status), -s.activity))
    return folded


def _load_dismissals() -> dict[str, str]:
    try:
        return json.loads(DISMISS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def dismiss(session_id: str) -> bool:
    """Move a session to Done until its next reply. Keyed to its last assistant
    message (Codex: its last update time), so any new activity brings it back."""
    key = None
    if SESSION_ID.match(session_id):
        for meta_path in APP_DIR.glob(f"*/*/{session_id}.json"):
            try:
                key = json.loads(meta_path.read_text(encoding="utf-8")).get("lastAssistantUuid") or ""
            except (OSError, ValueError):
                return False
    elif CODEX_ID.match(session_id):
        from .codex import dismiss_key
        key = dismiss_key(session_id)
    if key is None:
        return False
    d = _load_dismissals()
    d[session_id] = key
    DISMISS_FILE.parent.mkdir(parents=True, exist_ok=True)
    DISMISS_FILE.write_text(json.dumps(d, indent=1), encoding="utf-8")
    return True


def _load_pins() -> list[str]:
    try:
        return list(json.loads(PIN_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def pin(session_id: str, on: bool = True) -> bool:
    """Add a session to "Back burner", or take it out."""
    if not (SESSION_ID.match(session_id) or CODEX_ID.match(session_id)):
        return False
    pins = [p for p in _load_pins() if p != session_id]
    if on:
        pins.append(session_id)
    PIN_FILE.parent.mkdir(parents=True, exist_ok=True)
    PIN_FILE.write_text(json.dumps(pins, indent=1), encoding="utf-8")
    return True


def open_session(session_id: str) -> bool:
    """Bring the session up in the Claude desktop app, or the thread up in Codex."""
    if SESSION_ID.match(session_id):
        # The app's own "open this session" link. (claude://code/needs-input
        # ignores the session id and just shows the waiting list.)
        os.startfile(f"claude://claude.ai/epitaxy/{session_id}")
        return True
    if CODEX_ID.match(session_id):
        os.startfile(f"codex://threads/{session_id.removeprefix('codex_')}")
        return True
    return False
