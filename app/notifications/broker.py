import json
import logging
import threading

import pika

from app.notifications.events import PaymentEvents

logger = logging.getLogger(__name__)

QUEUE = "payment.events"


def _params(url: str) -> pika.URLParameters:
    params = pika.URLParameters(url)
    params.socket_timeout = 2
    params.connection_attempts = 1
    params.retry_delay = 0
    return params


def publish_payment_event(url: str, event: dict) -> bool:
    """Send a payment event. Returns False instead of raising if RabbitMQ is down."""
    try:
        connection = pika.BlockingConnection(_params(url))
        try:
            channel = connection.channel()
            channel.queue_declare(queue=QUEUE, durable=True)
            channel.basic_publish(
                exchange="",
                routing_key=QUEUE,
                body=json.dumps(event),
                properties=pika.BasicProperties(delivery_mode=2),
            )
        finally:
            connection.close()
    except (pika.exceptions.AMQPError, OSError):
        logger.exception("Could not publish payment event")
        return False
    return True


def handle_message(body: bytes, events: PaymentEvents) -> None:
    try:
        data = json.loads(body)
        events.notify(
            data["reference"],
            data["status"],
            data["recipient"],
            data.get("reason", ""),
        )
    except (ValueError, KeyError):
        logger.exception("Bad payment event ignored")


def run_consumer(url: str, events: PaymentEvents, stop: threading.Event) -> None:
    """Read events until `stop` is set. Reconnects if RabbitMQ is unavailable."""
    while not stop.is_set():
        try:
            connection = pika.BlockingConnection(_params(url))
            channel = connection.channel()
            channel.queue_declare(queue=QUEUE, durable=True)

            def on_message(ch, method, properties, body):
                handle_message(body, events)
                ch.basic_ack(delivery_tag=method.delivery_tag)

            channel.basic_consume(queue=QUEUE, on_message_callback=on_message)
            while not stop.is_set():
                connection.process_data_events(time_limit=1)
            connection.close()
        except (pika.exceptions.AMQPError, OSError):
            logger.warning("RabbitMQ unavailable, retrying in 5 seconds")
            stop.wait(5)