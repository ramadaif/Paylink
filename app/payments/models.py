
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum


class PaymentStatus(str, Enum):
    INITIATED = "INITIATED"
    REJECTED = "REJECTED"
    FUNDS_HELD = "FUNDS_HELD"
    SENT_TO_BILLER = "SENT_TO_BILLER"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    REFUNDED = "REFUNDED"


ALLOWED_TRANSITIONS = {
    PaymentStatus.INITIATED: [
        PaymentStatus.FUNDS_HELD,
        PaymentStatus.REJECTED,
    ],
    PaymentStatus.FUNDS_HELD: [
        PaymentStatus.SENT_TO_BILLER,
    ],
    PaymentStatus.SENT_TO_BILLER: [
        PaymentStatus.COMPLETED,
        PaymentStatus.FAILED,
        PaymentStatus.UNKNOWN,
    ],
    PaymentStatus.UNKNOWN: [
        PaymentStatus.COMPLETED,
        PaymentStatus.FAILED,
    ],
    PaymentStatus.FAILED: [
        PaymentStatus.REFUNDED,
    ],
    PaymentStatus.COMPLETED: [],
    PaymentStatus.REJECTED: [],
    PaymentStatus.REFUNDED: [],
}


FINAL_STATES = [
    PaymentStatus.COMPLETED,
    PaymentStatus.REJECTED,
    PaymentStatus.REFUNDED,
]


@dataclass
class PaymentStateChange:
    from_status: PaymentStatus | None
    to_status: PaymentStatus
    cause: str
    changed_at: datetime


@dataclass
class RetryTask:
    attempt_no: int
    scheduled_for_seconds: int
    status: str = "PENDING"
    result: str | None = None


def utcnow():
    return datetime.now(UTC)


@dataclass
class PaymentRecord:
    id: int
    reference: str
    idempotency_key: str
    customer_id: int
    biller_name: str
    account_ref: str
    bill_amount: Decimal
    fee_amount: Decimal
    total_amount: Decimal
    status: PaymentStatus
    failure_reason: str | None = None
    provider_reference: str | None = None
    history: list[PaymentStateChange] = field(default_factory=list)
    retry_tasks: list[RetryTask] = field(default_factory=list)
    agent_id: int | None = None
    commission_amount: Decimal | None = None
    held: bool = False
    created_at: datetime = field(default_factory=utcnow)


@dataclass
class CallbackLog:
    reference: str
    outcome: str
    status: str
    received_at: datetime
    note: str = ""
