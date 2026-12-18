from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


class InvalidTransition(Exception):
    pass


@dataclass(frozen=True)
class Transition:
    from_state: str
    event: str
    to_state: str


class PaymentState:
    """الـ base class: أي event مش متعرّفة في الـ state بترمي InvalidTransition."""

    name = "Base"

    def _invalid(self, event: str):
        raise InvalidTransition(f"{event} is not allowed from {self.name}")

    def funds_held(self, p: Payment): self._invalid("funds_held")
    def reject(self, p: Payment): self._invalid("reject")
    def send_to_biller(self, p: Payment): self._invalid("send_to_biller")
    def biller_confirmed(self, p: Payment): self._invalid("biller_confirmed")
    def biller_refused(self, p: Payment): self._invalid("biller_refused")
    def timeout(self, p: Payment): self._invalid("timeout")
    def refund(self, p: Payment): self._invalid("refund")


class Initiated(PaymentState):
    name = "Initiated"

    def funds_held(self, p): p._go(FundsHeld(), "funds_held")
    def reject(self, p): p._go(Rejected(), "reject")


class FundsHeld(PaymentState):
    name = "FundsHeld"

    def send_to_biller(self, p): p._go(SentToBiller(), "send_to_biller")


class SentToBiller(PaymentState):
    name = "SentToBiller"

    def biller_confirmed(self, p): p._go(Completed(), "biller_confirmed")
    def biller_refused(self, p): p._go(Failed(), "biller_refused")
    def timeout(self, p): p._go(Unknown(), "timeout")


class Unknown(PaymentState):
    name = "Unknown"

    def biller_confirmed(self, p): p._go(Completed(), "biller_confirmed")
    def biller_refused(self, p): p._go(Failed(), "biller_refused")
    # مفيش refund هنا: الفلوس متتردّش غير بعد التأكد


class Failed(PaymentState):
    name = "Failed"

    def refund(self, p): p._go(Refunded(), "refund")


class Completed(PaymentState):
    name = "Completed"  # نهائي


class Rejected(PaymentState):
    name = "Rejected"  # نهائي


class Refunded(PaymentState):
    name = "Refunded"  # نهائي


class Payment:
    def __init__(
        self,
        payment_id: str,
        amount: Decimal,
        *,
        account_id: int | None = None,
        wallet_id: int | None = None,
        created_at: datetime | None = None,
        fee: Decimal = Decimal("0.00"),
    ):
        self.id = payment_id
        self.amount = amount
        self.fee = fee
        self.account_id = account_id
        self.wallet_id = wallet_id
        self.created_at = created_at
        self.reason: str | None = None
        self.agent_id: int | None = None
        self.commission_amount: Decimal | None = None
        self._state: PaymentState = Initiated()
        self.history: list[Transition] = []

    @property
    def state_name(self) -> str:
        return self._state.name

    @property
    def total(self) -> Decimal:
        return self.amount + self.fee

    def _go(self, new_state: PaymentState, event: str):
        self.history.append(Transition(self._state.name, event, new_state.name))
        self._state = new_state

    # الـ events بتتفوّض للـ state الحالي
    def funds_held(self): self._state.funds_held(self)
    def reject(self): self._state.reject(self)
    def send_to_biller(self): self._state.send_to_biller(self)
    def biller_confirmed(self): self._state.biller_confirmed(self)
    def biller_refused(self): self._state.biller_refused(self)
    def timeout(self): self._state.timeout(self)
    def refund(self): self._state.refund(self)