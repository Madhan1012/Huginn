"""Pre-parse Git conflict-marker detection (PLAN §4.1, Risk 2).

Scans raw text *before* TOML parsing so a conflicted manifest yields a clear
diagnostic (exact lines + affected section) instead of a raw TOML error.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MARKERS = ("<<<<<<<", "=======", ">>>>>>>")


@dataclass(frozen=True)
class ConflictDiagnostic:
    line_no: int
    marker: str
    section: str = ""

    def describe(self) -> str:
        where = f" in section [{self.section}]" if self.section else ""
        return f"line {self.line_no}: {self.marker!r}{where}"


class ManifestConflictError(Exception):
    def __init__(self, diagnostics: list[ConflictDiagnostic], path: Path | None = None):
        self.diagnostics = diagnostics
        self.path = path
        lines = ", ".join(d.describe() for d in diagnostics)
        location = f" in {path}" if path else ""
        super().__init__(
            f"Git conflict markers found{location}: {lines}. "
            "Resolve the merge conflict in .tasks (see `huginn doctor`) "
            "before it can be parsed."
        )


def _marker_kind(line: str) -> str | None:
    """Classify a line as open/sep/close using git's exact marker format.

    Git writes exactly 7 marker chars: `<<<<<<< [label]`, a bare `=======`
    line, and `>>>>>>> [label]`. Prose dividers such as `================`
    (8+ '=') or `========` therefore never classify, and a bare `=======`
    is only treated as a separator inside an open conflict block (see
    scan_text), so dividers in [doc]/[scratchpads] content stay harmless.
    """
    stripped = line.strip()
    if stripped == "=======":
        return "sep"
    for prefix, kind in (("<<<<<<<", "open"), (">>>>>>>", "close")):
        if stripped.startswith(prefix) and (
            len(stripped) == 7 or stripped[7] == " "
        ):
            return kind
    return None


def _is_marker(line: str) -> str | None:
    kind = _marker_kind(line)
    return {"open": "<<<<<<<", "sep": "=======", "close": ">>>>>>>"}[kind] if kind else None


def scan_text(text: str) -> list[ConflictDiagnostic]:
    diagnostics: list[ConflictDiagnostic] = []
    section = ""
    in_conflict = False
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and " " not in stripped:
            section = stripped.strip("[]")
            continue
        kind = _marker_kind(line)
        if kind is None:
            continue
        if kind == "sep" and not in_conflict:
            continue  # divider in prose, not a conflict separator
        marker = _is_marker(line)
        assert marker is not None
        diagnostics.append(ConflictDiagnostic(lineno, marker, section))
        if kind == "open":
            in_conflict = True
        elif kind == "close":
            in_conflict = False
    return diagnostics


def scan_file(path: Path) -> list[ConflictDiagnostic]:
    return scan_text(Path(path).read_text(encoding="utf-8", errors="replace"))
