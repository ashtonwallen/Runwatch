# Runwatch

Runwatch shows which processes Claude Code and Codex still have running on your Windows machine. Use the tray icon to find and stop a dev server, simulation, or worker. Open the sessions board to see which chats are working, finished, or waiting for you.

## Run

Use Windows, Python 3.12 or later, and `uv`. Run these commands from the repository root.

```powershell
uv sync
uv run runwatch tray
```

Left-click the icon or open <http://127.0.0.1:17851> for the sessions board. The tray icon is gray when idle. An amber badge counts the running jobs and turns orange-red while a job is using CPU. Hover for a summary. Right-click a job to stop it, open its folder, copy the command, or ignore it.

```powershell
uv run runwatch board       # sessions board only
uv run runwatch list        # print running jobs
uv run runwatch kill 3      # stop job 3 from the list
uv run pytest
.\install-startup.ps1      # start at login
```

The default project folders are `D:\Projects` and `~\Documents\Projects`. Set `RUNWATCH_ROOTS` to override them. Separate multiple folder paths with a semicolon.

## Sessions board

The board groups Claude Desktop sessions and Codex chats by what needs attention. **Needs you** means a chat is waiting for input you haven't seen, **Unread** means it finished since you last looked, and **Working** means it is still running. **Back burner** holds a chat until it replies again. The remaining groups are **Ready to review**, **Done**, **Interrupted**, **Stale** after three days idle, and **Archived**.

Select a row to see your last message and the latest reply. **Open** jumps to the chat in Claude or Codex. Running jobs have a **Stop** button at the top of the board. Runwatch stays in the tray without sending notifications.

## Weekly digest

```powershell
uv run runwatch digest
uv run runwatch digest --days 14 --json
```

The digest lists recent sessions, work still waiting for review, interrupted runs, unarchived sessions, and repositories with uncommitted changes. It covers seven days by default. Use `--days` to change the window and `--json` for machine-readable output.

## Which processes count

- Claude Code jobs still running under Bash or PowerShell after 15 seconds.
- Codex jobs started after its first minute. Its own helper processes are skipped.
- Godot or Blender launched by an MCP server.
- Processes running from a project folder whose parent has exited. Runwatch labels these **Starts with Windows**, **App**, or **Orphan**. An orphan has no parent left to stop it.

## Where data lives

Runwatch reads Claude desktop session files in `%APPDATA%\Claude\claude-code-sessions`, Claude transcripts in `~\.claude\projects`, and Codex thread data in `~\.codex`. It keeps its own state in `%APPDATA%\Runwatch`. The original session files are read-only.

[MIT License](LICENSE).
