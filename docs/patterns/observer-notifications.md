# Pattern note: Observer pattern for payment notifications

**Author:** Member 3
**Pattern:** Observer (behavioural)
**Code:** `app/notifications/`

## 1. Problem

When a payment reaches a final state (Completed or Failed) the customer must be told
through SMS and Push. Rules:

- A payment can have more than one channel, and more channels may be added later.
- Delivery can fail; the rule is 1 first attempt plus 3 retries, then the status is
  `undelivered`.
- **Hard case 5:** a notification failure must never stop or fail the payment.
- Payments may be processed in another process/module, so notifications can arrive as
  a RabbitMQ message.

If the payment code calls SMS and Push directly, then:

1. Payment logic knows the phone, the device token, the message text and every channel.
2. Adding a channel means editing the payment code.
3. A provider exception would bubble up into the payment and break it.
4. The payment module cannot be tested without the notification providers.

## 2. Code before (naive version)

```python
def complete_payment(payment):
    payment.status = "Completed"
    sms.send(payment.phone, f"Your payment {payment.reference} was completed successfully.")
    push.send(payment.device, f"Your payment {payment.reference} was completed successfully.")
    return payment
```

Problems with the code before:

1. `complete_payment` is coupled to both providers and to the message wording.
2. If `sms.send` raises, the payment call blows up after the money moved.
3. No retry policy and no record of failed deliveries.
4. Adding a third channel edits `complete_payment`.

## 3. The AI refactoring prompt and its answer

**Prompt sent to the AI:**

> Refactor notifications with the Observer pattern. `PaymentEvents` is the subject with
> `attach(observer)` and `notify(reference, status, recipient, reason="")`.
> `NotificationObserver` is the observer interface with
> `update(reference, status, recipient, reason="")`. `NotificationService` is an observer
> that builds the message from `template.py` and sends it to a list of injected
> `NotificationProvider`s (SMS, Push). Providers raise `ProviderError` on failure and
> `send_with_retry` does 1 attempt plus 3 retries, then returns status `undelivered`.
> A broken observer or provider must never raise out of `notify`. Also add a RabbitMQ
> consumer that feeds payment events into `PaymentEvents`.

**Summary of the AI answer:**

- Subject `PaymentEvents` keeps a list of observers and calls `update` on each inside a
  `try/except`, so one failing observer cannot stop the others or the caller.
- `NotificationService` builds the text with `template.build_message` and records a
  `Notification` dataclass per provider in `history`.
- `SMSProvider` and `PushProvider` only log the message (dev placeholders).
- `send_with_retry` loops `1 + MAX_RETRIES` times and catches `ProviderError`.
- For RabbitMQ the AI first suggested **aio-pika**, an async client with an asyncio
  consumer.

## 4. My critique

**Accepted:**

- The three separated roles: `PaymentEvents` (subject) knows only the observer interface;
  `NotificationService` (concrete observer) knows the providers and the template;
  providers only deliver one message.
- Injecting providers through the constructor, so tests can pass a `FakeProvider` that
  fails N times and counts attempts.
- Two layers of safety for hard case 5:
  1. `send_with_retry` catches `ProviderError` and returns `undelivered` after 4 attempts.
  2. `PaymentEvents.notify` catches *any* exception from an observer and logs it, so even
     a bug in the template or a broken observer cannot reach the payment.
- The retry count is tested: 1 attempt + 3 retries = 4 calls, then `undelivered`.

**Changed / rejected:**

- **Rejected aio-pika.** It is async and would force an asyncio consumer loop into a
  FastAPI app that is otherwise simple. I chose **pika** with a `BlockingConnection` in
  a background daemon thread, started from `app/main.py` only when `RABBITMQ_URL` is set.
  `pika` is easier to explain line by line, and reconnect is a simple retry loop with
  `stop.wait(5)`.
- Fixed a wrong import while building: the code imported a module name that did not match
  my file `template.py`, so pytest failed at import. Correct line:
  `from app.notifications import template`.
- Checked the safe-failure behaviour of the broker too: `publish_payment_event` returns
  `False` instead of raising when RabbitMQ is down, and bad JSON or a missing key in a
  message is logged and ignored (`handle_message`).

**Limitation to know in the viva:**

- `SMSProvider` and `PushProvider` only write log lines; they are dev placeholders, as
  allowed for the project. The notification rows exist in the `notifications` migration,
  and `Notification` objects are kept in `service.history` in memory.
- The payment module must actually call `publish_payment_event` (or `events.notify`) for
  real payments to trigger notifications. `app/main.py` wires the consumer and the
  `PaymentEvents` object; the publisher call belongs to Member 1's payment flow.

## 5. Final code

`app/notifications/template.py`

```python
def payment_completed(reference: str) -> str:
    return f"Your payment {reference} was completed successfully."


def payment_failed(reference: str, reason: str) -> str:
    return f"Your payment {reference} failed. Reason: {reason}"


def build_message(reference: str, status: str, reason: str = "") -> str:
    if status == "Completed":
        return payment_completed(reference)
    return payment_failed(reference, reason)
```

`app/notifications/events.py` (the subject)

```python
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
```

`app/notifications/service.py` (observer, providers, retry)

```python
import logging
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
```

`app/notifications/broker.py` (RabbitMQ transport; short version of the flow)

```python
QUEUE = "payment.events"

# publish_payment_event(url, event) -> bool
#   opens a pika.BlockingConnection, declares the durable queue, publishes JSON
#   with delivery_mode=2, closes; returns False (logs) if RabbitMQ is down.

# handle_message(body, events)
#   json.loads -> events.notify(reference, status, recipient, reason)
#   ignores messages with bad JSON or missing keys.

# run_consumer(url, events, stop)
#   loops until stop is set: connect, declare queue, basic_consume, then
#   process_data_events(time_limit=1); on AMQPError/OSError logs and waits 5s.
```

Wiring in `app/main.py`:

```python
events = PaymentEvents()
events.attach(NotificationService([SMSProvider(), PushProvider()]))

@asynccontextmanager
async def lifespan(app: FastAPI):
    run_migrations(os.getenv("DATABASE_URL"))
    stop = threading.Event()
    url = os.getenv("RABBITMQ_URL")
    if url:
        threading.Thread(
            target=run_consumer, args=(url, events, stop), daemon=True
        ).start()
    yield
    stop.set()
```

Tests: `tests/test_notifications.py` (6 tests): sent on first try, retry then success,
undelivered after 3 retries (4 attempts), hard case 5 with SMS down, failed-payment
message contains the reason, broken observer does not stop the publisher.
`tests/test_broker.py` (3 tests) covers `handle_message` and publish failure.

## 6. Folder mapping

| File | Role in the pattern |
|---|---|
| `app/notifications/events.py` | `PaymentEvents`: the subject (attach / notify observers). |
| `app/notifications/service.py` | `NotificationObserver` interface, concrete `NotificationService`, provider interface + SMS/Push providers, `send_with_retry`, `Notification`. |
| `app/notifications/template.py` | Message text for Completed / Failed payments. |
| `app/notifications/broker.py` | RabbitMQ publisher, message handler and reconnecting consumer that calls `events.notify`. |
| `app/main.py` | Creates the event subject, attaches the notification service, starts the consumer thread. |
| `tests/test_notifications.py` | Observer/retry/hard-case-5 tests with fake providers. |
| `tests/test_broker.py` | Broker message handling and safe publish failure tests. |
| `migrations/030_fees_commissions_notifications.sql` | `notifications` table (channel, recipient, message, status, attempts). |
