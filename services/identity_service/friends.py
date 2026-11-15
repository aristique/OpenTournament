from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, case, delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import Connection

from services.common.nickname import Nickname
from services.identity_service.database import friendships, users


class FindPlayer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nickname: Nickname


class PlayerReference(BaseModel):
    id: UUID
    display_name: str
    nickname: str


class FriendRequest(BaseModel):
    id: UUID
    player: PlayerReference
    direction: Literal["incoming", "outgoing"]


class FriendDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["accept", "decline"]


class FriendError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message


def find_player(connection: Connection, nickname: str) -> PlayerReference:
    row = (
        connection.execute(
            select(users.c.id, users.c.display_name, users.c.nickname).where(
                users.c.nickname == nickname, users.c.email.is_not(None)
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise FriendError(404, "account_not_found", "Игрок с таким никнеймом не найден.")
    return PlayerReference.model_validate(row)


def send_friend_request(
    connection: Connection, requester_id: UUID, recipient: PlayerReference
) -> FriendRequest:
    if requester_id == recipient.id:
        raise FriendError(409, "self_friend_request", "Нельзя добавить себя в друзья.")
    request_id = connection.scalar(
        insert(friendships)
        .values(
            id=uuid4(),
            requester_id=requester_id,
            recipient_id=recipient.id,
            accepted=False,
        )
        .on_conflict_do_nothing()
        .returning(friendships.c.id)
    )
    if request_id is None:
        existing = (
            connection.execute(
                select(friendships).where(
                    or_(
                        and_(
                            friendships.c.requester_id == requester_id,
                            friendships.c.recipient_id == recipient.id,
                        ),
                        and_(
                            friendships.c.requester_id == recipient.id,
                            friendships.c.recipient_id == requester_id,
                        ),
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
        if existing is None:
            raise FriendError(
                409, "friend_request_changed", "Статус запроса изменился. Попробуй ещё раз."
            )
        if existing["accepted"]:
            raise FriendError(409, "already_friends", "Этот игрок уже в твоих друзьях.")
        if existing["requester_id"] != requester_id:
            raise FriendError(
                409, "friend_request_incoming", "У тебя уже есть входящий запрос от этого игрока."
            )
        request_id = existing["id"]
    return FriendRequest(id=request_id, player=recipient, direction="outgoing")


def list_relationships(
    connection: Connection, person_id: UUID, *, accepted: bool
) -> list[FriendRequest]:
    outgoing = friendships.c.requester_id == person_id
    other_id = case((outgoing, friendships.c.recipient_id), else_=friendships.c.requester_id)
    rows = connection.execute(
        select(
            friendships.c.id.label("request_id"),
            outgoing.label("outgoing"),
            users.c.id,
            users.c.display_name,
            users.c.nickname,
        )
        .select_from(friendships.join(users, users.c.id == other_id))
        .where(
            or_(outgoing, friendships.c.recipient_id == person_id),
            friendships.c.accepted == accepted,
        )
        .order_by(users.c.nickname)
    ).mappings()
    return [
        FriendRequest(
            id=row["request_id"],
            player=PlayerReference.model_validate(row),
            direction="outgoing" if row["outgoing"] else "incoming",
        )
        for row in rows
    ]


def decide_friend_request(
    connection: Connection, request_id: UUID, recipient_id: UUID, command: FriendDecision
) -> None:
    criteria = (friendships.c.id == request_id, friendships.c.recipient_id == recipient_id)
    accepted = connection.scalar(select(friendships.c.accepted).where(*criteria).with_for_update())
    if accepted is None:
        raise FriendError(404, "friend_request_not_found", "Запрос в друзья не найден.")
    if command.decision == "accept":
        if not accepted:
            connection.execute(update(friendships).where(*criteria).values(accepted=True))
    elif accepted:
        raise FriendError(409, "already_friends", "Запрос уже принят.")
    else:
        connection.execute(delete(friendships).where(*criteria))
