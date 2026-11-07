# Runwatch

Tray light for things Claude Code sessions left running: headless sims, dev servers, detached workers.

Grey ring means nothing's running. Amber badge counts jobs. Orange-red means one is using real CPU. Hover for a summary. Right-click for each job: stop it, open its folder, copy its command, or ignore it. No notifications.

## Sessions board

Left-click the tray icon, or open http://127.0.0.1:17851. Every Claude desktop Code session, grouped: needs you, working, ready to review, done, interrupted, stale (idle 3+ days), archived. Running jobs sit on top with a Stop button. Click a session to see your last message and Claude's last reply; "Open in Claude" jumps to it in the app. Repeat runs of a scheduled task fold into one row.

State comes from the app's session files (`%APPDATA%\Claude\claude-code-sessions`) and the tail of each transcript in `~\.claude\projects`. Read-only; nothing is written back.

## Run

```powershell
uv sync
uv run runwatch tray            # tray icon + sessions board
uv run runwatch board           # board only, no tray
uv run runwatch list            # print jobs
uv run runwatch kill 3          # stop job 3 from the list
.\install-startup.ps1           # start at login
```

## What counts as a job

- Anything still alive under a session's Bash or PowerShell tool call, older than 15s (`--min-age`).
- Godot or Blender launched by an MCP server.
- Orphans: processes whose parent died and whose working folder is under `D:\Projects` or `Documents\Projects`.

Git Bash pipelines lose their parent instantly, so detached processes started within 3s of a live tool-call shell are credited to it.

Ignored jobs live in `%APPDATA%\Runwatch\ignore.txt`, one substring per line.
