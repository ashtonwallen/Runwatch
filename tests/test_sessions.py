"""Session state rules on fake app metadata (no real sessions read)."""

import json
import time

import pytest

from runwatch import codex, sessions


@pytest.fixture
def env(tmp_path, monkeypatch):
    app = tmp_path / "app" / "acct" / "org"
    app.mkdir(parents=True)
    monkeypatch.setattr(sessions, "APP_DIR", tmp_path / "app")
    monkeypatch.setattr(sessions, "TRANSCRIPTS", tmp_path / "transcripts")
    monkeypatch.setattr(sessions, "DISMISS_FILE", tmp_path / "dismissed.json")
    monkeypatch.setattr(sessions, "PIN_FILE", tmp_path / "back_burner.json")
    monkeypatch.setattr(codex, "load_threads", lambda: [])
    return app


def write(app, sid, **fields):
    now_ms = time.time() * 1000
    meta = {"sessionId": sid, "cliSessionId": "x", "title": sid, "isArchived": False,
            "createdAt": now_ms - 3_600_000, "lastActivityAt": now_ms - 600_000,
            "lastTurnEdgeAt": now_ms - 600_000, "lastAssistantUuid": "a1", **fields}
    (app / f"{sid}.json").write_text(json.dumps(meta), encoding="utf-8")


def status(sid):
    return next(s.status for s in sessions.load_sessions() if s.id == sid)


SID = "local_00000000-0000-0000-0000-000000000001"


def test_unopened_finished_session_is_unread(env):
    write(env, SID)
    assert status(SID) == "unread"


def test_opened_session_is_done(env):
    write(env, SID, lastFocusedAt=time.time() * 1000)
    assert status(SID) == "done"


def test_scheduled_run_is_never_unread(env):
    write(env, SID, scheduledTaskId="morning-brief")
    assert status(SID) == "done"


def test_dismiss_clears_unread_until_next_reply(env):
    write(env, SID)
    assert sessions.dismiss(SID)
    assert status(SID) == "done"
    write(env, SID, lastAssistantUuid="a2")  # Claude replied again
    assert status(SID) == "unread"


def transcript(tmp_path, entries):
    d = tmp_path / "transcripts" / "proj"
    d.mkdir(parents=True, exist_ok=True)
    (d / "x.jsonl").write_text("\n".join(json.dumps(e) for e in entries), encoding="utf-8")


def test_stopped_turn_is_not_working(env, tmp_path):
    write(env, SID, lastFocusedAt=time.time() * 1000)
    transcript(tmp_path, [
        {"type": "user", "message": {"content": "do the thing"}},
        {"type": "assistant", "message": {"stop_reason": None, "content": [{"type": "text", "text": "ok"}]}},
        {"type": "user", "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
    ])
    s = next(s for s in sessions.load_sessions() if s.id == SID)
    assert s.status == "done"
    assert s.last_prompt == "do the thing"


def test_seen_question_leaves_needs_you(env):
    blocked = {"postTurnSummary": {"status_category": "blocked", "needs_action": "waiting"},
               "postTurnSummaryFor": "a1"}
    write(env, SID, **blocked)
    assert status(SID) == "needs"
    write(env, SID, lastFocusedAt=time.time() * 1000, **blocked)
    assert status(SID) == "done"


def test_back_burner_holds_quiet_sessions_only(env):
    write(env, SID, lastFocusedAt=time.time() * 1000)
    assert sessions.pin(SID)
    assert status(SID) == "pinned"
    blocked = {"postTurnSummary": {"status_category": "blocked", "needs_action": "?"},
               "postTurnSummaryFor": "a2", "lastAssistantUuid": "a2"}
    write(env, SID, **blocked)  # it asks something: that wins
    assert status(SID) == "needs"
    assert sessions.pin(SID, on=False)
    write(env, SID, lastFocusedAt=time.time() * 1000)
    assert status(SID) == "done"
