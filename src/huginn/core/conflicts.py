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


def _is_marker(line: str) -> str | None:
    stripped = line.strip()
    for marker in MARKERS:
        if stripped.startswith(marker):
            # '=======' alone in prose is common; require the canonical
            # 7-char marker followed by end/space (git writes them so).
            rest = stripped[len(marker):]
            if marker == "=======" and rest.strip("="):
                continue
            return marker
    return None


def scan_text(text: str) -> list[ConflictDiagnostic]:
    diagnostics: list[ConflictDiagnostic] = []
    section = ""
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]") and " " not in stripped:
            section = stripped.strip("[]")
            continue
        marker = _is_marker(line)
        if marker:
            diagnostics.append(ConflictDiagnostic(lineno, marker, section))
    return diagnostics


def scan_file(path: Path) -> list[ConflictDiagnostic]:
    return scan_text(Path(path).read_text(encoding="utf-8", errors="replace"))
