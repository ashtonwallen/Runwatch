# Runwatch

Runwatch is a tray icon that shows what Claude Code and Codex have left running, such as headless sims, dev servers and detached workers. It also has a board that lists every agent session and what each one is waiting on.

It runs on Windows only and doesn't send notifications. It reads session data from Claude and Codex without changing it, and can stop the jobs it finds.

## Tray

The icon is a grey ring when nothing is running. An amber badge shows how many jobs are running, and it turns orange-red when one of them is using real CPU.

Hovering over the icon shows a summary. Right-click a job to stop it, open its folder, copy its command or ignore it.

## Sessions board

Left-click the tray icon or open http://127.0.0.1:17851 to see the board. It lists Claude desktop sessions and Codex threads in these groups:

- **Needs you**: asked something you haven't looked at yet.
- **Unread**: finished since you last opened it.
- **Working**: still running.
- **Back burner**: parked for later. It moves back up if it replies.
- **Ready to review** and **Done**.
- **Interrupted**: stopped partway through a turn, usually because of a crash.
- **Stale**: idle for 3 or more days.
- **Archived**.

Clicking a row shows your last message and the last reply. The Open button takes you to the session in Claude or Codex. Running jobs are listed at the top, each with a Stop button.

## Weekly digest

`uv run runwatch digest` lists the week's sessions and any that are still flagged as waiting on you, interrupted, ready to review or holding uncommitted work. It also lists repos with unsaved changes and sessions that were never archived. Use `--days N` to change the window and `--json` to get output for scripts.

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

Project folders default to `D:\Projects` and `~\Documents\Projects`. To use your own folders, set `RUNWATCH_ROOTS` to a list separated by `;`.

## What counts as a job

- Any process still alive under a Claude session's Bash or PowerShell call after 15 seconds.
- Any process Codex starts after its first minute, except Codex's own helpers.
- Godot or Blender when an MCP server launched it.
- Processes with no parent that run from a project folder. These are labelled **Starts with Windows**, **App** or **Orphan**. Orphans are flagged because nothing else will stop them.

## Data it reads

Runwatch reads Claude app session files (`%APPDATA%\Claude\claude-code-sessions`), Claude transcripts (`~\.claude\projects`) and Codex's thread database (`~\.codex`). It never writes to them. Its own state is stored in `%APPDATA%\Runwatch`.

## License

MIT
