import os
from concurrent.futures import ThreadPoolExecutor
from app.notifications.broker import publish_payment_event
from app.notifications.events import PaymentEvents
from app.notifications.service import NotificationService, PushProvider, SMSProvider


events = PaymentEvents()

notification_service = NotificationService([
    SMSProvider(),
    PushProvider()
])

events.attach(notification_service)

_executor = ThreadPoolExecutor(max_workers=1)


def _submit(task, *args):
    _executor.submit(task, *args)


def _deliver(event):
    url = os.getenv("RABBITMQ_URL")

    if url:
        published = publish_payment_event(url, event)

        if published:
            return

    events.notify(
        event["reference"],
        event["status"],
        event["recipient"],
        event["reason"],
    )


def dispatch_payment_event(reference, status, recipient, reason=""):
    event = {}

    event["reference"] = reference
    event["status"] = status
    event["recipient"] = recipient
    event["reason"] = reason

    _submit(_deliver, event)
