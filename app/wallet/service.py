import threading
from dataclasses import dataclass
from decimal import Decimal

# أنواع الـ ledger entries
TOPUP = "TOPUP"
HOLD = "HOLD"
RELEASE = "RELEASE"
CAPTURE = "CAPTURE"


class InsufficientFunds(Exception):
    pass


@dataclass(frozen=True)
class LedgerEntry:
    wallet_id: int
    type: str  # TOPUP / HOLD / RELEASE / CAPTURE
    available_delta: Decimal
    held_delta: Decimal
    payment_id: str | None = None


class WalletService:
    def __init__(self):
        self._entries: list[LedgerEntry] = []
        self._next_id = 1
        # بيخلّي (اقرأ الرصيد ثم احجز) عملية واحدة غير قابلة للتقسيم
        self._lock = threading.RLock()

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

    def top_up(self, w: int, amount: Decimal):
        with self._lock:
            self._entries.append(LedgerEntry(w, TOPUP, amount, Decimal("0.00")))

    def hold(self, w: int, payment_id: str, amount: Decimal):
        with self._lock:
            if self.available(w) < amount:
                raise InsufficientFunds()
            self._entries.append(LedgerEntry(w, HOLD, -amount, amount, payment_id))

    def _held_for(self, w: int, payment_id: str) -> Decimal:
        return sum(
            (e.held_delta for e in self._entries if e.wallet_id == w and e.payment_id == payment_id),
            Decimal("0.00"),
        )

    def release(self, w: int, payment_id: str):
        with self._lock:
            amt = self._held_for(w, payment_id)
            if amt > 0:
                self._entries.append(LedgerEntry(w, RELEASE, amt, -amt, payment_id))

    def capture(self, w: int, payment_id: str):
        with self._lock:
            amt = self._held_for(w, payment_id)
            if amt > 0:
                self._entries.append(LedgerEntry(w, CAPTURE, Decimal("0.00"), -amt, payment_id))