"""Weekly digest of agent sessions: what's waiting on you, what's unfinished, what to come back to.

Unlike the board, a session that asked something stays flagged after you've looked at it,
until it gets a new turn. Read-only: nothing here changes a session or a repo.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import subprocess
import time

from . import sessions as S

ORDER = ["waiting on you", "interrupted", "ready to review", "uncommitted work", "back burner",
         "unread", "working", "done"]
FLAGGED = {"waiting on you", "interrupted", "ready to review", "uncommitted work"}


def _meta(sid: str) -> dict:
    if not S.SESSION_ID.match(sid):
        return {}
    for p in S.APP_DIR.glob(f"*/*/{sid}.json"):
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


_git_cache: dict[str, dict | None] = {}


def git_state(path: str) -> dict | None:
    """Branch, changed files and unpushed commits, or None if it isn't a git repo."""
    if path in _git_cache:
        return _git_cache[path]
    state = None
    try:
        r = subprocess.run(["git", "-C", path, "status", "--porcelain=v1", "-b"],
                           capture_output=True, text=True, timeout=20)
        if r.returncode == 0:
            lines = r.stdout.splitlines()
            head = lines[0] if lines else ""
            m = re.search(r"ahead (\d+)", head)
            state = {"repo": path, "branch": head[3:].split("...")[0].strip(),
                     "changed": len(lines) - 1, "unpushed": int(m.group(1)) if m else 0}
    except (OSError, subprocess.TimeoutExpired):
        pass
    _git_cache[path] = state
    return state


def _norm(path: str) -> str:
    return path.removeprefix("\\\\?\\").rstrip("\\/")


def _repos(s: S.Session, meta: dict) -> list[dict]:
    paths = [_norm(p) for p in meta.get("writtenRepositories") or []]
    if not paths and s.cwd and not S._is_root(_norm(s.cwd)):
        paths = [_norm(s.cwd)]
    return [g for g in (git_state(p) for p in dict.fromkeys(paths)) if g]


def _hint(s: S.Session, summary: dict, repos: list[dict]) -> str:
    if s.status == "working":
        return "working"
    if s.status == "needs" or summary.get("status_category") == "blocked" or summary.get("needs_action"):
        return "waiting on you"
    if s.status == "interrupted":
        return "interrupted"
    if s.status == "review" or summary.get("status_category") == "review_ready":
        return "ready to review"
    if any(r["changed"] for r in repos):  # unpushed commits are a repo fact, listed once
        return "uncommitted work"
    if s.pinned:
        return "back burner"
    if s.status == "unread":
        return "unread"
    return "done"


def build(days: float = 7, now: float | None = None) -> dict:
    now = now or time.time()
    since = now - days * 86400
    recent, older = [], []
    touched: dict[str, dict] = {}  # repo with unsaved work → state + sessions that wrote to it
    for s in S.load_sessions():
        if s.archived or s.scheduled:
            continue
        meta = _meta(s.id)
        summary = meta.get("postTurnSummary") or {}
        if meta.get("postTurnSummaryFor") != meta.get("lastAssistantUuid"):
            summary = {}  # a summary of an older turn says nothing about now
        repos = _repos(s, meta)
        for g in repos:
            if g["changed"] or g["unpushed"]:
                touched.setdefault(g["repo"].lower(), {**g, "sessions": []})["sessions"].append(s.title)
        hint = _hint(s, summary, repos)
        row = {
            "id": s.id,
            "link": f"claude://claude.ai/epitaxy/{s.id}" if s.agent == "claude" else "",
            "agent": s.agent,
            "title": s.title,
            "project": s.project.strip(),
            "last_active": dt.datetime.fromtimestamp(s.activity).strftime("%Y-%m-%d"),
            "days_idle": round((now - s.activity) / 86400, 1),
            "hint": hint,
        }
        if s.activity >= since or s.pinned or hint in FLAGGED:
            quiet = hint == "done"  # finished: the summary says enough
            row.update({
                "cwd": _norm(s.cwd),
                "status": s.status,
                "back_burner": s.pinned,
                "summary": summary.get("status_detail") or "",
                "needs_action": summary.get("needs_action") or "",
                "wrap_up": S._clip(str((meta.get("turnWrapUp") or {}).get("description") or s.detail), 300),
                "last_prompt": S._clip(s.last_prompt, 150 if quiet else 300),
                "last_reply": S._clip(s.last_reply, 250 if quiet else 700),
                "repos": repos,
            })
            recent.append(row)
        else:
            older.append(row)
    recent.sort(key=lambda r: (ORDER.index(r["hint"]), r["days_idle"]))
    older.sort(key=lambda r: r["days_idle"])
    return {"generated": dt.datetime.fromtimestamp(now).isoformat(timespec="minutes"),
            "days": days, "sessions": recent, "older": older,
            "repos": sorted(touched.values(), key=lambda g: g["repo"].lower())}


def render(d: dict) -> str:
    out = [f"Sessions active in the last {d['days']:g} days, plus anything still flagged "
           f"(generated {d['generated']})"]
    for hint in ORDER:
        rows = [r for r in d["sessions"] if r["hint"] == hint]
        if not rows:
            continue
        out += ["", f"{hint.upper()} ({len(rows)})"]
        for r in rows:
            note = r["needs_action"] or r["summary"] or r["wrap_up"]
            out.append(f"- {r['title']} [{r['project'] or '-'}] {r['last_active']}")
            if note:
                out.append(f"    {S._clip(str(note), 160)}")
    if d["repos"]:
        out += ["", f"REPOS WITH UNSAVED WORK ({len(d['repos'])})"]
        out += [f"- {g['repo']} ({g['branch']}): {g['changed']} changed, {g['unpushed']} unpushed"
                for g in d["repos"]]
    if d["older"]:
        out += ["", f"IDLE LONGER, NOT ARCHIVED ({len(d['older'])})"]
        out += [f"- {r['title']} [{r['project'] or '-'}] {r['last_active']}" for r in d["older"]]
    return "\n".join(out)
