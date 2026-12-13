# Huginn Commands

Complete reference for the `huginn` CLI (binary alias: `hug`). Run
`huginn <command> --help` for the built-in help of any command.

Conventions used below:

- `<task_id>` accepts a full ID (`tsk-01`) or its short number (`1`).
- Options with values take the next argument: `--tag ml` (or `--tag=ml`).
- Most mutation commands support the global `--json` flag where noted.

## Global options (before the command)

| Option | Meaning |
|---|---|
| `--repo <path>` | Operate on this repo root instead of discovering it upward from the current directory |
| `--device <alias>` | Pretend this machine is device `<alias>` for filtering (≠ `add --device`, see below) |
| `--json` | Machine-readable JSON output instead of human text |
| `--version` | Print version and exit |
| `--help` | Show help (also `huginn <command> --help`) |
| `--install-completion` | Install shell completion for the current shell |
| `--show-completion` | Print the completion script to copy/customize |

Example: `huginn --repo ~/Projects/Todo --json status`

## Everyday tasks

### `init [--shadow] [--no-ui] [--name <name>]`

One-time setup: probe hardware, detect the project stack, create `.tasks`
+ `.tasks.assets/`, register `__tasks__/` in `.git/info/exclude`, build the
SQLite index. Re-running init on an existing project upserts your device.
`--shadow` uses shadow storage (`refs/huginn/main`, see `handoff`).
`--name` sets the project name (default: folder name). `--no-ui` skips the
post-init UI hint.

### `add [title] [options]`

Append a task (prompts for the title when omitted).

| Flag | Meaning |
|---|---|
| `--device <predicate>` | Which machines the task is for: `@any` (default), `@gpu`, `@linux`, `@ram>=32g`, `@workstation`, … (compounds allowed: `"@gpu @ram>=32g"`) |
| `--tag <tag>` | Tag; repeatable (`--tag a --tag b`) |
| `--file <path>` | Repo-relative file this task relates to |
| `--assignee <alias\|name>` | Owner (distinct from the device predicate) |
| `--priority <low\|normal\|high>` | Priority used for sorting/filters |
| `--due <YYYY-MM-DD>` | Due date |
| `--every <day\|week\|month>` | Recurring task: completing it spawns the next instance |
| `--template <bug\|feature\|research>` | Prefill tags/priority/starter subtasks |
| `--cmd <command>` | Runnable shell command attached to the task (see `run`) |
| `--subtask <title>` | Starter subtask; repeatable |

### `start <task_id>` / `done <task_id>`

Set status to `in_progress` / `done`. Omitting the ID prompts with a list.
Completing a recurring task respawns its next instance and prints it.

### `list [--all] [--mine] [--unassigned] [--overdue]`

List tasks runnable on this device, sorted by priority, then due date.
`--all` ignores device predicates; `--mine` = assigned to this device;
`--unassigned` = no assignee; `--overdue` = due < today and not done.

### `status [--all] [--brief] [--mine] [--unassigned] [--overdue]`

Project summary: branch, hardware profile, handoff banner, task counts.
`--brief` prints the compact 3–5 line form (git hooks, prompts); `--all`
shows every device's tasks; field filters as in `list`. `@mentions` of
your alias appear when present.

### `edit <task_id> [options]`

Update fields in place (only passed options change):
`--title`, `--device`, `--tag` (replace), `--file`, `--assignee`,
`--clear-assignee`, `--priority`, `--due`, `--clear-due`, `--status`,
`--cmd`, `--clear-cmd`.

### `delete <task_id> [--yes]`

Remove a task. Prompts for confirmation unless `--yes`.

### `archive [--done]`

Move done tasks into the manifest's `[archive]` section (IDs stay reserved).

### `subtask <add|done|list> <task_id> [value]`

`add <id> <title>` appends a subtask · `done <id> <index>` (1-based) marks
it done · `list <id>` shows the checklist.

### `run <task_id> [--dry-run]`

Run the task's attached `--cmd` command in the repo root — only after
checking the task's device predicate against this host (refuses with the
failing predicate named). `--dry-run` prints the command and verdict
without executing. Exit code propagates.

### `search <keyword>`

Case-insensitive search across task titles/tags, file notes, `[doc]`, and
scratchpads. Supports `--json` (global).

### `undo`

Reverse the last CLI mutation (multi-snapshot journal in `__tasks__/`).

## Notes, scratchpads, opening things

### `note <file> [text] [--clear]`

`note <file>` prints the note · `note <file> <text>` sets it ·
`--clear` deletes it. `<file>` is a repo-relative path.

### `scratch [tab] [--append <text>] [--edit]`

Print a scratchpad tab (default `shared`), append a line, or open it in
`$EDITOR` with `--edit`.

### `open [studio|tasks|assets|doc] [--port <n>] [--no-open]`

`studio` (default) launches the Web Studio · `tasks` opens `.tasks` in
`$EDITOR` · `assets` opens `.tasks.assets/` · `doc` edits the document
content in `$EDITOR` and saves it back.

## Studio & TUI

### `ui [--port <n>] [--no-open]`

Start the Web Studio on `127.0.0.1` (default port 7474, auto-selects a
free one) and open the browser unless `--no-open`. On SSH/headless it
falls back to the TUI. Stop with Ctrl+C.

### `tui`

Launch the Textual terminal dashboard. Keys: `j/k` move · `Space` toggle
status · `a` add · `f` this-device/all · `/` search · `Tab` panes · `q` quit.

## Handoff & sync

### `handoff --to <device> [-m <summary>] [--no-push] [--include-dirty] [--wip]`

Record a handoff to another registered device, commit `.tasks`, and push
(unless `--no-push`). `--include-dirty` lists dirty files in the handoff.
`--wip` additionally snapshots uncommitted work to `huginn/wip/<branch>`
so the other machine can pick it up with `resume --wip`.

### `resume [--no-pull] [--no-checkout] [--wip]`

Pull latest state, check out the handoff branch (safely: refuses on a
dirty tree), rebuild the index, and print the summary + next tasks.
`--wip` also applies the sender's WIP snapshot. `--no-pull`/`--no-checkout`
skip those steps.

### `sync`

Pull (rebase) + push Huginn state. Refuses on a dirty tree.

### `hook <install|uninstall>`

Install/remove the fenced post-checkout hook that runs
`huginn status --brief` in `.git/hooks/post-checkout`. User hook content
is preserved.

## Collaboration

### `assign <task_id> --to <device|owner>`

Set the task's assignee.

### `claim <task_id>` / `release <task_id>`

Claim = assign to this device + mark `in_progress` (warns if another
device held it). Release clears the assignee.

### `comment <task_id> <text>` / `comments <task_id>`

Append/read append-only per-task comments (authored by this device).

### `activity [--since <git-ref>]`

Recent `.tasks` changes from git history (shadow mode: from the shadow
ref). `--since <ref>` limits to commits after that ref.

### `report [--week] [--since <git-ref>]`

Standup summary: tasks grouped by assignee with counts, plus recent
`.tasks` commits (`--week` = last 7 days).

### `share <task_id>`

Print a paste-ready Markdown summary of a task (for PRs/issues/chat).

### `status` mentions

`status`/`status --brief` show a mentions line when your alias is
`@mentioned` in doc/notes/comments.

## Data, config & maintenance

### `export [--format <json|csv|md>] [--output <file>]`

Export tasks (default JSON to stdout; `--format csv|md` supported).

### `import <file>`

Import tasks from a CSV, JSON, or Markdown-checklist (`- [ ]` / `- [x]`)
file.

### `backup` / `restore [latest|<snapshot>]`

Snapshot `.tasks` + `.tasks.assets/` into `__tasks__/backups/<timestamp>/`;
restore copies a snapshot back and rebuilds the index (`latest` = newest).

### `config [list|get|set|alias] [key] [value…]`

Global user config (`~/.config/huginn/config.toml`):
`config list` · `config get <key>` · `config set <key> <value>` (e.g.
`device`, `editor`) · `config alias <name> <command…>` defines a user
shortcut (`huginn config alias standup status --brief`, then
`huginn standup`).

### `doctor [--fix]`

Health check: merge-conflict markers (line/section), schema validity,
storage-mode/shadow-ref consistency, `.git/info/exclude`, SQLite
integrity. `--fix` repairs the exclude entry and rebuilds the index.
Exits non-zero while issues remain.

### `merge-driver [ancestor current other] [--install]`

Internal git merge-driver entry point (`%O %A %B` files; normally invoked
by git). `--install` registers `.tasks merge=huginn` in `.gitattributes`
and `merge.huginn.driver` in git config for this repo.

### `gh sync [--dry-run]`

Optional, off by default: mirror open tasks to GitHub Issues via the
`gh` CLI (dedupe by `[tsk-NN]` title). Without `gh` it reports
“skipped” and exits 0. `--dry-run` prints the planned `gh` commands.

## Aliases (built-in)

| Alias | Command |
|---|---|
| `st` | `status` |
| `ls` | `list` |
| `new` | `add` |
| `fin`, `did` | `done` |
| `hug` | short binary alias for `huginn` (same commands) |

User-defined aliases: `huginn config alias <name> <command…>` (see `config`).

## Device predicates (for `--device` on `add`)

`@any` · `@gpu` / `@no-gpu` (discrete GPU ≥4 GiB VRAM, or explicit `@gpu`
capability) · `@linux` / `@macos` / `@windows` · `@headless` / `@gui` ·
`@ram>=32g`, `@ram<=16g`, `@vram>=8g`, `@vram<=4g` · `@<device-alias>` ·
compounds joined by space/comma (AND), e.g. `"@gpu @ram>=32g"`.
