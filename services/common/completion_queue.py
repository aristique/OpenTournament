import logging
import os
from collections.abc import Callable
from threading import Event

import pika
from pika.adapters.blocking_connection import BlockingChannel, BlockingConnection
from pika.exceptions import AMQPError
from sqlalchemy.exc import SQLAlchemyError

from services.common.event_envelope import EventEnvelope
from services.common.request_logging import bind_request_id
from services.common.service_client import ServiceError

EXCHANGE = "opentournament.events"
ROUTING_KEY = "tournament.completed"
QUEUE = "tournament.completions"
NOTIFICATION_QUEUE = "notification.completions"
DECISION_ROUTING_KEY = "registration.decided"
MATCH_READY_ROUTING_KEY = "match.ready"
MATCH_CORRECTED_ROUTING_KEY = "match.corrected"
logger = logging.getLogger(__name__)


def connect() -> BlockingConnection:
    return pika.BlockingConnection(
        pika.ConnectionParameters(
            host=os.environ.get("RABBITMQ_HOST", "rabbitmq"),
            virtual_host="opentournament",
            credentials=pika.PlainCredentials("opentournament", os.environ["RABBITMQ_PASSWORD"]),
            connection_attempts=1,
            socket_timeout=2,
            stack_timeout=3,
            blocked_connection_timeout=3,
            heartbeat=8,
        )
    )


def declare_event_queues(channel: BlockingChannel) -> None:
    channel.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
    for queue in (QUEUE, NOTIFICATION_QUEUE):
        dead_letter = f"{queue}.dead-letter"
        channel.queue_declare(queue=dead_letter, durable=True)
        channel.queue_declare(
            queue=queue,
            durable=True,
            arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": dead_letter},
        )
        channel.queue_bind(queue=queue, exchange=EXCHANGE, routing_key=ROUTING_KEY)
    channel.queue_bind(
        queue=NOTIFICATION_QUEUE, exchange=EXCHANGE, routing_key=DECISION_ROUTING_KEY
    )
    channel.queue_bind(
        queue=NOTIFICATION_QUEUE, exchange=EXCHANGE, routing_key=MATCH_READY_ROUTING_KEY
    )
    channel.queue_bind(
        queue=NOTIFICATION_QUEUE, exchange=EXCHANGE, routing_key=MATCH_CORRECTED_ROUTING_KEY
    )


def publish_event(channel: BlockingChannel, routing_key: str, event: EventEnvelope) -> None:
    channel.basic_publish(
        exchange=EXCHANGE,
        routing_key=routing_key,
        body=event.model_dump_json().encode(),
        properties=pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,
            message_id=str(event.event_id),
            type=event.event_type,
        ),
        mandatory=True,
    )
    with bind_request_id(str(event.request_id)):
        logger.info(
            "Event published",
            extra={
                "event_id": str(event.event_id),
                "event_type": event.event_type,
                "routing_key": routing_key,
            },
        )


def consume_events[E: EventEnvelope](
    queue: str, stop: Event, parse: Callable[[bytes], E], process: Callable[[E], None]
) -> None:
    while not stop.is_set():
        try:
            with connect() as broker:
                channel = broker.channel()
                declare_event_queues(channel)
                while not stop.is_set():
                    delivery, _, body = channel.basic_get(queue=queue)
                    if delivery is None or body is None:
                        broker.sleep(1)
                        continue
                    try:
                        if len(body) > 16_384:
                            raise ValueError("Event exceeds the size limit")
                        event = parse(body)
                    except ValueError:
                        logger.warning("Invalid event in %s", queue)
                        channel.basic_reject(delivery.delivery_tag, requeue=False)
                        continue
                    with bind_request_id(str(event.request_id)):
                        try:
                            process(event)
                        except ValueError:
                            logger.warning("Invalid event in %s", queue)
                            channel.basic_reject(delivery.delivery_tag, requeue=False)
                        except ServiceError as error:
                            if error.status < 500:
                                logger.warning("Event rejected by %s: %s", queue, error.code)
                                channel.basic_reject(delivery.delivery_tag, requeue=False)
                            else:
                                logger.warning("Event will retry in %s: %s", queue, error.code)
                                channel.basic_nack(delivery.delivery_tag, requeue=True)
                                broker.sleep(1)
                        except SQLAlchemyError:
                            logger.warning("Event will retry after database failure in %s", queue)
                            channel.basic_nack(delivery.delivery_tag, requeue=True)
                            broker.sleep(1)
                        else:
                            channel.basic_ack(delivery.delivery_tag)
                            logger.info(
                                "Event processed",
                                extra={
                                    "event_id": str(event.event_id),
                                    "event_type": event.event_type,
                                    "queue": queue,
                                },
                            )
        except (AMQPError, OSError) as error:
            logger.warning(
                "RabbitMQ consumer for %s will reconnect: %s", queue, type(error).__name__
            )
            stop.wait(2)
