"""Weekly digest buckets on fake app metadata (no real sessions or repos read)."""

import json
import subprocess
import time

import pytest

from runwatch import codex, digest, sessions

DAY_MS = 86_400_000


@pytest.fixture
def env(tmp_path, monkeypatch):
    app = tmp_path / "app" / "acct" / "org"
    app.mkdir(parents=True)
    monkeypatch.setattr(sessions, "APP_DIR", tmp_path / "app")
    monkeypatch.setattr(sessions, "TRANSCRIPTS", tmp_path / "transcripts")
    monkeypatch.setattr(sessions, "DISMISS_FILE", tmp_path / "dismissed.json")
    monkeypatch.setattr(sessions, "PIN_FILE", tmp_path / "back_burner.json")
    monkeypatch.setattr(codex, "load_threads", lambda: [])
    digest._git_cache.clear()
    return app


def sid(n):
    return f"local_00000000-0000-0000-0000-{n:012d}"


def write(app, n, age_days=0.1, **fields):
    now_ms = time.time() * 1000
    t = now_ms - age_days * DAY_MS
    meta = {"sessionId": sid(n), "cliSessionId": "x", "title": f"s{n}", "isArchived": False,
            "createdAt": t - 3_600_000, "lastActivityAt": t, "lastTurnEdgeAt": t,
            "lastFocusedAt": now_ms, "lastAssistantUuid": "a1", **fields}
    (app / f"{sid(n)}.json").write_text(json.dumps(meta), encoding="utf-8")


def blocked(detail="awaiting your picks"):
    return {"postTurnSummary": {"status_category": "blocked", "status_detail": detail,
                                "needs_action": "pick one"},
            "postTurnSummaryFor": "a1"}


def rows(d):
    return {r["id"]: r for r in d["sessions"]}


def test_question_stays_flagged_after_you_looked(env):
    write(env, 1, **blocked())  # lastFocusedAt is after the turn: the board calls this done
    r = rows(digest.build())[sid(1)]
    assert r["hint"] == "waiting on you"
    assert r["needs_action"] == "pick one"
    assert r["link"].endswith(sid(1))


def test_summary_of_an_older_turn_is_ignored(env):
    write(env, 1, **{**blocked(), "postTurnSummaryFor": "older"})
    assert rows(digest.build())[sid(1)]["hint"] == "done"


def test_old_quiet_session_goes_to_older_but_old_question_stays(env):
    write(env, 1, age_days=20)
    write(env, 2, age_days=20, **blocked())
    d = digest.build(days=7)
    assert [r["id"] for r in d["older"]] == [sid(1)]
    assert sid(2) in rows(d)


def test_archived_and_scheduled_runs_are_left_out(env):
    write(env, 1, isArchived=True)
    write(env, 2, scheduledTaskId="morning-brief")
    d = digest.build()
    assert not d["sessions"] and not d["older"]


def test_uncommitted_changes_in_a_written_repo(env, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "new.txt").write_text("x", encoding="utf-8")
    write(env, 1, age_days=15, writtenRepositories=["\\\\?\\" + str(repo)])
    d = digest.build(days=7)
    r = rows(d)[sid(1)]
    assert r["hint"] == "uncommitted work"
    assert r["repos"][0]["changed"] == 1
    assert d["repos"][0]["repo"] == str(repo) and d["repos"][0]["sessions"] == ["s1"]


def test_text_render_groups_by_bucket(env):
    write(env, 1, **blocked())
    write(env, 2, age_days=20)
    text = digest.render(digest.build())
    assert "WAITING ON YOU (1)" in text and "pick one" in text
    assert "IDLE LONGER, NOT ARCHIVED (1)" in text
