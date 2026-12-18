from dataclasses import dataclass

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


class AccountService:
    def __init__(self, audit: AuditLog | None = None):
        self._accounts: dict[int, Account] = {}
        self._next_id = 1
        self.audit = audit if audit is not None else AuditLog()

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

    def block(self, account_id: int, reason: str, actor: str = "system"):
        acc = self._accounts[account_id]
        acc.status = "blocked"
        acc.block_reason = reason
        self.audit.record(actor, "ACCOUNT_BLOCKED", reason, account_id=account_id)

    def unblock(self, account_id: int, actor: str = "system"):
        acc = self._accounts[account_id]
        acc.status = "active"
        acc.block_reason = None
        self.audit.record(actor, "ACCOUNT_UNBLOCKED", "account unblocked", account_id=account_id)

    def assert_can_pay(self, account_id: int):
        if self._accounts[account_id].status == "blocked":
            raise AccountBlocked()