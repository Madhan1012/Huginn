# Huginn

[![CI](https://github.com/Madhan1012/Huginn/actions/workflows/ci.yml/badge.svg)](https://github.com/Madhan1012/Huginn/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Version](https://img.shields.io/badge/version-0.1.0-informational.svg)](#)

**Git-native, local-first project studio for developers and researchers working across heterogeneous machines — laptops, GPU workstations, and headless SSH servers.**

Drawing inspiration from `.gitignore` and `.editorconfig`, Huginn stores all durable project state in a transparent, merge-friendly plain-text manifest — **`.tasks`** — plus a versioned media folder (`.tasks.assets/`). Machine-local indexing lives in an auto-ignored SQLite cache (`__tasks__/index.db`). No SaaS, no accounts, no server: your project knowledge syncs with ordinary `git push`/`pull`, and every command works fully offline.

## Features

- **Core CLI** — `init`, `add`, `start`, `done`, `edit`, `delete`, `archive`, `subtask`, `search`, `undo`, `share/export/import`, `note`, `scratch`, `status`, `doctor` — with `gh`-style brevity: short binary (`hug`), verb aliases (`st`, `ls`, `new`, `fin`), numeric task refs (`done 1`), and user-defined aliases.
- **Hardware-aware routing** — tasks carry device predicates (`@gpu`, `@ram>=32g`, `@workstation`, `@headless`, …) evaluated against a probed profile (OS, RAM, discrete-GPU VRAM, SSH/headless), so a laptop and a workstation each see the work they can actually run.
- **Web Studio (GUI)** — `huginn ui` serves a local React + TipTap studio on `127.0.0.1`: kanban board with drag-and-drop, rich document editor with slash commands and clipboard-image paste, multi-tab scratchpads, file sidebar with note/task badges, inspector panel, onboarding wizard, command palette (⌘K), and live bi-directional sync over SSE (edit `.tasks` in VS Code → the studio updates instantly, and vice-versa).
- **Terminal dashboard (TUI)** — `huginn tui`: a 3-pane Textual interface with Vim keys (`j/k`, `Space`, `a`, `f`, `/`, `q`), designed for SSH/headless work; the studio falls back to it automatically.
- **Multi-device handoff** — `huginn handoff --to <device>` captures branch, dirty files, and scratchpad state into the manifest and pushes; `huginn resume` on the other machine pulls, safely checks out the branch, and shows your next tasks. `huginn sync` for quick pull/push.
- **Two storage modes** — standard working-tree (`.tasks` in the repo, the default) or **shadow mode**: `.tasks` lives on the invisible `refs/huginn/main` git ref via plumbing commands, leaving `git status` completely clean on shared branches.
- **Collaboration primitives** — assign/claim/release tasks, append-only per-task comments, activity history, @mentions in status, standup `report`, and a structured `.tasks` **merge driver** that auto-merges concurrent edits instead of textual conflicts.
- **Lifecycle extras** — subtasks, recurring tasks, priority/due dates, templates, `backup`/`restore` snapshots, post-checkout git hook, global XDG config with user aliases, and an optional, off-by-default `gh` bridge to GitHub Issues.
- **Deterministic by design** — TOML round-trip serialization preserves your comments and formatting across CLI edits (minimal diffs, merge-friendly), with pre-parse conflict-marker detection and `huginn doctor` diagnostics.

## Quick start

Requires Python 3.11+. No Node.js needed at runtime (the studio bundle ships inside the Python package).

```bash
# Install (pick one)
pip install huginn                    # once published
pipx install huginn                   # isolated app install
uv tool install huginn                # ditto
pip install -e ".[server,tui]"        # from a clone, incl. Web Studio + TUI extras
```

Development in this repo uses a conda env named `hug`:

```bash
conda activate hug
pip install -r requirements.txt       # pinned runtime + dev deps from uv.lock
pip install -e ".[server,tui]"        # editable install + `huginn`/`hug` commands
```

Try it in any git repo:

```bash
git init demo && cd demo
huginn init --no-ui
huginn add "train model" --device @gpu --tag ml --file train.py
huginn start 1
huginn status --brief
huginn done 1
huginn ui                             # Web Studio in your browser (Ctrl+C to stop)
huginn tui                            # or the terminal dashboard
```

```
$ huginn status --brief
huginn: demo @ main
device: workstation - WS-01 - linux (64GB RAM, gui)
tasks (this device): 0 todo, 1 in progress, 0 done
next: tsk-01 train model
```

## Usage

Global flags (before the subcommand): `--repo <path>`, `--device <alias>`, `--json`, `--version`.

| Area | Commands |
|---|---|
| Everyday | `add`, `start`, `done`, `list`, `status [--all\|--brief\|--mine\|--overdue]`, `edit`, `delete`, `archive`, `search`, `undo`, `note`, `scratch` |
| Studio / TUI | `ui [--port <n>] [--no-open]`, `tui`, `open [studio\|tasks\|assets\|doc]` |
| Handoff | `handoff --to <device> [-m <summary>] [--no-push] [--include-dirty]`, `resume`, `sync`, `hook install\|uninstall` |
| Collaboration | `assign`, `claim`, `release`, `comment`, `comments`, `activity`, `report` |
| Lifecycle | `subtask add\|done\|list`, recurring `--every day\|week\|month`, templates `--template bug\|feature\|research` |
| Data | `share`, `export [--format json\|csv\|md]`, `import <file>`, `backup`, `restore` |
| Config | `config list\|get\|set\|alias`, `merge-driver [--install]`, `doctor [--fix]`, optional `gh sync` |

Short forms: `hug` binary, `st`/`ls`/`new`/`fin`/`did` aliases, numeric refs (`done 1`). Run `huginn <command> --help` for any command's arguments.

## How it works

```
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│  CLI (Typer) │  │ Web Studio   │  │  TUI         │
│  hug/st/ls…  │  │ React+TipTap │  │  (Textual)   │
└──────┬───────┘  └──────┬───────┘  └──────┬───────┘
       └──────────────┬──┴─────────────────┘
              Huginn Core Engine
   manifest (tomlkit) · hardware predicates · scanner · git
        │                    │                    │
   .tasks (tracked)    __tasks__/index.db    .tasks.assets/
                       (ignored SQLite)       (tracked media)
```

All durable state is the plain-text `.tasks` TOML manifest; the SQLite index is a disposable, auto-ignored cache; in shadow mode both live on `refs/huginn/main` instead. Deep dive: **[WORKING.md](WORKING.md)** — architecture, storage formats, data flows, security model, and performance notes.

## Development

```bash
conda activate hug
python -m pytest -q                    # 108 tests (unit + integration + server + tui)
python -m ruff check src tests         # lint
python -m mypy src tests               # typecheck
make-checks() { python -m pytest -q && python -m ruff check src tests && python -m mypy src tests; }
```

Frontend (build-time only, excluded from the wheel's Python sources):

```bash
cd frontend
npm install
npm run build        # tsc --noEmit + vite build -> src/huginn/web/static/
npm run dev          # vite dev server, proxies /api to http://127.0.0.1:7474
```

CI (`.github/workflows/ci.yml`) runs lint, typecheck, and the full suite on Linux/macOS/Windows × Python 3.11–3.13.

Project layout: `src/huginn/{cli,core,hardware,storage,git,server,tui,web}`, `frontend/` (React source), `tests/`. See [WORKING.md](WORKING.md#3-repository--package-layout) for the full map.

## Status & roadmap

Implemented: Phases 1–4 (core engine & CLI, Web Studio backend + React frontend, handoff/shadow-ref/TUI/hooks, collaboration/lifecycle/merge-driver/config/gh-bridge) and Phase 5.1–5.3 (studio polish, CLI latency fast path, React rewrite).

Known gaps, tracked honestly:

- Warm `status` ≈ 53 ms median (fast path) vs the aspirational <50 ms target — within noise, improved from ~180 ms via Typer.
- The CI matrix is defined but its first live run happens on the next push.
- Further startup work for `add`/`done` (Phase 5.5 in `docs/PLAN.txt`).

See `docs/PLAN.txt` for the full plan and `docs/REPORT.txt` for the per-commit implementation record.

## Contributing

Issues and pull requests are welcome. Please run `pytest`, `ruff check`, and `mypy` before submitting, and add tests for new behavior. Huginn is local-first by design: new features should keep working fully offline, preserve the deterministic `.tasks` format, and lazy-import heavy subsystems (server/TUI) so core CLI startup stays fast.

## License

[MIT](LICENSE) © 2026 Madhan Kumar
