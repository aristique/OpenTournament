from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Select, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as insert_membership
from sqlalchemy.engine import Connection, RowMapping

from services.common.service_client import ServiceError
from services.team_service.database import invitations, memberships, teams
from services.team_service.upstream import AccountReference

ROSTER_LIMIT = 5


class Invitation(BaseModel):
    id: UUID
    team_id: UUID
    team_name: str
    game_code: str
    recipient_id: UUID
    recipient_name: str
    status: Literal["pending", "accepted", "declined"]


def require_captain(
    connection: Connection, team_id: UUID, person_id: UUID, *, lock: bool = False
) -> RowMapping:
    query = select(teams).where(teams.c.id == team_id)
    if lock:
        query = query.with_for_update()
    team = connection.execute(query).mappings().one_or_none()
    if team is None:
        raise ServiceError(404, "team_not_found", "Команда не найдена.")
    if team["captain_id"] != person_id:
        raise ServiceError(403, "captain_required", "Приглашениями команды управляет капитан.")
    return team


def invitation_view() -> Select[tuple[UUID, UUID, str, str, UUID, str, str]]:
    return select(
        invitations.c.id,
        invitations.c.team_id,
        teams.c.name.label("team_name"),
        teams.c.game_code,
        invitations.c.recipient_id,
        invitations.c.recipient_name,
        invitations.c.status,
    ).select_from(invitations.join(teams))


def team_invitations(connection: Connection, team_id: UUID) -> list[Invitation]:
    rows = connection.execute(
        invitation_view()
        .where(invitations.c.team_id == team_id)
        .order_by(invitations.c.status.desc(), invitations.c.recipient_name, invitations.c.id)
    ).mappings()
    return [Invitation.model_validate(row) for row in rows]


def incoming_invitations(connection: Connection, player_id: UUID) -> list[Invitation]:
    rows = connection.execute(
        invitation_view()
        .where(invitations.c.recipient_id == player_id, invitations.c.status == "pending")
        .order_by(teams.c.name, invitations.c.id)
    ).mappings()
    return [Invitation.model_validate(row) for row in rows]


def require_space(connection: Connection, team_id: UUID) -> None:
    count = connection.execute(
        select(func.count()).select_from(memberships).where(memberships.c.team_id == team_id)
    ).scalar_one()
    if count >= ROSTER_LIMIT:
        raise ServiceError(409, "team_full", "В команде уже пять игроков.")


def send_invitation(
    connection: Connection, team: RowMapping, recipient: AccountReference
) -> Invitation:
    team_id = team["id"]
    existing = (
        connection.execute(
            invitation_view().where(
                invitations.c.team_id == team_id,
                invitations.c.recipient_id == recipient.id,
                invitations.c.status == "pending",
            )
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        return Invitation.model_validate(existing)
    if (
        connection.scalar(
            select(memberships.c.user_id).where(
                memberships.c.user_id == recipient.id, memberships.c.game_code == team["game_code"]
            )
        )
        is not None
    ):
        raise ServiceError(409, "membership_conflict", "Игрок уже состоит в команде этой игры.")
    require_space(connection, team_id)
    invitation = Invitation(
        id=uuid4(),
        team_id=team_id,
        team_name=team["name"],
        game_code=team["game_code"],
        recipient_id=recipient.id,
        recipient_name=recipient.display_name,
        status="pending",
    )
    connection.execute(
        insert(invitations).values(
            id=invitation.id,
            team_id=team_id,
            recipient_id=recipient.id,
            recipient_name=invitation.recipient_name,
            status=invitation.status,
        )
    )
    return invitation


def decide_invitation(
    connection: Connection,
    invitation_id: UUID,
    player_id: UUID,
    status: Literal["accepted", "declined"],
) -> Invitation:
    recipient_filter = (invitations.c.id == invitation_id, invitations.c.recipient_id == player_id)
    team_id = connection.scalar(select(invitations.c.team_id).where(*recipient_filter))
    if team_id is None:
        raise ServiceError(404, "invitation_not_found", "Приглашение не найдено.")

    # Serialise roster changes for this team before counting its current members.
    locked = connection.scalar(select(teams.c.id).where(teams.c.id == team_id).with_for_update())
    row = connection.execute(invitation_view().where(*recipient_filter)).mappings().one_or_none()
    if locked is None or row is None:
        raise ServiceError(404, "invitation_not_found", "Приглашение не найдено.")
    invitation = Invitation.model_validate(row)
    if invitation.status == status:
        return invitation
    if invitation.status != "pending":
        raise ServiceError(409, "invitation_resolved", "У этого приглашения уже есть решение.")

    if status == "accepted":
        require_space(connection, team_id)
        added = connection.scalar(
            insert_membership(memberships)
            .values(team_id=team_id, user_id=player_id, game_code=invitation.game_code)
            .on_conflict_do_nothing(index_elements=[memberships.c.user_id, memberships.c.game_code])
            .returning(memberships.c.user_id)
        )
        if added is None:
            raise ServiceError(409, "membership_conflict", "Вы уже состоите в команде этой игры.")

    connection.execute(update(invitations).where(*recipient_filter).values(status=status))
    return invitation.model_copy(update={"status": status})
