"""An explicit, serializable outcome for journal-coordinate recovery."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LocatorRecovery:
    status: str
    work: dict[str, Any] | None = None
    candidates: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    attempts: tuple[dict[str, Any], ...] = field(default_factory=tuple)
    reason: str = ''
    relaxed: bool = False

    def as_dict(self):
        return {
            'status': self.status, 'candidates': list(self.candidates),
            'attempts': list(self.attempts), 'reason': self.reason,
            'relaxed': self.relaxed,
        }
