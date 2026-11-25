# Runwatch

Tray light for things Claude Code and Codex leave running. Headless sims, dev servers, detached workers. Plus a board of every agent session and what it's waiting on.

Windows only. Read-only. No notifications.

## Tray

Grey ring: nothing running. Amber badge: count of jobs. Orange-red: one is using real CPU.

Hover for a summary. Right-click a job to stop it, open its folder, copy its command or ignore it.

## Sessions board

Left-click the tray icon, or open http://127.0.0.1:17851. Claude desktop sessions and Codex threads, grouped:

- **Needs you**: asked something you haven't looked at.
- **Unread**: finished since you last opened it.
- **Working**.
- **Back burner**: parked for later. Jumps back up if it replies.
- **Ready to review**, **Done**.
- **Interrupted**: stopped mid-turn, usually a crash.
- **Stale**: idle 3+ days. **Archived**.

Click a row for your last message and the last reply. Open jumps to it in Claude or Codex. Running jobs sit on top with a Stop button.

## Weekly digest

`uv run runwatch digest` lists the week's sessions and anything still flagged: waiting on you, interrupted, ready to review, uncommitted work. Also repos with unsaved changes and sessions never archived. `--days N` changes the window. `--json` for scripts.

## Run

```powershell
uv sync
uv run runwatch tray            # tray icon + sessions board
uv run runwatch board           # board only
uv run runwatch list            # print jobs
uv run runwatch kill 3          # stop job 3
uv run pytest
.\install-startup.ps1           # start at login
```

Project folders default to `D:\Projects` and `~\Documents\Projects`. Set `RUNWATCH_ROOTS` to your own, separated by `;`.

## What counts as a job

- Anything alive under a Claude session's Bash or PowerShell call, older than 15s.
- Anything Codex starts after its first minute, minus its own helpers.
- Godot or Blender launched by an MCP server.
- Parentless processes running from a project folder. Labelled **Starts with Windows**, **App** or **Orphan**. Orphans are flagged: nothing will stop them.

## Data it reads

Claude app session files (`%APPDATA%\Claude\claude-code-sessions`), Claude transcripts (`~\.claude\projects`), Codex's thread database (`~\.codex`). Never writes to them. Its own state lives in `%APPDATA%\Runwatch`.

## License

MIT
