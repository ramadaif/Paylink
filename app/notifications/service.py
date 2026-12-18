import logging
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.fees import config as fees_config
from app.notifications import template

# Backwards-compatible snapshot; send_with_retry reads the live config value.
MAX_RETRIES = fees_config.NOTIFICATION_MAX_RETRIES

logger = logging.getLogger(__name__)


class ProviderError(Exception):
    pass


class NotificationObserver(ABC):
    @abstractmethod
    def update(self, reference, status, recipient, reason=""):
        pass


class NotificationProvider(ABC):
    name = ""

    @abstractmethod
    def send(self, recipient, message):
        pass


class SMSProvider(NotificationProvider):
    name = "sms"

    def send(self, recipient, message):
        provider_down = os.getenv("SMS_PROVIDER_DOWN", "").lower()

        if provider_down == "true":
            logger.warning("SMS provider is down")
            raise ProviderError("SMS provider is down")

        logger.info("SMS to %s: %s", recipient, message)


class PushProvider(NotificationProvider):
    name = "push"

    def send(self, recipient, message):
        logger.info("Push to %s: %s", recipient, message)


@dataclass
class Notification:
    provider: str
    recipient: str
    message: str
    status: str = "pending"
    attempts: int = 0


def send_with_retry(provider, recipient, message):
    notification = Notification(
        provider.name,
        recipient,
        message,
    )

    attempts = 0
    with fees_config.LOCK:
        max_retries = fees_config.NOTIFICATION_MAX_RETRIES

    while attempts < max_retries + 1:
        attempts += 1
        notification.attempts = attempts

        try:
            provider.send(recipient, message)
            notification.status = "sent"
            return notification

        except ProviderError:
            pass

    notification.status = "undelivered"

    logger.warning(
        "%s to %s undelivered after %d attempts",
        provider.name,
        recipient,
        notification.attempts,
    )

    return notification


class NotificationService(NotificationObserver):
    def __init__(self, providers):
        self.providers = providers
        self.history = []

    def update(self, reference, status, recipient, reason=""):
        message = template.build_message(reference, status, reason)

        for provider in self.providers:
            notification = send_with_retry(
                provider,
                recipient,
                message,
            )

            self.history.append(notification)
