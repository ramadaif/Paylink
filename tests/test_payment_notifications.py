from decimal import Decimal

import pytest

from app.notifications import dispatcher
from app.notifications.service import ProviderError, SMSProvider, send_with_retry
from app.payments.store import PaymentStore


@pytest.fixture
def sent(monkeypatch):
    published = []

    monkeypatch.setattr(
        dispatcher,
        "_submit",
        lambda task, *args: task(*args),
    )
    monkeypatch.setenv("RABBITMQ_URL", "amqp://test")
    monkeypatch.setattr(
        dispatcher,
        "publish_payment_event",
        lambda url, event: published.append(event) or True,
    )

    return published


def make_sent_payment():
    store = PaymentStore()

    store.create_payment(
        reference="N1",
        idempotency_key="K1",
        customer_id=5,
        biller_name="AquaCo",
        account_ref="W-1001",
        bill_amount=Decimal("150.00"),
        fee_amount=Decimal("2.50"),
    )

    store.hold_funds("N1")
    store.mark_sent_to_biller("N1")

    return store


def test_completed_payment_publishes_one_event(sent):
    store = make_sent_payment()
    store.mark_completed("N1", cause="biller confirmed")

    assert sent == [
        {
            "reference": "N1",
            "status": "Completed",
            "recipient": "customer-5",
            "reason": "",
        }
    ]


def test_refunded_payment_publishes_failure_with_reason(sent):
    store = make_sent_payment()

    store.mark_failed("N1", cause="refused", reason="unknown bill")
    store.mark_refunded("N1")

    assert [(event["status"], event["reason"]) for event in sent] == [
        ("Failed", "unknown bill")
    ]


def test_unknown_payment_publishes_nothing(sent):
    store = make_sent_payment()
    store.mark_unknown_timeout("N1")

    assert sent == []


def test_delivers_locally_when_the_broker_is_down(sent, monkeypatch):
    delivered = []

    monkeypatch.setattr(
        dispatcher,
        "publish_payment_event",
        lambda url, event: False,
    )
    monkeypatch.setattr(
        dispatcher.events,
        "notify",
        lambda *args: delivered.append(args),
    )

    make_sent_payment().mark_completed("N1", cause="biller confirmed")

    assert delivered == [("N1", "Completed", "customer-5", "")]


def test_sms_outage_can_be_simulated(monkeypatch):
    monkeypatch.setenv("SMS_PROVIDER_DOWN", "true")

    with pytest.raises(ProviderError):
        SMSProvider().send("customer-5", "hello")

    result = send_with_retry(SMSProvider(), "customer-5", "hello")

    assert result.status == "undelivered"
