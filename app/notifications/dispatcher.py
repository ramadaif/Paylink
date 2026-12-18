"""Connects finished payments to notifications without blocking the payment."""

import os
from concurrent.futures import ThreadPoolExecutor

from app.notifications.broker import publish_payment_event
from app.notifications.events import PaymentEvents
from app.notifications.service import NotificationService, PushProvider, SMSProvider

events = PaymentEvents()
events.attach(NotificationService([SMSProvider(), PushProvider()]))

_executor = ThreadPoolExecutor(max_workers=1)


def _submit(task, *args) -> None:
    _executor.submit(task, *args)


def _deliver(event: dict) -> None:
    url = os.getenv("RABBITMQ_URL")
    if url and publish_payment_event(url, event):
        return
    # No broker, or the broker is down: deliver inside this process.
    events.notify(
        event["reference"], event["status"], event["recipient"], event["reason"]
    )


def dispatch_payment_event(reference, status, recipient, reason="") -> None:
    event = {
        "reference": reference,
        "status": status,
        "recipient": recipient,
        "reason": reason,
    }
    _submit(_deliver, event)