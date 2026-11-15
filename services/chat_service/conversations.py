from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import ColumnElement, delete, insert, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from services.chat_service.database import direct_chats, messages
from services.common.service_client import IdentityContext, ServiceError

DIRECT_LIFETIME = timedelta(hours=24)
ACTIVE_WINDOW = timedelta(minutes=30)
EXTENSION = timedelta(hours=3)
TEAM_RETENTION = timedelta(days=7)
PAGE_SIZE = 50


class Conversation(BaseModel):
    id: UUID
    created_at: datetime
    expires_at: datetime


class MessageDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=2000)

    @field_validator("text", mode="before")
    @classmethod
    def trim_text(cls, value: object) -> object:
        if isinstance(value, str):
            if "\x00" in value:
                raise ValueError("Text contains a null character")
            return value.strip()
        return value


class Message(BaseModel):
    id: UUID
    author_id: UUID
    author_name: str
    text: str
    created_at: datetime
    expires_at: datetime | None


class MessagePage(BaseModel):
    messages: list[Message]
    expires_at: datetime | None
    next_before: UUID | None


def open_conversation(connection: Connection, user: UUID, friend: UUID) -> Conversation:
    first, second = sorted((user, friend))
    now = datetime.now(UTC)
    creation = {
        "id": uuid4(),
        "first_user": first,
        "second_user": second,
        "created_at": now,
        "expires_at": now + DIRECT_LIFETIME,
    }
    # The unique pair serializes simultaneous opens from both participants.
    row = (
        connection.execute(
            pg_insert(direct_chats)
            .values(**creation)
            .on_conflict_do_update(constraint="uq_direct_pair", set_={"first_user": first})
            .returning(direct_chats)
        )
        .mappings()
        .one()
    )
    if row["expires_at"] <= datetime.now(UTC):
        # Reopening an expired conversation starts a new identity and drops its old history.
        connection.execute(delete(direct_chats).where(direct_chats.c.id == row["id"]))
        now = datetime.now(UTC)
        creation.update(created_at=now, expires_at=now + DIRECT_LIFETIME)
        row = (
            connection.execute(insert(direct_chats).values(**creation).returning(direct_chats))
            .mappings()
            .one()
        )
    return Conversation.model_validate(row)


def get_conversation(
    connection: Connection, chat_id: UUID, user: UUID, *, lock: bool = False
) -> Conversation:
    query = select(direct_chats).where(
        direct_chats.c.id == chat_id,
        or_(direct_chats.c.first_user == user, direct_chats.c.second_user == user),
    )
    row = connection.execute(query.with_for_update() if lock else query).mappings().one_or_none()
    if row is None or row["expires_at"] <= datetime.now(UTC):
        raise ServiceError(404, "chat_not_found", "Чат истёк или недоступен.")
    return Conversation.model_validate(row)


def history(
    connection: Connection,
    channel: ColumnElement[bool],
    expires_at: datetime | None,
    before: UUID | None,
) -> MessagePage:
    query = select(messages).where(channel)
    if before is not None:
        cursor = connection.execute(
            select(messages.c.created_at, messages.c.id).where(channel, messages.c.id == before)
        ).one_or_none()
        if cursor is None:
            raise ServiceError(404, "message_cursor_missing", "Обнови переписку.")
        query = query.where(tuple_(messages.c.created_at, messages.c.id) < tuple_(*cursor))
    rows = (
        connection.execute(
            query.order_by(messages.c.created_at.desc(), messages.c.id.desc()).limit(PAGE_SIZE + 1)
        )
        .mappings()
        .all()
    )
    page = [Message.model_validate(row) for row in reversed(rows[:PAGE_SIZE])]
    return MessagePage(
        messages=page,
        expires_at=expires_at,
        next_before=page[0].id if len(rows) > PAGE_SIZE else None,
    )


def send_direct(
    connection: Connection, chat: Conversation, player: IdentityContext, draft: MessageDraft
) -> Message:
    now = datetime.now(UTC)
    if now >= chat.expires_at:
        raise ServiceError(404, "chat_not_found", "Чат истёк или недоступен.")
    message = (
        connection.execute(
            insert(messages)
            .values(
                id=uuid4(),
                chat_id=chat.id,
                author_id=player.user_id,
                author_name=player.display_name or "Игрок",
                text=draft.text,
                created_at=now,
            )
            .returning(messages)
        )
        .mappings()
        .one()
    )
    window_starts = chat.expires_at - ACTIVE_WINDOW
    if (
        now >= window_starts
        and connection.scalar(
            select(messages.c.id)
            .where(
                messages.c.chat_id == chat.id,
                messages.c.author_id != player.user_id,
                messages.c.created_at >= window_starts,
            )
            .limit(1)
        )
        is not None
    ):
        connection.execute(
            update(direct_chats)
            .where(direct_chats.c.id == chat.id)
            .values(expires_at=chat.expires_at + EXTENSION)
        )
    return Message.model_validate(message)


def send_team(
    connection: Connection, team: UUID, player: IdentityContext, draft: MessageDraft
) -> Message:
    now = datetime.now(UTC)
    row = (
        connection.execute(
            insert(messages)
            .values(
                id=uuid4(),
                team_id=team,
                author_id=player.user_id,
                author_name=player.display_name or "Игрок",
                text=draft.text,
                created_at=now,
                expires_at=now + TEAM_RETENTION,
            )
            .returning(messages)
        )
        .mappings()
        .one()
    )
    return Message.model_validate(row)


def purge_expired(connection: Connection) -> None:
    now = datetime.now(UTC)
    connection.execute(delete(direct_chats).where(direct_chats.c.expires_at <= now))
    connection.execute(delete(messages).where(messages.c.expires_at <= now))
