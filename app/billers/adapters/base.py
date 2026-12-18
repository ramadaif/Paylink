from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from typing import Protocol


class BillerResultStatus(str, Enum):
    CONFIRMED = "CONFIRMED"   # biller confirmed the payment (ElectroCo success)
    REFUSED = "REFUSED"       # biller explicitly refused
    ACCEPTED = "ACCEPTED"     # async biller accepted; final result comes later (TopUpNet)
    TIMEOUT = "TIMEOUT"       # no answer within the timeout -> payment becomes Unknown
    ERROR = "ERROR"           # transport/unexpected error (treated as safe failure by caller)


@dataclass(frozen=True)
class BillInquiryResult:
    account_ref: str
    amount_due: Decimal
    currency: str = "EGP"


@dataclass(frozen=True)
class BillerPayResult:
    status: BillerResultStatus
    provider_reference: str | None = None
    reason: str | None = None
    raw: dict | None = None


class BillerAdapter(Protocol):
    """Port used by Payment Processing. Each biller integration implements this.

    This is the Adapter pattern: the rest of the system depends on this stable
    interface, not on ElectroCo/TopUpNet field names or protocols.
    """

    biller_name: str

    def inquire(self, account_ref: str) -> BillInquiryResult:
        ...

    def pay(self, *, reference: str, account_ref: str, amount: Decimal) -> BillerPayResult:
        ...

    def query_payment(self, *, reference: str) -> BillerPayResult:
        """Re-query biller for a payment outcome (US-13). Used when status is Unknown."""
        ...
