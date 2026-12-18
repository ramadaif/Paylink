import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.notifications import template

MAX_RETRIES = 3

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    """Raised when a provider cannot deliver a message."""


class NotificationObserver(ABC):
    @abstractmethod
    def update(
        self, reference: str, status: str, recipient: str, reason: str = ""
    ) -> None:
        """Called when a payment reaches a final state."""


class NotificationProvider(ABC):
    name: str

    @abstractmethod
    def send(self, recipient: str, message: str) -> None:
        """Deliver one message or raise ProviderError."""


class SMSProvider(NotificationProvider):
    name = "sms"

    def send(self, recipient: str, message: str) -> None:
        if os.getenv("SMS_PROVIDER_DOWN", "").lower() == "true":
            logger.warning("SMS provider is down")
            raise ProviderError("SMS provider is down")
        logger.info("SMS to %s: %s", recipient, message)


class PushProvider(NotificationProvider):
    name = "push"

    def send(self, recipient: str, message: str) -> None:
        logger.info("Push to %s: %s", recipient, message)


@dataclass
class Notification:
    provider: str
    recipient: str
    message: str
    status: str = "pending"
    attempts: int = 0


def send_with_retry(
    provider: NotificationProvider, recipient: str, message: str
) -> Notification:
    notification = Notification(provider.name, recipient, message)
    for _ in range(1 + MAX_RETRIES):
        notification.attempts += 1
        try:
            provider.send(recipient, message)
        except ProviderError:
            continue
        notification.status = "sent"
        return notification
    notification.status = "undelivered"
    logger.warning(
        "%s to %s undelivered after %d attempts",
        provider.name,
        recipient,
        notification.attempts,
    )
    return notification


class NotificationService(NotificationObserver):
    def __init__(self, providers: list[NotificationProvider]):
        self.providers = providers
        self.history: list[Notification] = []

    def update(
        self, reference: str, status: str, recipient: str, reason: str = ""
    ) -> None:
        message = template.build_message(reference, status, reason)
        for provider in self.providers:
            self.history.append(send_with_retry(provider, recipient, message))