from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.audit.log import AuditLog


class AccountBlocked(Exception):
    pass


@dataclass
class Account:
    id: int
    email: str
    type: str = "customer"  # customer / agent
    verification_level: str = "basic"  # basic / verified
    status: str = "active"  # active / blocked
    block_reason: str | None = None
    block_until: datetime | None = None


class AccountService:
    def __init__(
        self,
        audit: AuditLog | None = None,
        clock: Callable[[], datetime] = datetime.now,
    ):
        self._accounts: dict[int, Account] = {}
        self._next_id = 1
        self.audit = audit if audit is not None else AuditLog()
        self._clock = clock

    def register(self, email: str, type: str = "customer") -> Account:
        acc = Account(self._next_id, email, type)
        self._accounts[acc.id] = acc
        self._next_id += 1
        self.audit.record("self", "ACCOUNT_REGISTERED", "new account", account_id=acc.id)
        return acc

    def get(self, account_id: int) -> Account:
        return self._accounts[account_id]

    def verify(self, account_id: int, actor: str = "system"):
        self._accounts[account_id].verification_level = "verified"
        self.audit.record(actor, "ACCOUNT_VERIFIED", "verification upgrade", account_id=account_id)

    def block(
        self,
        account_id: int,
        reason: str,
        actor: str = "system",
        *,
        duration_minutes: int | None = None,
    ):
        acc = self._accounts[account_id]
        acc.status = "blocked"
        acc.block_reason = reason
        acc.block_until = (
            self._clock() + timedelta(minutes=duration_minutes)
            if duration_minutes is not None
            else None
        )
        self.audit.record(actor, "ACCOUNT_BLOCKED", reason, account_id=account_id)

    def unblock(self, account_id: int, actor: str = "system"):
        acc = self._accounts[account_id]
        acc.status = "active"
        acc.block_reason = None
        acc.block_until = None
        self.audit.record(actor, "ACCOUNT_UNBLOCKED", "account unblocked", account_id=account_id)

    def status_of(self, account_id: int) -> str:
        """FR-19: a velocity block expires by itself."""
        acc = self._accounts[account_id]
        if (
            acc.status == "blocked"
            and acc.block_until is not None
            and self._clock() >= acc.block_until
        ):
            acc.status = "active"
            acc.block_reason = None
            acc.block_until = None
            self.audit.record(
                "system", "ACCOUNT_UNBLOCKED", "velocity block expired", account_id=account_id
            )
        return acc.status

    def assert_can_pay(self, account_id: int):
        if self.status_of(account_id) == "blocked":
            raise AccountBlocked()