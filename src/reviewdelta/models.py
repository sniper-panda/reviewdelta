"""Common representation for findings from different review engines."""

from dataclasses import dataclass
from typing import Literal

Severity = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class ReviewFinding:
    source: str
    rule_id: str
    severity: Severity
    path: str
    line_start: int
    line_end: int
    message: str
    confidence: str | None = None

    def overlaps(self, changed_lines: set[int]) -> bool:
        return any(self.line_start <= line <= self.line_end
                   for line in changed_lines)
