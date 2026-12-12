# How Huginn Works

An in-depth tour of Huginn's architecture, storage formats, data flows, and
the reasoning behind them. For a quick start, see [README.md](README.md).
For the forward plan see `docs/PLAN.txt`; for the per-commit implementation
history see `docs/REPORT.txt`.

---

## 1. Purpose and invariants

Huginn is a Git-native, local-first project studio: a CLI (`huginn`/`hug`),
a local Web Studio, and a terminal UI (TUI) sharing one core engine, built
for developers and researchers who move work between a laptop, a GPU
workstation, and headless SSH servers.

Invariants that shape every decision below:

- **Offline-first** — no command requires network access or a cloud account.
  Sync happens through ordinary Git transports the user already controls.
- **Durable state is plain text** — the tracked `.tasks` TOML manifest (plus
  `.tasks.assets/` media) is the source of truth. Everything else is a
  disposable cache that can be rebuilt at any time.
- **Fast cold start** — core CLI commands avoid importing heavy subsystems
  (FastAPI, Textual, watchfiles, pathspec, psutil). They are lazy-imported
  inside the `ui`/`tui` handlers only; a test guard asserts a cold
  `import huginn.cli.app` loads none of them.
- **Deterministic, merge-friendly serialization** — comments and formatting
  survive edits; diffs are minimal single-hunk changes.
- **Clean git hygiene** — the SQLite cache (`__tasks__/`) is registered in
  `.git/info/exclude`, never in the tracked `.gitignore`.

## 2. System architecture

```
┌────────────────┬──────────────────────┬──────────────────┐
│ CLI            │ Web Studio           │ TUI              │
│ Typer app +    │ React SPA served by  │ Textual 3-pane   │
│ fast status    │ FastAPI on 127.0.0.1 │ dashboard        │
│ path (no       │ + SSE live sync      │ (SSH-friendly)   │
│ Typer import)  │                      │                  │
└───────┬────────┴──────────┬───────────┴────────┬─────────┘
        │                   │                    │
┌───────▼───────────────────▼────────────────────▼─────────┐
│ Core engine (shared by all three surfaces)               │
│  manifest · workspace paths · predicates · hardware      │
│  scanner/SQLite index · git wrapper · handoff/shadow     │
└───────┬───────────────────┬────────────────────┬─────────┘
        │                   │                    │
   .tasks (tracked)   __tasks__/index.db   .tasks.assets/
   TOML manifest       SQLite cache         tracked media
        │
   (shadow mode: the same files on refs/huginn/main,
    materialized under __tasks__/shadow/)
```

All three surfaces call the same Python services (manifest load/mutate/save,
index refresh, git operations). The web server is a thin HTTP layer over
that engine; the TUI calls it directly. This is why CLI, GUI, and TUI can
never disagree about project state: there is exactly one writer logic.

## 3. Repository & package layout

```
pyproject.toml              hatchling build, console scripts huginn+hug
requirements.txt            pinned deps exported from uv.lock (runtime+dev+extras)
uv.lock                     canonical lockfile
frontend/                   React+TS+Vite source (build-time only)
  src/{main.tsx,App.tsx,DocEditor.tsx,api.ts,markdown.ts,styles.css}
src/huginn/
  __init__.py               version only, zero heavy imports
  cli/
    fastmain.py             Typer-free entry (warm status/--version)
    app.py                  Typer root + command registration + user aliases
    commands/               init, tasks, status, notes, extras (search/undo/
                            open/share/export/import), handoff, hooks/collab,
                            doctor, backup, config, merge_driver, gh_bridge,
                            ui, tui, common (persist/journal/fast-view compat)
  core/
    models.py               dataclasses: Project/Device/Task/Subtask/Comment/…
    manifest.py             tomlkit round-trip engine, atomic writes
    conflicts.py            pre-parse git conflict-marker scanner
    config.py               WorkspacePaths + repo discovery
    fast_status.py          SQLite fast view + sort/filter (Typer-free)
    predicates.py           @device predicate evaluator
    ids.py                  tsk-NN generation + numeric short-ref resolution
    user_config.py          XDG global config + alias expansion
  hardware/
    probe.py                OS/arch/RAM/headless/SSH profile
    gpu.py                  nvidia-smi / rocm-smi / Apple Silicon parsers
    matcher.py              hostname -> [devices.*] alias matching
  storage/
    db.py                   SQLite WAL schema, device_cache, tasks mirror
    scanner.py              .gitignore-aware incremental scanner
    exclude.py              .git/info/exclude registration
    assets.py               content-hash asset names + traversal-safe paths
  git/
    repo.py                 subprocess git wrapper (never raises)
    handoff.py              handoff/resume/sync service (CLI + server share it)
    shadow.py               refs/huginn/main plumbing engine
    hooks.py                post-checkout hook fenced-block manager
    merge_driver.py         structured three-way .tasks merge
  server/
    app.py                  FastAPI factory, security middleware, static serving
    state.py                per-app state: paths, loop guard, profile cache
    sse.py                  Server-Sent Events broadcaster
    watcher.py              watchfiles monitor (debounce + self-write guard)
    routes/                 state, tasks, files, doc, scratchpads, assets,
                            handoff, events
  tui/app.py                Textual 3-pane dashboard
  web/static/               pre-compiled React bundle (shipped in the wheel)
tests/
  unit/                     manifest, predicates, hardware parsers, storage,
                            packaging (cold-import guard), git wrapper
  integration/              CLI lifecycle, scanner (10k files), handoff
                            two-clone, shadow ref, collaboration, hooks,
                            short-UX, config/backup, merge driver, gh bridge,
                            fast-status parity/latency, ui subprocess
  server/                   REST API, watcher/SSE, static serving
  tui/                      Textual pilot tests
.github/workflows/ci.yml    Linux/macOS/Windows × Python 3.11–3.13
```

## 4. Storage formats

### 4.1 `.tasks` — the manifest (tracked, source of truth)

Deterministic TOML, written via **tomlkit round-trip** so hand-written
comments, blank lines, and ordering survive CLI edits. Canonical section
order on creation: `[project]`, `[handoff]` (transient), `[devices.*]`,
`[[tasks]]`, `[files.*]`, `[scratchpads]`, `[doc]`, `[archive]`.

```toml
[project]
name = "Todo"
version = "1.0.0"
created_at = 2026-12-12T13:54:18Z
storage_mode = "working_tree"

[devices.madhan-zenbook]
hostname = "Madhan-Zenbook"
os = "linux"
capabilities = ["@linux", "@gui"]

[[tasks]]
id = "tsk-01"
title = "revamp project"
status = "todo"                 # todo | in_progress | done
device = "@any"                 # predicate or alias (§6)
tags = ["revamp"]
assignee = "workstation"        # optional owner (distinct from device)
priority = "high"               # optional: low|normal|high
due = 2026-12-20                # optional ISO date

[[tasks.subtasks]]              # optional checklist
title = "design"
done = false

[[tasks.comments]]              # optional, append-only
author = "laptop"
text = "blocked on api"
created_at = 2026-12-12T14:34:30Z

[files."src/main.py"]           # per-file architectural note (POSIX path)
note = "entry point"

[scratchpads]
shared = "pytest -q\n"

[doc]
content = "# Project document\n…"
```

Merge-friendliness rules enforced by the writer: tasks append (never
reorder in place), `[files.*]` keys inserted lexicographically, POSIX
paths, LF endings, trailing newline, and **atomic writes** (temp file in
the same directory + `fsync` + `os.replace`) so concurrent readers and the
file watcher never see a partial file.

**Conflict pre-scan.** Before TOML parsing, the loader scans raw text for
git conflict markers using git's exact format — `<<<<<<< [label]`, a bare
`=======` line *inside an open conflict block*, `>>>>>>> [label]`. A
standalone `<<<<<<<` also flags. This matters because a conflicted file
otherwise surfaces as an opaque TOML syntax error deep inside a multiline
string; instead the user gets exact line numbers and section names, with a
pointer to `huginn doctor`. Prose dividers (`================`) are never
flagged.

**Task IDs** are monotonic `tsk-01, tsk-02, …` (max existing suffix + 1,
*including archived tasks*, so IDs are never reused). Everywhere a task is
referenced, the numeric shorthand works too: `done 1`, `done 01`,
`done tsk-1` all resolve to `tsk-01`.

### 4.2 `__tasks__/index.db` — SQLite cache (ignored, disposable)

Registered in `.git/info/exclude` (handled for both `.git` directories and
worktree `gitdir:` files). Pragmas: `journal_mode=WAL`,
`synchronous=NORMAL`, `foreign_keys=ON`.

| Table | Contents |
|---|---|
| `meta` | `schema_version`, `last_scan_ts`, `manifest_mtime`, `manifest_hash` (SHA-256 fingerprint), `project_name`, `handoff_json`, `activity_last_seen` |
| `files` | rel path, size, `mtime_ns`, `is_dir`, `git_status`, `has_note`, `task_count` (sidebar badges) |
| `tasks_index` | mirror of tasks: title/status/device/file/tags JSON, `runnable_here` flag, `updated_at` (added by migration for elapsed-time hints) |
| `device_cache` | single-row hardware probe cache (hostname/OS/arch/RAM/GPU/headless/matched alias/probed_at) so hot commands skip re-probing |

Deleting `__tasks__/` entirely is always safe: the next `init`, mutation,
or `doctor --fix` rebuilds it.

### 4.3 `.tasks.assets/` — versioned media (tracked)

Clipboard images and diagrams referenced from `[doc]`/notes as
`![alt](.tasks.assets/<name>)`. Filenames are
`YYYYMMDD-<sha256[:8]>.<ext>` — deterministic, collision-resistant across
machines. The server only serves files whose resolved path stays strictly
inside `WorkspacePaths.assets_dir`.

### 4.4 WorkspacePaths — one resolver for both storage modes

Every subsystem resolves paths through `WorkspacePaths`
(`core/config.py`) and never hardcodes `<root>/.tasks`:

| | working-tree (default) | shadow |
|---|---|---|
| `manifest_path` | `<root>/.tasks` | `<root>/__tasks__/shadow/.tasks` |
| `assets_dir` | `<root>/.tasks.assets/` | `<root>/__tasks__/shadow/.tasks.assets/` |
| `cache_dir` / `db_path` | `<root>/__tasks__/`, `…/index.db` | same |

Repo root is discovered by walking up to a `.git` entry (directory or
worktree file); `--repo` overrides. Storage mode auto-detects from an
existing shadow/working-tree manifest.

## 5. Core engine

### 5.1 Manifest engine (`core/manifest.py`)

- **Round-trip editing**: mutations operate on the tomlkit document tree,
  so comments/formatting outside the edited node are preserved byte-for-byte.
- **Validation before write**: project name present, unique task IDs,
  non-empty titles, status/priority enums, ISO due dates, POSIX note paths
  (absolute or `..`-escaping paths rejected).
- **First-task AoT gotcha**: an empty `[[tasks]]` array serializes as
  `tasks = []`, which reparses absorbed into the preceding table. Creation
  therefore omits the empty AoT, and the first `add_task` inserts a real AoT
  into the tomlkit container body at the canonical position (via
  `Container._insert_at` so the container's key→index map stays consistent).
- **Undo journal**: every CLI mutation first snapshots the pre-change
  manifest text to `__tasks__/undo.json`; `huginn undo` restores it
  atomically and clears the journal. The journal is local-only, never synced.
- **Archive**: `archive` moves done tasks into a trailing `[archive]` AoT;
  their IDs stay reserved forever.

### 5.2 Hardware profiler & predicates (`hardware/`, `core/predicates.py`)

Probe signals: OS/arch (`platform`), hostname, RAM (lazy `psutil`, `sysconf`
fallback), headless/SSH detection (`SSH_CONNECTION`/`SSH_TTY`; on Linux,
no `DISPLAY`/`WAYLAND_DISPLAY` and not WSL), and GPU via short-timeout
(500 ms) subprocess parsers — `nvidia-smi` CSV (MiB→GiB), `rocm-smi` JSON
(VRAM bytes→GiB), Apple Silicon `sysctl` brand string. Missing/failing
tools degrade silently to “no GPU”.

Device matching: exact hostname (case-insensitive, `.local` stripped),
then prefix match against `[devices.*].hostname`; `--device` /
`HUGINN_DEVICE` override everything.

Predicate grammar (space/comma = AND):

| Predicate | Meaning |
|---|---|
| `@any` | always true |
| `@gpu` / `@no-gpu` | discrete GPU with VRAM ≥ 4 GiB, **or** the matched device's capabilities explicitly list `@gpu` (e.g. Apple Silicon). Integrated/low-VRAM GPUs are `@no-gpu` — this disambiguation stops heavy GPU tasks routing to ultrabooks |
| `@linux` `@macos` `@windows` | OS match |
| `@headless` `@gui` | display presence |
| `@ram>=32g`, `@ram<=16g`, `@vram>=8g`, `@vram<=4g` | resource comparisons (`g`/`gb`, case-insensitive); `@vram>=` also honors an explicit capability token |
| `@<alias>` | matched device alias, or a capability declared by the matched device |

Malformed resource predicates (`@ram>32g`) raise a clean error rather than
silently mismatching.

### 5.3 Incremental scanner (`storage/scanner.py`)

Loads `.gitignore` once via `pathspec` (gitignore factory, gitwildmatch
fallback), prunes `.git/` and `__tasks__/` *before* descending, then diffs
`(size, mtime_ns)` plus note/task badges against the `files` table in a
single transaction. Two refresh granularities exist:

- **full scan** (`refresh_index`) — `init`, `doctor --fix`, watcher events;
- **tasks-only refresh** — after CLI mutations: rebuilds the task mirror
  and recomputes badges (reset-all-then-set, so cleared notes/moved tasks
  lose stale badges immediately) without walking the tree.

## 6. CLI dispatch, fast path, and aliases

Console scripts `huginn` and `hug` both point at
`huginn.cli.fastmain:main`:

```
argv ─▶ fastmain._try_fast()
          ├─ --version anywhere before the command ─▶ print, exit
          ├─ `status` with warm SQLite fingerprint ─▶ render directly
          │     (no Typer import; branch from .git/HEAD, git only if detached)
          └─ anything else / any miss ─▶ huginn.cli.app:main (full Typer app)
```

The fast path is deliberately conservative: field filters
(`--mine/--unassigned/--overdue`), stale fingerprints, uninitialized repos,
and unknown argument shapes all delegate, and its brief/full/JSON output is
byte-identical to the Typer command (parity is test-covered). This took
warm `status --brief` from ~170 ms to ~53 ms median in the `hug` env.

The Typer app (`cli/app.py`) registers canonical commands plus built-in
aliases (`st`, `ls`, `new`, `fin`, `did`). `main()` additionally expands
*user* aliases from the global config before Typer sees argv (finding the
command token after global options, cycle-safe). Global flags
`--repo/--device/--json` are parsed by the root callback; the device
default falls back to the global config. Interactive prompting (add/start/
done without arguments) only happens on a TTY/stdin and never with `--json`.

## 7. Git subsystem

### 7.1 Wrapper (`git/repo.py`)

Short-timeout `git -C <root>` subprocess calls that never raise: branch
(including unborn-branch via `symbolic-ref`), dirty files (`status
--porcelain`, rename-aware), add/commit/push/pull/checkout, remote and
upstream probes.

### 7.2 Handoff / resume / sync (`git/handoff.py`, shared by CLI + server)

**Handoff** (`handoff --to <device> [-m …] [--no-push] [--include-dirty]`):
validate the target device exists → capture branch (+ dirty list) into
`[handoff]` → save → `git add .tasks .tasks.assets` → commit
`huginn: handoff to <device>` → push (with `-u` fallback) → refresh index.
Every failure is a clean one-line error.

**Resume** (`resume [--no-pull] [--no-checkout]`): refuse on a dirty tree →
`pull --rebase` → check out the handoff branch (again refusing if dirty) →
rebuild the index → print the handoff summary and next runnable tasks.

**Sync**: dirty-guard → `pull --rebase` → push → refresh.

### 7.3 Shadow Ref engine (`git/shadow.py`)

Commits the materialized files in `__tasks__/shadow/` to
`refs/huginn/main` using pure plumbing with a temporary index
(`GIT_INDEX_FILE`): `read-tree --empty` → `hash-object -w` per file →
`update-index --cacheinfo` → `write-tree` → `commit-tree` (parent-aware,
tree-compare skips no-op commits) → `update-ref`. HEAD, the real index, and
the working tree are never touched. Fetching lands in
`refs/huginn/remote/main`; fast-forwards materialize the remote tree.
Before any fast-forward, uncommitted shadow edits are first committed to
the local ref, so local work can never be silently overwritten — instead,
true divergence is detected and handed to the merge driver (§7.5).

### 7.4 Hooks (`git/hooks.py`)

`hook install` writes a fenced block between `# >>> huginn >>>` /
`# <<< huginn <<<` markers into `.git/hooks/post-checkout` (running
`huginn status --brief || true`), preserving any user content around it and
setting the executable bit; reinstall is a no-op, uninstall removes only
the block (deleting the file if nothing else remains).

### 7.5 Structured merge driver (`git/merge_driver.py`)

`merge-driver --install` writes `.tasks merge=huginn` to `.gitattributes`
and `merge.huginn.driver = huginn merge-driver %O %A %B` to git config.
The driver merges ancestor/current/other **structurally**: tasks by stable
ID with field-level three-way rules (tags union when both sides changed),
comments union append-only, subtasks union by title with three-way done
state, notes/scratchpads/doc/project/devices (capability union)/handoff by
three-way rules. The classic ID collision — two clones independently
minting `tsk-05` for different tasks — is resolved by preserving the other
side's task under a fresh local ID rather than manufacturing a conflict.
Genuinely ambiguous same-field edits are reported per-field (current side
kept in the output) with a non-zero exit; `huginn doctor` then pinpoints
them. The same engine auto-merges diverged shadow refs (§7.3).

### 7.6 Collaboration primitives (`cli/commands/collab.py`)

- **assign/claim/release** — ownership is the `assignee` field, distinct
  from the `device` *predicate* (where a task can run vs who owns it).
  `claim` sets assignee = this device + `in_progress`, warning (not
  blocking) when another device held it: soft presence, merge-friendly.
- **comments** — append-only `[[tasks.comments]]` (author device, text,
  timestamp); concurrent comments from two clones merge without conflict.
- **activity** — `.tasks` history from `git log` (or the shadow ref's
  history), with a local `activity_last_seen` marker for “since you last
  synced” views.
- **mentions** — `@<your-alias>` lines in doc/notes/comments surface in
  `status` (full-parse path; the SQLite fast view carries no doc text).
- **report** — standup summary grouped by assignee + recent `.tasks`
  commits (`--week`/`--since`).

## 8. Web Studio backend (`server/`)

`create_app(paths)` builds a FastAPI app bound to loopback by `huginn ui`:

```
huginn ui ─▶ find free port (7474 preferred) ─▶ uvicorn on 127.0.0.1
          └─ SSH/headless ─▶ huginn tui instead
```

**Security middleware** (every request): Host must be loopback/`testserver`;
mutating methods require `X-Huginn-Request: 1` and, if an `Origin` header
is present, it must match the Host. External sites cannot set custom
headers without a CORS preflight, which the app never approves — that is
the CSRF defense. Assets are served only through traversal-safe resolution.

**Endpoints** (all mutations persist through the same manifest service +
tasks-only index refresh, and record a content hash for the loop guard):

```
GET  /api/state                  full snapshot (project, git, hardware,
                                 handoff, devices, tasks, files, doc)
POST /api/init                   onboarding apply (create/update, scan, cache)
GET  /api/tasks?scope=&tag=      list        POST   /api/tasks        create
PATCH /api/tasks/{id}            update      DELETE /api/tasks/{id}   remove
GET  /api/files                  tree + badges + git dirty overlay
GET/PUT /api/files/note          per-file note read/write
GET/PUT /api/doc                 master document
GET  /api/scratchpads            tabs   PUT /api/scratchpads/{tab}   upsert
DELETE /api/scratchpads/{tab}    (shared is protected)
POST /api/assets                 multipart upload -> .tasks.assets/<hashname>
GET  /api/assets/{filename}      safe static serving
POST /api/handoff                shared handoff service (push opt-in from web)
GET  /api/events                 SSE stream
GET  /                         built React index (or an API-only message)
```

Unsaved/missing manifest → `state.initialized=false`, which the frontend
turns into the onboarding wizard. Conflicts map to 409, validation to 422,
unknown tasks/devices to 404.

## 9. Live sync: watcher + SSE (`server/watcher.py`, `server/sse.py`)

```
external edit ─▶ watchfiles (repo tree, .git ignored except HEAD,
                 __tasks__ ignored except shadow manifest)
              ─▶ 150ms debounce ─▶ classify changes
              ─▶ self-write? (SHA-256 matches API's recorded write
                 within 500ms) ─▶ suppress
              ─▶ re-index (full scan) ─▶ broadcast manifest_updated /
                 files_updated / git_updated ─▶ UI reloads state+tasks
```

The broadcaster uses bounded per-client queues (slow clients drop events
rather than blocking the watcher) and 15 s heartbeats. API-originated
writes record their hash in `HuginnState` at persist time — that single
record is the entire write-loop guard.

## 10. Frontend (`frontend/` → `web/static/`)

Vite + React 19 + TypeScript, built with `npm run build`
(`tsc --noEmit && vite build`) into `src/huginn/web/static/` and shipped
inside the wheel (711 KB JS / 226 KB gzipped, no runtime Node). Dev mode:
`npm run dev` proxies `/api` to a locally running `huginn ui` on :7474.

- `App.tsx` — header (project/branch/hardware pill/handoff banner), scope
  toggle, file sidebar with badges, Tasks pane (kanban drag-and-drop +
  list view), scratchpad tabs, 320px inspector, wizard modal, ⌘K palette,
  `n`/`d`/`1`/`2`/`3` shortcuts, SSE-driven reloads.
- `DocEditor.tsx` — TipTap editor: toolbar, slash menu (`/h1`, `/h2`,
  `/checklist`, `/list`, `/code`, `/callout`), and clipboard image paste
  (upload → insert served image). Markdown↔HTML via `marked`/`turndown`
  with a GitHub task-list rule; SSE updates replace content only when not
  focused and not equal to what we last saved.
- `api.ts` — typed client carrying the CSRF header on mutations.

## 11. TUI (`tui/app.py`)

Textual 3-pane dashboard (header / files / tasks+detail) over the same
core: `j/k` navigation, `Space` cycles task status (persisted
immediately), `a` focuses the add-task input, `/` searches, `f` toggles
this-device/all, `Tab` switches panes, `q` quits. This is also the
automatic fallback when `huginn ui` detects SSH/headless.

## 12. Lifecycle extras

- **Subtasks** — `[[tasks.subtasks]]` checklists; `subtask add|done|list`.
- **Recurrence** — `--every day|week|month`; completing a task respawns
  the next instance (subtasks reset, due advanced with month-end
  clamping, linked via `recurrence_of`).
- **Templates** — `--template bug|feature|research` prefills tags,
  priority, and starter subtasks.
- **Backup/restore** — snapshots of `.tasks` + `.tasks.assets/` (with
  SHA-256 meta) under `__tasks__/backups/<timestamp>/`.
- **Global config** — `~/.config/huginn/config.toml` (XDG; `%APPDATA%` on
  Windows): default device, editor, user verb aliases. Precedence:
  CLI flag > env (`HUGINN_DEVICE`) > repo detection > global config >
  defaults. Project data never lives here.
- **`gh` bridge (optional, non-core)** — `huginn gh sync` mirrors open
  tasks to GitHub Issues via the `gh` CLI (dedupe by `[tsk-NN]` title
  search, `--dry-run` prints commands). Absent `gh` → clean skip, exit 0.
  The offline core never depends on it.

## 13. End-to-end flows

**`huginn add "x"`** — fastmain delegates (not status) → Typer parses →
manifest loads (conflict pre-scan) → journal snapshot written → task
appended to the tomlkit doc → atomic save → tasks-only index refresh
(tasks mirror + badges) → if the studio is running, the watcher sees the
hash change, suppresses nothing (it is not an API write), re-indexes, and
broadcasts `manifest_updated`; the UI reloads.

**Handoff, laptop → workstation** — laptop: `handoff --to workstation`
commits `.tasks` with the `[handoff]` section and pushes. Workstation:
`resume` pulls (`--rebase`), checks out the handoff branch if safe,
rebuilds the index, and prints the summary plus next runnable tasks for
*that* machine's predicates.

**External edit while the studio is open** — editor saves `.tasks` →
watcher debounces 150 ms → hash differs from the self-write record →
full re-index → SSE `manifest_updated` → React reloads state/tasks.
Editing in the studio writes through `/api/tasks`, whose persist records
the new hash, so the watcher suppresses the echo.

## 14. Performance (measured, hug env, warm cache)

| Operation | Median | Notes |
|---|---|---|
| `huginn status --brief` (fast path) | **53 ms** | target <50 ms — within noise (min 51 ms) |
| `huginn status --brief` (Typer path) | ~172 ms | Typer import + lazy pydantic import dominate |
| `huginn --version` (fast path) | 22 ms | |
| Incremental scan, 10,100 files | 38.4 ms | target <150 ms |
| Bare interpreter | 9 ms | floor for any Python CLI |

Cold-start hygiene: heavy imports (FastAPI/Uvicorn/Textual/watchfiles) are
function-local; `pathspec` loads inside the scanner call; `psutil` inside
the RAM probe; `tomlkit` inside manifest loading. A packaging test spawns
a fresh interpreter and asserts none of the heavy modules appear in
`sys.modules` after importing the CLI app.

## 15. Error handling philosophy

User-facing failures are one-line `error: …` messages with exit code 1 —
never tracebacks (invalid paths, unknown tasks, conflicted manifests,
dirty-tree guards, push failures). `huginn doctor` is the diagnostic
surface: conflict markers with line/section, schema validity, storage-mode
consistency (including shadow ref presence), `.git/info/exclude`
registration, and SQLite integrity — `--fix` repairs the exclude entry and
rebuilds the index. Index refresh failures never fail a mutation: the
manifest is authoritative, the cache is rebuildable.

## 16. Testing & CI

108 tests across four suites: `tests/unit` (manifest round-trip/conflicts,
predicates matrix, hardware parsers with mocked runners, storage,
packaging cold-start), `tests/integration` (temp-git-repo lifecycles,
two-clone handoff, shadow sync/divergence, collaboration, hooks,
merge driver, backup/config, gh bridge, fast-status parity + latency,
real `ui` subprocess over HTTP), `tests/server` (REST API, security
guards, watcher/SSE units, static bundle serving), `tests/tui` (Textual
pilot: render, Space-toggle persisted to disk, add via keyboard).
CI (`.github/workflows/ci.yml`) runs ruff + mypy + pytest on
Linux/macOS/Windows × Python 3.11–3.13.

```bash
conda activate hug
python -m pytest -q
python -m ruff check src tests
python -m mypy src tests
cd frontend && npm install && npm run build   # rebuild the studio bundle
```

## 17. Known limitations & roadmap

- **Latency**: remaining commands (`add`, `done`, …) still pay the Typer
  import (~170 ms); Phase 5.5 audits whether fast paths are warranted
  there. The <50 ms target is met only within noise by `status`.
- **Frontend size**: the React+TipTap bundle is ~713 KB (226 KB gzipped);
  code-splitting the editor is a possible optimization.
- **Shadow divergence**: auto-merged when the structured driver can;
  same-field conflicts surface as a clean error listing the fields —
  resolution is manual (or via a normal git merge in working-tree mode).
- **Mentions** are computed on the full-parse status path only (the
  SQLite fast view carries no doc/note text).
- **CI live runs**: the matrix is defined; first confirmation happens on
  the next push to GitHub.
- **gh bridge** is one-way mirror with title-based dedupe; labels must
  exist in the target repo or creation will fail per-task (reported, not
  fatal).

Roadmap detail lives in `docs/PLAN.txt` (Milestones 1–5); the
implementation record, commit by commit, in `docs/REPORT.txt`.
