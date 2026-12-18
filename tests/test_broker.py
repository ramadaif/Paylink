import json

from app.notifications.broker import handle_message, publish_payment_event
from app.notifications.events import PaymentEvents
from app.notifications.service import NotificationObserver


class RecordingObserver(NotificationObserver):
    def __init__(self):
        self.calls = []

    def update(self, reference, status, recipient, reason=""):
        call = (reference, status, recipient, reason)
        self.calls.append(call)


def test_message_reaches_observers():
    observer = RecordingObserver()
    events = PaymentEvents()
    events.attach(observer)

    message = {
        "reference": "PAY-1",
        "status": "Failed",
        "recipient": "sara",
        "reason": "x",
    }
    body = json.dumps(message).encode()

    handle_message(body, events)
    expected_call = ("PAY-1", "Failed", "sara", "x")
    assert observer.calls == [expected_call]


def test_bad_message_is_ignored():
    events = PaymentEvents()

    
    handle_message(b"not json", events)
    handle_message(b'{"status": "Completed"}', events)


def test_publish_returns_false_when_broker_is_down():
    url = "amqp://paylink:paylink_dev@localhost:1/"

    result = publish_payment_event(
        url,
        {"reference": "PAY-1"},
    )

    assert result is False
