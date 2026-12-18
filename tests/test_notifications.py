from app.notifications.events import PaymentEvents
from app.notifications.service import (
    NotificationObserver,
    NotificationProvider,
    NotificationService,
    ProviderError,
    send_with_retry,
)


class FakeProvider(NotificationProvider):
    name = "sms"

    def __init__(self, failures=0):
        self.failures = failures
        self.calls = 0
        self.sent = []

    def send(self, recipient, message):
        self.calls += 1

        if self.calls <= self.failures:
            raise ProviderError("provider down")

        self.sent.append((recipient, message))


class BrokenObserver(NotificationObserver):
    def update(self, reference, status, recipient, reason=""):
        raise RuntimeError("boom")


def test_sent_on_first_try():
    provider = FakeProvider()

    result = send_with_retry(provider, "sara", "hello")

    assert result.status == "sent"
    assert result.attempts == 1


def test_retry_then_success():
    provider = FakeProvider(failures=2)

    result = send_with_retry(provider, "sara", "hello")

    assert result.status == "sent"
    assert result.attempts == 3


def test_undelivered_after_three_retries():
    provider = FakeProvider(failures=99)

    result = send_with_retry(provider, "sara", "hello")

    assert result.status == "undelivered"
    assert result.attempts == 4


def test_payment_completes_even_if_sms_provider_down():
    sms = FakeProvider(failures=99)
    service = NotificationService([sms])

    events = PaymentEvents()
    events.attach(service)
    events.notify("PAY-1", "Completed", "sara")
    assert sms.calls == 4
    assert service.history[0].status == "undelivered"


def test_failed_payment_message_contains_reason():
    sms = FakeProvider()
    service = NotificationService([sms])

    events = PaymentEvents()
    events.attach(service)
    events.notify("PAY-2", "Failed", "sara", "amount above the bill")
    assert "amount above the bill" in sms.sent[0][1]


def test_broken_observer_does_not_stop_the_publisher():
    events = PaymentEvents()
    events.attach(BrokenObserver())
    events.notify("PAY-3", "Completed", "sara")
