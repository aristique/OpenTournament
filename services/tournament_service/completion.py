import logging
from threading import Event

from pika.exceptions import AMQPError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from services.common.completion_event import TournamentCompleted
from services.common.completion_queue import QUEUE, connect, declare_completion_queue
from services.common.service_client import ServiceError
from services.tournament_service.database import completion_inbox
from services.tournament_service.tournaments import complete_tournament

logger = logging.getLogger(__name__)


def apply_completion(engine: Engine, event: TournamentCompleted) -> None:
    with engine.begin() as connection:
        received = connection.scalar(
            insert(completion_inbox)
            .values(event_id=event.event_id)
            .on_conflict_do_nothing()
            .returning(completion_inbox.c.event_id)
        )
        if received is not None:
            complete_tournament(
                connection, event.aggregate_id, event.payload.launch_id, event.payload.champion_id
            )


def consume_completions(engine: Engine, stop: Event) -> None:
    while not stop.is_set():
        try:
            with connect() as broker:
                channel = broker.channel()
                declare_completion_queue(channel)
                while not stop.is_set():
                    delivery, _, body = channel.basic_get(queue=QUEUE)
                    if delivery is None or body is None:
                        broker.sleep(1)
                        continue
                    try:
                        if len(body) > 16_384:
                            raise ValueError("Completion event exceeds the size limit")
                        apply_completion(engine, TournamentCompleted.model_validate_json(body))
                    except (ValueError, ServiceError) as error:
                        logger.warning(
                            "Completion moved to dead-letter queue: %s", type(error).__name__
                        )
                        channel.basic_reject(delivery.delivery_tag, requeue=False)
                    except SQLAlchemyError:
                        channel.basic_nack(delivery.delivery_tag, requeue=True)
                        broker.sleep(1)
                    else:
                        channel.basic_ack(delivery.delivery_tag)
        except (AMQPError, OSError) as error:
            logger.warning("RabbitMQ completion consumer will reconnect: %s", type(error).__name__)
            stop.wait(2)
