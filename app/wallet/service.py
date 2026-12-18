import threading
from dataclasses import dataclass
from decimal import Decimal

from app.audit.log import AuditLog

# أنواع الـ ledger entries
TOPUP = "TOPUP"
HOLD = "HOLD"
RELEASE = "RELEASE"
CAPTURE = "CAPTURE"
COMMISSION = "COMMISSION"
REFUND = "REFUND"


class InsufficientFunds(Exception):
    pass


@dataclass(frozen=True)
class LedgerEntry:
    wallet_id: int
    type: str  # TOPUP / HOLD / RELEASE / CAPTURE / COMMISSION / REFUND
    available_delta: Decimal
    held_delta: Decimal
    payment_id: str | None = None


class WalletService:
    def __init__(self, audit: AuditLog | None = None):
        self._entries: list[LedgerEntry] = []
        self._next_id = 1
        # بيخلّي (اقرأ الرصيد ثم احجز) عملية واحدة غير قابلة للتقسيم
        self._lock = threading.RLock()
        self.audit = audit if audit is not None else AuditLog()

    def create_wallet(self, account_id: int) -> int:
        wid = self._next_id
        self._next_id += 1
        return wid

    # الرصيد = مجموع الـ ledger entries، ومفيش balance بيتعدّل مباشرة
    def available(self, w: int) -> Decimal:
        return sum((e.available_delta for e in self._entries if e.wallet_id == w), Decimal("0.00"))

    def held(self, w: int) -> Decimal:
        return sum((e.held_delta for e in self._entries if e.wallet_id == w), Decimal("0.00"))

    def entries(self, w: int) -> list[LedgerEntry]:
        return [e for e in self._entries if e.wallet_id == w]

    def _add(self, entry: LedgerEntry, actor: str, reason: str):
        # كل ledger entry بتتسجل في الـ audit في نفس اللحظة
        self._entries.append(entry)
        self.audit.record(
            actor,
            entry.type,
            reason,
            wallet_id=entry.wallet_id,
            payment_id=entry.payment_id,
            available_delta=str(entry.available_delta),
            held_delta=str(entry.held_delta),
        )

    def top_up(self, w: int, amount: Decimal, actor: str = "system", reason: str = "wallet top-up"):
        with self._lock:
            self._add(LedgerEntry(w, TOPUP, amount, Decimal("0.00")), actor, reason)

    def hold(self, w: int, payment_id: str, amount: Decimal):
        with self._lock:
            if self.available(w) < amount:
                raise InsufficientFunds()
            self._add(
                LedgerEntry(w, HOLD, -amount, amount, payment_id),
                "system",
                "funds held for payment",
            )

    def _held_for(self, w: int, payment_id: str) -> Decimal:
        return sum(
            (e.held_delta for e in self._entries if e.wallet_id == w and e.payment_id == payment_id),
            Decimal("0.00"),
        )

    def release(self, w: int, payment_id: str, reason: str = "payment failed"):
        with self._lock:
            amt = self._held_for(w, payment_id)
            if amt > 0:
                self._add(LedgerEntry(w, RELEASE, amt, -amt, payment_id), "system", reason)

    def capture(self, w: int, payment_id: str, reason: str = "payment completed"):
        with self._lock:
            amt = self._held_for(w, payment_id)
            if amt > 0:
                self._add(
                    LedgerEntry(w, CAPTURE, Decimal("0.00"), -amt, payment_id),
                    "system",
                    reason,
                )

    def credit_commission(
        self,
        w: int,
        payment_id: str,
        amount: Decimal,
        agent_id: int | None = None,
    ):
        """Credit an agent's wallet with commission when a payment completes."""
        with self._lock:
            if amount <= 0:
                return
            who = f"agent {agent_id}" if agent_id is not None else "agent"
            self._add(
                LedgerEntry(w, COMMISSION, amount, Decimal("0.00"), payment_id),
                "system",
                f"{who} commission for payment {payment_id}",
            )

    def refund(
        self,
        w: int,
        payment_id: str,
        amount: Decimal,
        actor: str = "support",
        reason: str = "refund approved",
    ):
        """US-28: approved refund credits the customer wallet."""
        with self._lock:
            self._add(
                LedgerEntry(w, REFUND, amount, Decimal("0.00"), payment_id),
                actor,
                reason,
            )
