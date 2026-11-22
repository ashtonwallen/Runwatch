# Runwatch

Tray light for things Claude Code and Codex left running: headless sims, dev servers, detached workers. Plus a board of every agent session and what it's waiting on.

Grey ring means nothing's running. Amber badge counts jobs. Orange-red means one is using real CPU. Hover for a summary. Right-click for each job: stop it, open its folder, copy its command, or ignore it. No notifications.

## Sessions board

Left-click the tray icon, or open http://127.0.0.1:17851. Claude desktop sessions and Codex threads, grouped:

- **Needs you**: asked something you haven't looked at yet.
- **Unread**: finished since you last opened it.
- **Working**.
- **Back burner**: sessions you parked to get back to later. Stays there while quiet; shows under Needs you or Unread if it replies.
- **Ready to review**, **Done**.
- **Interrupted**: stopped mid-turn, usually a crash.
- **Stale**: idle 3+ days. **Archived**.

Once you open a session it leaves Needs you. Dismiss moves one to Done until it replies again. Click a row for your last message and the last reply; Open jumps to it in Claude or Codex. Running jobs sit on top with a Stop button. Repeat runs of a scheduled task fold into one row. Theme button cycles auto, light and dark.

Reads the Claude app's session files (`%APPDATA%\Claude\claude-code-sessions`), Claude transcripts (`~\.claude\projects`), and Codex's thread database and rollouts (`~\.codex`). Read-only. Dismissals live in `%APPDATA%\Runwatch\dismissed.json`.

## Weekly digest

`uv run runwatch digest` lists sessions active in the last week plus anything still flagged: waiting on you, interrupted, ready to review, uncommitted work, back burner. Unlike the board, a question stays flagged after you've glanced at it, until the session takes another turn. Also lists repos with unsaved work and idle sessions never archived. `--days N` changes the window, `--json` is for scripts. The "Weekly session check-in" scheduled task turns it into a note in the Obsidian vault every Sunday.

## Run

```powershell
uv sync
uv run runwatch tray            # tray icon + sessions board
uv run runwatch board           # board only, no tray
uv run runwatch list            # print jobs
uv run runwatch kill 3          # stop job 3 from the list
uv run pytest                   # scanner tests
.\install-startup.ps1           # start at login
```

## What counts as a job

- Anything still alive under a Claude session's Bash or PowerShell tool call, older than 15s (`--min-age`).
- Anything Codex's app-server, exec-server or sandbox service started after its first minute, except its own tool helpers (JS REPL, computer use, plugins, MCP servers).
- Godot or Blender launched by an MCP server.
- Parentless processes whose working folder is under `D:\Projects` or `Documents\Projects`. Labelled **Starts with Windows** if a Startup shortcut, Run key or logon task points at its folder (or it started within 5 minutes of boot), **App** if it has a window, otherwise **Orphan**.

Each job shows a short name (the script or project it runs), its full command, and where it came from. Orphans are flagged: nothing will stop them.

Git Bash pipelines lose their parent instantly, so detached processes started within 3s of a live tool-call shell are credited to it.

Ignored jobs live in `%APPDATA%\Runwatch\ignore.txt`, one substring per line.
