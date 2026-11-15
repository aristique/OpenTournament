import os

import pika
from pika.adapters.blocking_connection import BlockingChannel, BlockingConnection

EXCHANGE = "opentournament.events"
ROUTING_KEY = "tournament.completed"
QUEUE = "tournament.completions"
DEAD_LETTER_QUEUE = "tournament.completions.dead-letter"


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


def declare_completion_queue(channel: BlockingChannel) -> None:
    channel.exchange_declare(exchange=EXCHANGE, exchange_type="topic", durable=True)
    channel.queue_declare(queue=DEAD_LETTER_QUEUE, durable=True)
    channel.queue_declare(
        queue=QUEUE,
        durable=True,
        arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": DEAD_LETTER_QUEUE},
    )
    channel.queue_bind(queue=QUEUE, exchange=EXCHANGE, routing_key=ROUTING_KEY)
