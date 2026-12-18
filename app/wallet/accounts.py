from dataclasses import dataclass


class AccountBlocked(Exception):
    pass


@dataclass
class Account:
    id: int
    email: str
    type: str = "customer"             # customer / agent
    verification_level: str = "basic"  # basic / verified
    status: str = "active"             # active / blocked
    block_reason: str | None = None


class AccountService:
    def __init__(self):
        self._accounts: dict[int, Account] = {}
        self._next_id = 1

    def register(self, email: str, type: str = "customer") -> Account:
        acc = Account(self._next_id, email, type)
        self._accounts[acc.id] = acc
        self._next_id += 1
        return acc

    def get(self, account_id: int) -> Account:
        return self._accounts[account_id]

    def verify(self, account_id: int):
        self._accounts[account_id].verification_level = "verified"

    def block(self, account_id: int, reason: str):
        acc = self._accounts[account_id]
        acc.status = "blocked"
        acc.block_reason = reason

    def unblock(self, account_id: int):
        acc = self._accounts[account_id]
        acc.status = "active"
        acc.block_reason = None

    def assert_can_pay(self, account_id: int):
        if self._accounts[account_id].status == "blocked":
            raise AccountBlocked()