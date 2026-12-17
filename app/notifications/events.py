import logging

from app.notifications.service import NotificationObserver

logger = logging.getLogger(__name__)


class PaymentEvents:
    def __init__(self):
        self._observers: list[NotificationObserver] = []

    def attach(self, observer: NotificationObserver) -> None:
        self._observers.append(observer)

    def notify(
        self, reference: str, status: str, recipient: str, reason: str = ""
    ) -> None:
        for observer in self._observers:
            try:
                observer.update(reference, status, recipient, reason)
            except Exception:
                logger.exception("Observer failed for payment %s", reference)