import json

from app.notifications.broker import handle_message, publish_payment_event
from app.notifications.events import PaymentEvents
from app.notifications.service import NotificationObserver


class RecordingObserver(NotificationObserver):
    def __init__(self):
        self.calls = []

    def update(self, reference, status, recipient, reason=""):
        self.calls.append((reference, status, recipient, reason))


def test_message_reaches_observers():
    observer = RecordingObserver()
    events = PaymentEvents()
    events.attach(observer)

    body = json.dumps(
        {"reference": "PAY-1", "status": "Failed", "recipient": "sara", "reason": "x"}
    )
    handle_message(body.encode(), events)

    assert observer.calls == [("PAY-1", "Failed", "sara", "x")]


def test_bad_message_is_ignored():
    events = PaymentEvents()
    handle_message(b"not json", events)  # must not raise
    handle_message(b'{"status": "Completed"}', events)  # missing fields


def test_publish_returns_false_when_broker_is_down():
    url = "amqp://paylink:paylink_dev@localhost:1/"
    assert publish_payment_event(url, {"reference": "PAY-1"}) is False