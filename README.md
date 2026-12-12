# Huginn

### Overview

- Huginn is a Git-native, local-first command-line interface (CLI) and local Web/TUI Project Studio tailored for software engineers and researchers operating across heterogeneous computing environments—such as ultra-portable laptops, high-performance GPU workstations, and headless cloud or on-premise SSH servers.

- Drawing inspiration from established developer primitives like .gitignore and .editorconfig, Huginn establishes a transparent, merge-friendly plain-text manifest named .tasks at the repository root. This declarative manifest is coupled with an auto-ignored local indexing and build cache directory (**tasks**/) and a versioned, portable media folder (.tasks.assets/).

- By embedding task tracking, hardware routing rules, per-file architectural annotations, temporary scratchpads, and rich Markdown documentation directly inside the repository, Huginn eliminates proprietary SaaS lock-in, complex third-party VPN/mesh networking requirements, and context-switching overhead, keeping project knowledge synchronized through standard Git push, pull, and merge workflows.

### Phases 1–4: Core Engine, Web Studio, Handoff/TUI, Collaboration (implemented)

Core, CLI short-forms (`hug st`, `hug done 1`), Web Studio
(`huginn ui`, live SSE sync), Textual TUI (`huginn tui`), multi-device
handoff/resume/sync in working-tree and shadow-ref (`--shadow`,
`refs/huginn/main`) modes, git hooks, assign/claim/comments/activity,
subtasks/recurrence/templates, backup/restore, global config with user
aliases, structured `.tasks` merge driver, and an optional off-by-default
`huginn gh sync` bridge are all implemented. Known remaining polish:
the React/TipTap upgrade of the web UI (2.3b) and the documented
CLI-latency gap vs the aspirational <50 ms target (see REPORT.txt).

Install and run (Python 3.11+, no Node.js required):

```bash
conda activate hug                 # development environment
pip install -r requirements.txt    # pinned deps from uv.lock (runtime + dev)
pip install -e .                   # editable huginn + `huginn` CLI entry point
huginn --help
```

(With uv instead of conda: `uv sync && uv run huginn --help`.)

```bash
huginn init --no-ui                 # probe hardware, create .tasks + __tasks__/index.db
huginn add "train model" --device @gpu --tag ml --file train.py
huginn start tsk-01 && huginn done tsk-01
huginn status [--all] [--brief]     # --brief = compact summary for git hooks
huginn note train.py "entry point"
huginn scratch [--append "pytest -q"] [--edit]
huginn doctor [--fix]               # conflict markers, schema, exclude, index health
huginn --repo <path> --device <alias> --json status
huginn ui                             # local Web Studio on 127.0.0.1 (SSE live sync)
huginn tui                            # Textual terminal dashboard (SSH-friendly)
huginn handoff --to laptop -m "wip"   # commit+push a handoff; `resume` on the other machine
huginn assign 1 --to laptop && huginn claim 1 && huginn comment 1 "blocked on API"
huginn hook install                   # post-checkout status --brief
huginn backup && huginn restore latest
```

State lives in the tracked `.tasks` TOML manifest (comments preserved on
edit) and `.tasks.assets/`; the SQLite cache in `__tasks__/` is registered
in `.git/info/exclude` and never shows in `git status`.
Dev extras for the studio/TUI: `pip install -e ".[server,tui]"`.
See `docs/PLAN.txt` and `docs/REPORT.txt`.
