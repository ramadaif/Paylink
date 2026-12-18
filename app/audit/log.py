import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class AuditRecord:
    id: int
    at: datetime  # when
    actor: str  # who
    action: str  # what
    reason: str  # why
    details: dict = field(default_factory=dict)


class AuditLog:
    """Append-only: مفيش update ولا delete."""

    def __init__(self, clock: Callable[[], datetime] = datetime.now):
        self._records: list[AuditRecord] = []
        self._clock = clock
        self._lock = threading.Lock()

    def record(self, actor: str, action: str, reason: str, **details) -> AuditRecord:
        with self._lock:
            rec = AuditRecord(
                len(self._records) + 1, self._clock(), actor, action, reason, details
            )
            self._records.append(rec)
            return rec

    def records(self, action: str | None = None) -> list[AuditRecord]:
        with self._lock:
            return [r for r in self._records if action is None or r.action == action]