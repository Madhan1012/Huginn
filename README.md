# Huginn

### Overview

- Huginn is a Git-native, local-first command-line interface (CLI) and local Web/TUI Project Studio tailored for software engineers and researchers operating across heterogeneous computing environments—such as ultra-portable laptops, high-performance GPU workstations, and headless cloud or on-premise SSH servers.

- Drawing inspiration from established developer primitives like .gitignore and .editorconfig, Huginn establishes a transparent, merge-friendly plain-text manifest named .tasks at the repository root. This declarative manifest is coupled with an auto-ignored local indexing and build cache directory (**tasks**/) and a versioned, portable media folder (.tasks.assets/).

- By embedding task tracking, hardware routing rules, per-file architectural annotations, temporary scratchpads, and rich Markdown documentation directly inside the repository, Huginn eliminates proprietary SaaS lock-in, complex third-party VPN/mesh networking requirements, and context-switching overhead, keeping project knowledge synchronized through standard Git push, pull, and merge workflows.

### Phase 1: Core Engine & CLI (implemented)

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
```

State lives in the tracked `.tasks` TOML manifest (comments preserved on
edit) and `.tasks.assets/`; the SQLite cache in `__tasks__/` is registered
in `.git/info/exclude` and never shows in `git status`. Web Studio
(Milestone 2) and handoff/shadow-ref/TUI (Milestone 3) are not part of
Phase 1. See `docs/PLAN.txt` and `docs/REPORT.txt`.
