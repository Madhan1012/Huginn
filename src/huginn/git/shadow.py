"""Shadow Ref plumbing engine (refs/huginn/main) - implemented in 3.2.

This stub keeps imports working between the 3.1 and 3.2 commits.
"""

from __future__ import annotations

from huginn.core.config import WorkspacePaths
from huginn.git.handoff import HandoffError


def _not_yet() -> None:
    raise HandoffError("shadow ref engine lands in the next commit (Milestone 3.2)")


def shadow_handoff(paths: WorkspacePaths, **kw) -> dict:
    _not_yet()
    raise AssertionError  # unreachable


def shadow_resume(paths: WorkspacePaths, **kw) -> dict:
    _not_yet()
    raise AssertionError  # unreachable


def shadow_sync(paths: WorkspacePaths, **kw) -> dict:
    _not_yet()
    raise AssertionError  # unreachable
