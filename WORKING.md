# How Huginn Works

How Huginn is built and how its pieces interact. For setup and usage see
[README.md](README.md); for the plan see `docs/PLAN.txt`; for the
per-commit implementation history see `docs/REPORT.txt`.

## 1. Invariants

- **Offline-first** — no command needs network or accounts; sync is Git.
- **Plain text is truth** — tracked `.tasks` TOML + `.tasks.assets/` are
  authoritative. The SQLite index is a disposable, rebuildable cache.
- **Fast cold start** — heavy subsystems (FastAPI, Textual, watchfiles,
  pathspec, psutil) are lazy-imported in their handlers; a packaging test
  asserts none load on a cold CLI import.

## 2. Architecture

```
CLI (Typer + fast path) ─┐
Web Studio (React/FastAPI) ├─▶ shared core ─▶ .tasks / __tasks__ / .tasks.assets
TUI (Textual)              ┘   manifest · scanner · git · predicates
```

One engine, three surfaces: CLI, server, and TUI all mutate state through
the same manifest/SQLite services, so they cannot disagree.

Layout: `src/huginn/{cli,core,hardware,storage,git,server,tui,web}`,
`frontend/` (React source, build-time only), `tests/{unit,integration,server,tui}`.
The pre-built studio bundle ships in `src/huginn/web/static/` inside the wheel.

## 3. Storage

### 3.1 `.tasks` manifest (tracked)

TOML written with tomlkit round-trip editing: comments/formatting survive
CLI edits, diffs stay minimal. Canonical order: `[project]`, `[handoff]`
(transient), `[devices.*]`, `[[tasks]]`, `[files.*]`, `[scratchpads]`,
`[doc]`, `[archive]`. Writes are atomic (same-dir temp + fsync +
`os.replace`), LF-only, trailing newline. Tasks carry `id` (`tsk-01`…
monotonic, never reused — archived IDs stay reserved), `title`,
`status` (`todo|in_progress|done`), `device` predicate, optional `tags`,
`file`, `assignee`, `priority`, `due`, `recurrence`, plus append-only
`[[tasks.comments]]` and `[[tasks.subtasks]]`. `[files."<path>"].note`
(POSIX paths only), `[scratchpads]`, and `[doc].content` complete the file.

Before parsing, the loader scans for git conflicts using git's exact
format — `<<<<<<< [label]`, a bare `=======` *inside* an open block,
`>>>>>>> [label]` — and reports line/section plus a `huginn doctor` hint.
Prose dividers are never flagged.

### 3.2 `__tasks__/index.db` (ignored SQLite cache)

Registered in `.git/info/exclude`. WAL mode. Tables: `meta` (schema
version, manifest mtime/SHA-256 fingerprint, project name, handoff JSON,
last-seen activity), `files` (path, size, mtime_ns, is_dir, git status,
note/task badges), `tasks_index` (task mirror with `runnable_here` and
`updated_at`; ALTER-migrated on older DBs), `device_cache` (one-row
hardware probe cache). Deleting `__tasks__/` is always safe.

### 3.3 `.tasks.assets/` and dual-mode paths

Pasted images are stored as `YYYYMMDD-<sha256[:8]>.<ext>` and served only
via traversal-safe resolution inside the assets dir. All paths resolve
through `WorkspacePaths` — working-tree mode uses `<root>/.tasks`;
shadow mode uses `<root>/__tasks__/shadow/.tasks` (same DB layout). Repo
root is found by walking up to `.git`; `--repo` overrides.

### 3.4 Scanner

`.gitignore`-aware (`pathspec`), prunes `.git/` and `__tasks__/` before
descending, and diffs `(size, mtime_ns)` + badges in one transaction.
Directory `(size, mtime)` normalize to `(0, 0)` — they are volatile and
carry no signal beyond their children (this fixed spurious Windows
"updated" rows found by CI). A single stat retry absorbs transient
Windows file locks. Mutations use a tasks-only refresh (no tree walk);
full scans run on `init`, `doctor --fix`, and watcher events.

## 4. Core engine

- **Manifest** (`core/manifest.py`): validation (unique IDs, status/
  priority enums, ISO dates, escaping-path rejection), don't emit an empty
  `tasks = []` at creation (it reparses into the preceding table) — insert
  the AoT at the canonical position on first add. Every CLI mutation first
  snapshots the prior text to `__tasks__/undo.json` (`huginn undo`).
- **Hardware** (`hardware/`): OS/arch/RAM (lazy psutil), SSH/headless
  detection, GPU via 500 ms-timeout parsers (`nvidia-smi`, `rocm-smi`,
  Apple Silicon `sysctl`); failures degrade to no-GPU. Hostname matches
  `[devices.*]` exactly (case-insensitive, `.local`-stripped) or by prefix.
- **Predicates**: `@any`, `@gpu`/`@no-gpu` (discrete GPU with VRAM ≥ 4 GiB,
  or explicit `@gpu` capability — integrated GPUs are `@no-gpu`),
  `@linux/@macos/@windows`, `@headless/@gui`, `@ram>=32g`, `@vram>=8g`
  (also honors an explicit capability token), `@<alias>`; space/comma = AND.

## 5. CLI dispatch and the fast path

Console scripts (`huginn`, `hug`) enter at `cli/fastmain.py`, which imports
no Typer. Warm-cache `status` and `--version` are served directly (branch
read from `.git/HEAD`; SQLite fast view from `core/fast_status.py`).
Phase 5.5 extended fast paths to `add/start/done/list/edit/delete/archive/
subtask/note/scratch/undo/share/search`, all sharing `core/persist.py`
(journal + save + index refresh) with the Typer commands. Any miss —
stale fingerprint, prompts, unknown shapes, pre-mutation validation
failures — delegates to the full Typer app (`cli/app.py`), whose output
the fast paths match byte-for-byte (parity-tested). Built-in aliases:
`st/ls/new/fin/did`; user aliases from global config expand in `main()`
before Typer parses argv.

## 6. Git: handoff, shadow refs, hooks, merge driver

- **Wrapper** (`git/repo.py`): short-timeout subprocess calls that never
  raise (branch incl. unborn, dirty files, add/commit/push/pull/checkout).
- **Handoff** (`git/handoff.py`, shared by CLI + server): validate target
  device → capture branch/dirty files into `[handoff]` → save →
  `git add .tasks .tasks.assets` → commit → push. **Resume** refuses a
  dirty tree, pulls `--rebase`, safely checks out the handoff branch,
  rebuilds the index. **Sync**: pull --rebase + push.
- **Shadow mode** (`git/shadow.py`): manifest/assets materialize only
  under `__tasks__/shadow/` and commit to `refs/huginn/main` with pure
  plumbing (temp index: `read-tree --empty`, `hash-object -w`,
  `update-index --cacheinfo`, `write-tree`, `commit-tree`, `update-ref`) —
  HEAD/index/`git status` untouched. Fetch uses `refs/huginn/remote/main`;
  uncommitted shadow edits are committed locally before any fast-forward
  so they can't be overwritten; divergence goes to the merge driver, and
  genuine conflicts fail clean with the field list.
- **Hooks**: `hook install` manages a marker-fenced block in
  `.git/hooks/post-checkout` (`huginn status --brief || true`), preserving
  user content; uninstall removes only the block.
- **Merge driver** (`git/merge_driver.py`): `.tasks merge=huginn` +
  `merge.huginn.driver`. Three-way structural merge by task ID
  (field-level rules, tags union), comments union append-only, subtasks
  union by title, notes/scratch/doc/project/devices/handoff three-way.
  Independent ID collisions between clones remap to a fresh ID instead of
  conflicting. Same-field edits on both sides are reported per field
  (current side kept) with exit 1.

## 7. Collaboration & lifecycle

- **assign/claim/release** — `assignee` (owner) is distinct from the
  `device` predicate (where a task runs). Claim = assignee + `in_progress`,
  warn-only on double claim (soft presence, no locking).
- **comments** — append-only `[[tasks.comments]]` (author device, text,
  timestamp) merge cleanly across clones. **activity** reads `.tasks` git
  history and stamps a local last-seen marker. **mentions** of your alias
  surface in `status`. **report** groups tasks by assignee + recent commits.
- **Lifecycle** — subtask checklists, recurrence (`--every day|week|month`,
  respawn on done with due advanced and month-end clamping), templates
  (`bug/feature/research`), elapsed-time hints in `status`.
- **Safety/config** — `backup`/`restore` snapshots under
  `__tasks__/backups/`; global config at `~/.config/huginn/config.toml`
  (XDG; default device, editor, user aliases). Precedence: flag > env >
  repo > global. Project data never lives in global config.
- **`gh` bridge (optional)** — `huginn gh sync` mirrors open tasks to
  GitHub Issues via the resolved `gh` binary (dedupe by `[tsk-NN]` title
  search, `--dry-run` prints commands). Absent `gh` → clean skip, exit 0.
  The offline core never depends on it.

## 8. Web Studio backend & live sync

`huginn ui` binds FastAPI to `127.0.0.1` only (preferred port 7474,
auto-fallback; SSH/headless → TUI). Middleware: Host allowlist, Origin
must match Host, mutations require `X-Huginn-Request: 1` (external sites
can't set custom headers without a CORS preflight we never approve).

Endpoints: `GET /api/state`, `POST /api/init`, task CRUD
(`GET/POST /api/tasks`, `PATCH/DELETE /api/tasks/{id}`), `GET /api/files`,
`GET/PUT /api/files/note`, `GET/PUT /api/doc`, scratchpad CRUD,
`POST /api/assets` + `GET /api/assets/{name}` (traversal-safe),
`POST /api/handoff`, `GET /api/events` (SSE), `GET /` (React index).
Errors: 409 conflicts, 422 validation, 404 unknown task/device.

Live sync: watchfiles (150 ms debounce; `.git` ignored except `HEAD`,
`__tasks__` ignored except the shadow manifest) → classify →
self-write guard (content SHA-256 matches the API's recorded write within
500 ms → suppress) → full re-index → broadcast `manifest_updated` /
`files_updated` / `git_updated` over SSE. The React app reloads state and
tasks on each event.

## 9. Frontend & TUI

- **Frontend** (`frontend/`, Vite + React 19 + TypeScript + TipTap 3):
  `npm run build` typechecks and emits the bundle to
  `src/huginn/web/static/` (base `/static/`, ~713 KB JS / 226 KB gzip,
  shipped in the wheel; no runtime Node). Features parity with the API:
  header/scope toggle, file sidebar badges, kanban drag-and-drop + list
  view, add form, scratchpads, inspector (git status/note/linked tasks),
  onboarding wizard, ⌘K palette, `n/d/1/2/3` shortcuts. The TipTap doc
  editor supports a toolbar, slash menu (`/h1 /h2 /checklist /list /code
  /callout`), and clipboard image paste (upload → insert); Markdown
  round-trips via marked/turndown with a task-list rule, and SSE updates
  never clobber a focused editor. Dev: `npm run dev` proxies `/api` to
  :7474.
- **TUI** (Textual): header / file tree / tasks+detail panes; `j/k`,
  `Space` cycles status (persisted), `a` add, `/` search, `f` scope
  toggle, `Tab` panes, `q` quit.

## 10. Performance (measured, `hug` env, warm)

| Operation | Median | vs target |
|---|---|---|
| `huginn status --brief` (fast path) | 53 ms | target <50 ms — within noise |
| `huginn status` via Typer | ~170–190 ms | Typer + lazy pydantic import dominates |
| `add` fast / Typer | 73 ms / 192 ms | 2.6× |
| Incremental scan, 10,100 files | 38 ms | target <150 ms |
| Bare interpreter | 9 ms | floor |

## 11. Errors, testing, known limits

Failures are one-line `error: …` exits (no tracebacks); `huginn doctor`
checks conflict markers (line/section), schema, storage-mode/shadow-ref
consistency, exclude registration, and DB integrity (`--fix` repairs the
fixable subset). Index refresh is best-effort — the manifest is authoritative.

112 tests (`tests/unit|integration|server|tui`): manifest/predicate/parser
units, temp-git lifecycles, two-clone handoff/shadow/collaboration,
merge-driver, backup/config, gh bridge (fake `gh`), fast-path parity +
latency, real `ui` subprocess over HTTP, Textual pilot tests. CI runs
ruff + mypy + pytest on Linux/macOS/Windows × Python 3.11–3.13 — **9/9 green**.

Known limits: remaining commands (handoff, doctor, config, prompts) still
pay Typer import cost (Phase 5.5 remainder, only if warranted); mentions
compute on the full-parse status path only; shadow same-field conflicts
surface as a clean field list for manual resolution; the `gh` bridge is
one-way with title-based dedupe.
