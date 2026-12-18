from decimal import Decimal
import pytest
from app.payments.state import Payment, InvalidTransition

EVENTS = [
    "funds_held", "reject", "send_to_biller",
    "biller_confirmed", "biller_refused", "timeout", "refund",
]

# الطريق اللي بيوصّلنا لكل state
PATH_TO = {
    "Initiated": [],
    "Rejected": ["reject"],
    "FundsHeld": ["funds_held"],
    "SentToBiller": ["funds_held", "send_to_biller"],
    "Completed": ["funds_held", "send_to_biller", "biller_confirmed"],
    "Failed": ["funds_held", "send_to_biller", "biller_refused"],
    "Unknown": ["funds_held", "send_to_biller", "timeout"],
    "Refunded": ["funds_held", "send_to_biller", "biller_refused", "refund"],
}

# الـ transitions المسموحة بس (من الجدول في الـ brief)
ALLOWED = {
    ("Initiated", "funds_held"): "FundsHeld",
    ("Initiated", "reject"): "Rejected",
    ("FundsHeld", "send_to_biller"): "SentToBiller",
    ("SentToBiller", "biller_confirmed"): "Completed",
    ("SentToBiller", "biller_refused"): "Failed",
    ("SentToBiller", "timeout"): "Unknown",
    ("Unknown", "biller_confirmed"): "Completed",
    ("Unknown", "biller_refused"): "Failed",
    ("Failed", "refund"): "Refunded",
}


def payment_in(state_name: str) -> Payment:
    p = Payment("p1", Decimal("352.50"))
    for event in PATH_TO[state_name]:
        getattr(p, event)()
    assert p.state_name == state_name
    return p


def test_new_payment_starts_initiated():
    assert Payment("p1", Decimal("10")).state_name == "Initiated"


@pytest.mark.parametrize("state", PATH_TO.keys())
@pytest.mark.parametrize("event", EVENTS)
def test_every_state_and_event_combination(state, event):
    p = payment_in(state)
    if (state, event) in ALLOWED:
        getattr(p, event)()
        assert p.state_name == ALLOWED[(state, event)]
    else:
        with pytest.raises(InvalidTransition):
            getattr(p, event)()
        assert p.state_name == state  # الـ state ماتغيّرش


def test_unknown_is_never_refunded_directly():
    p = payment_in("Unknown")
    with pytest.raises(InvalidTransition):
        p.refund()


def test_history_records_every_transition():
    p = payment_in("Refunded")
    assert [(h.from_state, h.event, h.to_state) for h in p.history] == [
        ("Initiated", "funds_held", "FundsHeld"),
        ("FundsHeld", "send_to_biller", "SentToBiller"),
        ("SentToBiller", "biller_refused", "Failed"),
        ("Failed", "refund", "Refunded"),
    ]