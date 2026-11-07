# Runwatch

Tray light for things Claude Code sessions left running: headless sims, dev servers, detached workers.

Grey ring means nothing's running. Amber badge counts jobs. Orange-red means one is using real CPU. Hover for a summary. Right-click for each job: stop it, open its folder, copy its command, or ignore it. A toast fires when a job starts and when it ends.

## Run

```powershell
uv sync
uv run runwatch tray            # tray icon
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
