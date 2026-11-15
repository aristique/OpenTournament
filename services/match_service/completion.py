import json

from sqlalchemy import func, select, update
from sqlalchemy.engine import Engine

from services.common.service_client import ServiceClient, ServiceError
from services.match_service.database import completion_outbox


def deliver_completions(engine: Engine, tournament: ServiceClient, token: str) -> None:
    with engine.connect() as connection:
        pending = connection.execute(
            select(completion_outbox)
            .where(completion_outbox.c.delivered_at.is_(None))
            .order_by(completion_outbox.c.created_at)
            .limit(8)
        ).all()
    for event in pending:
        try:
            status, _ = tournament.request(
                f"/internal/v1/tournaments/{event.tournament_id}/complete",
                data=json.dumps(
                    {
                        "launch_id": str(event.launch_id),
                        "champion_id": str(event.champion_id),
                    }
                ).encode(),
                headers={"Content-Type": "application/json", "X-Service-Token": token},
            )
        except ServiceError:
            return
        if status != 204:
            return
        with engine.begin() as connection:
            connection.execute(
                update(completion_outbox)
                .where(completion_outbox.c.tournament_id == event.tournament_id)
                .values(delivered_at=func.now())
            )
