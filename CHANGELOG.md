# Changelog

All notable changes to Huginn are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-12

First public release: the complete Phases 1–5 surface.

### Added

- **Core engine & CLI** — deterministic `.tasks` TOML manifest (tomlkit
  round-trip, comments preserved, atomic writes), `WorkspacePaths` dual
  storage modes, conflict-marker pre-scan with `doctor` diagnostics,
  monotonic task IDs with numeric shorthand (`done 1`), undo journal.
- **Hardware-aware routing** — host profiler (OS/RAM/GPU/headless/SSH) and
  predicate evaluator (`@gpu`, `@ram>=32g`, `@vram>=8g`, `@<alias>`, …)
  with the discrete-GPU ≥4 GiB disambiguation rule.
- **SQLite index & scanner** — WAL cache with device/task mirrors,
  `.gitignore`-aware incremental scan (10k files ≈ 38 ms), idempotent
  `.git/info/exclude` registration, content-hash asset management.
- **CLI completeness** — `init/add/start/done/list/edit/delete/archive/
  subtask/search/undo/open/share/export/import/note/scratch/doctor`,
  priorities/due dates/assignees with filters, templates, recurrence.
- **Web Studio** — FastAPI loopback API (tasks/files/doc/scratchpads/
  assets/handoff) with Host/Origin/CSRF guards, watchfiles + SSE live
  sync with self-write loop suppression, and a React + TipTap frontend
  (kanban drag-and-drop, slash commands, image paste, wizard, ⌘K
  palette, inspector) bundled into the wheel — no Node runtime needed.
- **TUI** — Textual 3-pane dashboard with Vim keys; automatic fallback
  from `huginn ui` on SSH/headless.
- **Handoff & shadow mode** — `handoff/resume/sync` (tested across two
  clones + bare origin) and a `refs/huginn/main` plumbing engine that
  keeps shared branches' `git status` clean.
- **Collaboration** — assign/claim/release, append-only per-task comments,
  activity history, @mentions, standup reports, post-checkout hook, and a
  structured `.tasks` merge driver (union merges, ID-collision remapping).
- **Lifecycle & config** — subtasks, recurring tasks, `backup`/`restore`,
  XDG global config with user aliases, optional off-by-default `gh` bridge.
- **Short-command UX** — `hug` binary, verb aliases (`st/ls/new/fin/did`),
  user aliases, interactive prompts, shell completion.
- **Performance fast paths** — Typer-free `status/add/start/done/list/
  edit/delete/note/scratch/undo/share/search` handlers (≈53–76 ms warm
  vs ≈180 ms via Typer) with byte-identical output and safe delegation.
- **CI** — GitHub Actions matrix, Linux/macOS/Windows × Python
  3.11–3.13, green (9/9 jobs).

### Known limitations

- Warm `status` ≈53 ms median vs the aspirational <50 ms target.
- Remaining commands (doctor, handoff, config, prompts) use the Typer path.
- Shadow same-field conflicts surface as a clean field list for manual
  resolution.

[Unreleased]: https://github.com/Madhan1012/Huginn/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Madhan1012/Huginn/releases/tag/v0.1.0
