"""Read OpenAI Codex desktop threads into the same Session shape as Claude sessions.

Codex keeps its thread list in ~/.codex/state_5.sqlite (title, folder, archived,
pinned, read receipts) and each thread's events in a rollout .jsonl. A turn opens
with a task_started event and closes with task_complete; one left open is still
running, or was cut off. Subagent threads are skipped; only top-level threads show.
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .sessions import (LONG_TOOL, STALE_AFTER, TAG_BLOCK, WORKING_WINDOW, Session, _clip,
                       _load_dismissals, _project_from_cwd)

CODEX_HOME = Path.home() / ".codex"
DB = CODEX_HOME / "state_5.sqlite"
TAIL_BYTES = 400_000
OPEN_EVENTS = {"task_started"}
CLOSE_EVENTS = {"task_complete", "turn_aborted"}
ASK_EVENTS = ("approval_request", "request_user_input", "elicitation_request")

_tail_cache: dict[str, tuple[float, dict]] = {}


def _text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content
                         if c.get("type") in ("input_text", "output_text", "text"))
    return ""


def _read_tail(path: Path) -> dict:
    st = path.stat()
    hit = _tail_cache.get(str(path))
    if hit and hit[0] == st.st_mtime:
        return hit[1]
    with path.open("rb") as f:
        f.seek(max(0, st.st_size - TAIL_BYTES))
        lines = f.read().decode("utf-8", "replace").splitlines()
    if st.st_size > TAIL_BYTES:
        lines = lines[1:]
    out = {"turn": None, "asking": False, "prompt": "", "reply": ""}
    for ln in lines:
        try:
            d = json.loads(ln)
        except ValueError:
            continue
        pl = d.get("payload") or {}
        kind = pl.get("type", "")
        if kind in OPEN_EVENTS:
            out["turn"], out["asking"] = "open", False
        elif kind in CLOSE_EVENTS:
            out["turn"], out["asking"] = "closed", False
        elif any(a in kind for a in ASK_EVENTS):
            out["asking"] = True
        elif d.get("type") == "response_item" and kind == "message":
            text = TAG_BLOCK.sub("", _text(pl.get("content"))).strip()
            if text and pl.get("role") == "user":
                out["prompt"] = text
            elif text and pl.get("role") == "assistant":
                out["reply"] = text
    _tail_cache[str(path)] = (st.st_mtime, out)
    return out


def load_threads() -> list[Session]:
    if not DB.exists():
        return []
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=2)
        rows = con.execute("""
            select t.id, coalesce(nullif(t.name, ''), nullif(t.title, ''), t.preview, 'Untitled'),
                   t.cwd, t.rollout_path, t.created_at_ms, t.updated_at_ms, t.archived,
                   t.is_pinned, r.first_unread_turn
            from threads t left join thread_read_receipts r on r.thread_id = t.id
            where coalesce(t.thread_source, '') != 'subagent'
              and t.id not in (select child_thread_id from thread_spawn_edges)
        """).fetchall()
        con.close()
    except sqlite3.Error:
        return []

    now = time.time()
    dismissals = _load_dismissals()
    out: list[Session] = []
    for tid, title, cwd, rollout, created, updated, archived, pinned, first_unread in rows:
        sid = f"codex_{tid}"
        tail = {"turn": None, "asking": False, "prompt": "", "reply": ""}
        r_mtime = 0.0
        path = Path(rollout or "")
        if rollout and path.exists():
            try:
                tail = _read_tail(path)
                r_mtime = path.stat().st_mtime
            except OSError:
                pass
        activity = max((updated or 0) / 1000, r_mtime)
        idle = now - activity
        live = r_mtime and now - r_mtime < WORKING_WINDOW
        unread = first_unread is not None
        detail = ""

        if archived:
            status = "archived"
        elif tail["turn"] == "open" and tail["asking"]:
            status, detail = "needs", "waiting for your approval"
        elif tail["turn"] == "open" or (tail["turn"] is None and live):
            status = "working" if live or idle < LONG_TOOL else "interrupted"
            if status == "interrupted":
                detail = "stopped mid-turn"
        else:
            status = "unread" if unread else "done"

        if dismissals.get(sid) == str(updated) and status in ("needs", "unread", "interrupted"):
            status = "done"
        if status not in ("working", "archived") and idle > STALE_AFTER:
            status = "stale"

        out.append(Session(
            id=sid,
            title=title or "Untitled",
            status=status,
            detail=_clip(detail or tail["reply"], 240),
            project=_project_from_cwd(cwd) if cwd else "",
            activity=activity,
            created=(created or 0) / 1000,
            starred=bool(pinned),
            archived=bool(archived),
            last_prompt=_clip(tail["prompt"], 600),
            last_reply=_clip(tail["reply"], 1200),
            pending_tool="",
            cwd=cwd or "",
            spawned_from="",
            scheduled="",
            agent="codex",
        ))
    return out


def dismiss_key(thread_id: str) -> str | None:
    """What a dismissal of this thread is tied to: its last update time."""
    try:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=2)
        row = con.execute("select updated_at_ms from threads where id = ?",
                          (thread_id.removeprefix("codex_"),)).fetchone()
        con.close()
    except sqlite3.Error:
        return None
    return str(row[0]) if row else None
