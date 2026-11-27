from datetime import datetime
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as insert_unique
from sqlalchemy.engine import Connection

from services.common.registration_event import EntryDecisionDetails, RegistrationAction
from services.common.service_client import ServiceError
from services.registration_service.database import accepted_players, entries, registration_locks
from services.registration_service.decision_events import enqueue_decision
from services.registration_service.upstream import RosterSnapshot, TeamRoster, TournamentPolicy

EntryStatus = Literal["pending", "accepted", "rejected", "withdrawn"]


class SubmitEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_id: UUID


class EntryDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: RegistrationAction
    reason: str | None = Field(default=None, min_length=1, max_length=500)

    @model_validator(mode="after")
    def require_reason(self) -> Self:
        if self.decision != "accept" and not self.reason:
            raise ValueError("Укажите причину решения.")
        if self.reason and "\x00" in self.reason:
            raise ValueError("Недопустимый символ.")
        if self.decision == "accept" and self.reason is not None:
            raise ValueError("Причина нужна для отказа или отзыва допуска.")
        return self


class WithdrawEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AcceptedTeam(BaseModel):
    team_id: UUID
    team_name: str


class Entry(AcceptedTeam):
    id: UUID
    tournament_id: UUID
    submitted_by: UUID
    status: EntryStatus
    reason: str | None
    roster_snapshot: RosterSnapshot | None
    created_at: datetime


class PublicEntries(BaseModel):
    capacity: int
    accepted_teams: list[AcceptedTeam]


class FrozenTeam(AcceptedTeam):
    player_ids: list[UUID]


def read_snapshot(
    connection: Connection, tournament_id: UUID, snapshot_id: UUID
) -> list[FrozenTeam]:
    frozen = connection.scalar(
        select(registration_locks.c.snapshot_id).where(
            registration_locks.c.tournament_id == tournament_id,
            registration_locks.c.snapshot_id == snapshot_id,
        )
    )
    if frozen is None:
        raise ServiceError(404, "snapshot_not_found", "Снимок участников не найден.")
    rows = connection.execute(
        select(entries.c.team_id, entries.c.team_name, entries.c.roster_snapshot)
        .where(entries.c.tournament_id == tournament_id, entries.c.status == "accepted")
        .order_by(entries.c.team_id)
    ).mappings()
    return [
        FrozenTeam(
            team_id=row["team_id"],
            team_name=row["team_name"],
            player_ids=[
                player.id
                for player in RosterSnapshot.model_validate(row["roster_snapshot"]).players
            ],
        )
        for row in rows
    ]


def lock_registration(connection: Connection, tournament_id: UUID) -> UUID | None:
    connection.execute(
        insert_unique(registration_locks)
        .values(tournament_id=tournament_id)
        .on_conflict_do_nothing()
    )
    snapshot_id: UUID | None = connection.execute(
        select(registration_locks.c.snapshot_id)
        .where(registration_locks.c.tournament_id == tournament_id)
        .with_for_update()
    ).scalar_one()
    return snapshot_id


def require_mutable_entries(connection: Connection, policy: TournamentPolicy) -> None:
    if lock_registration(connection, policy.id) is not None or registration_cancelled(
        connection, policy.id
    ):
        raise ServiceError(409, "registration_closed", "Приём заявок закрыт.")
    policy.require_accepting_entries()


def accepted_count(connection: Connection, tournament_id: UUID) -> int:
    count: int = connection.execute(
        select(func.count())
        .select_from(entries)
        .where(entries.c.tournament_id == tournament_id, entries.c.status == "accepted")
    ).scalar_one()
    return count


def freeze_registration(connection: Connection, tournament_id: UUID, capacity: int) -> UUID:
    snapshot_id = lock_registration(connection, tournament_id)
    if registration_cancelled(connection, tournament_id):
        raise ServiceError(409, "registration_cancelled", "Турнир отменён.")
    if snapshot_id is not None:
        return snapshot_id
    if accepted_count(connection, tournament_id) != capacity:
        raise ServiceError(
            409, "registration_not_full", "Закрыть приём можно после набора всех команд."
        )
    # The accepted entries already hold the rosters. The snapshot freezes them in place.
    snapshot_id = uuid4()
    connection.execute(
        update(registration_locks)
        .where(registration_locks.c.tournament_id == tournament_id)
        .values(snapshot_id=snapshot_id)
    )
    return snapshot_id


def registration_cancelled(connection: Connection, tournament_id: UUID) -> bool:
    return bool(
        connection.scalar(
            select(registration_locks.c.cancelled).where(
                registration_locks.c.tournament_id == tournament_id
            )
        )
    )


def cancel_registration(connection: Connection, tournament_id: UUID) -> UUID:
    lock_registration(connection, tournament_id)
    connection.execute(
        update(registration_locks)
        .where(registration_locks.c.tournament_id == tournament_id)
        .values(cancelled=True)
    )
    return tournament_id


def get_entry(connection: Connection, tournament_id: UUID, entry_id: UUID) -> Entry:
    row = (
        connection.execute(
            select(entries).where(
                entries.c.tournament_id == tournament_id, entries.c.id == entry_id
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ServiceError(404, "entry_not_found", "Заявка не найдена.")
    return Entry.model_validate(row)


def list_entries(
    connection: Connection, tournament_id: UUID, submitter: UUID | None = None
) -> list[Entry]:
    query = select(entries).where(entries.c.tournament_id == tournament_id)
    if submitter is not None:
        query = query.where(entries.c.submitted_by == submitter)
    rows = connection.execute(query.order_by(entries.c.created_at.desc(), entries.c.id)).mappings()
    return [Entry.model_validate(row) for row in rows]


def public_entries(connection: Connection, policy: TournamentPolicy) -> PublicEntries:
    rows = connection.execute(
        select(entries.c.team_id, entries.c.team_name)
        .where(entries.c.tournament_id == policy.id, entries.c.status == "accepted")
        .order_by(entries.c.team_name, entries.c.team_id)
    ).mappings()
    return PublicEntries(
        capacity=policy.team_capacity,
        accepted_teams=[AcceptedTeam.model_validate(row) for row in rows],
    )


def submit(
    connection: Connection, policy: TournamentPolicy, roster: TeamRoster, captain: UUID
) -> Entry:
    require_mutable_entries(connection, policy)
    existing = (
        connection.execute(
            select(entries).where(
                entries.c.tournament_id == policy.id,
                entries.c.team_id == roster.id,
                entries.c.status.in_(("pending", "accepted")),
            )
        )
        .mappings()
        .one_or_none()
    )
    if existing is not None:
        return Entry.model_validate(existing)
    policy.require_open()
    row = (
        connection.execute(
            insert(entries)
            .values(
                id=uuid4(),
                tournament_id=policy.id,
                team_id=roster.id,
                team_name=roster.name,
                submitted_by=captain,
                status="pending",
            )
            .returning(entries)
        )
        .mappings()
        .one()
    )
    return Entry.model_validate(row)


def reserve_players(
    connection: Connection, policy: TournamentPolicy, entry: Entry, snapshot: RosterSnapshot
) -> None:
    if accepted_count(connection, policy.id) >= policy.team_capacity:
        raise ServiceError(409, "tournament_full", "Все места в турнире заняты.")
    registered = connection.scalars(
        insert_unique(accepted_players)
        .values(
            [
                {"tournament_id": policy.id, "entry_id": entry.id, "user_id": player.id}
                for player in snapshot.players
            ]
        )
        .on_conflict_do_nothing(
            index_elements=[accepted_players.c.tournament_id, accepted_players.c.user_id]
        )
        .returning(accepted_players.c.user_id)
    ).all()
    if len(registered) != len(snapshot.players):
        raise ServiceError(
            409, "player_already_accepted", "Один из игроков уже заявлен за другую команду."
        )


def write_status(
    connection: Connection,
    entry: Entry,
    status: EntryStatus,
    *,
    reason: str | None = None,
    snapshot: RosterSnapshot | None = None,
) -> Entry:
    if entry.status == "accepted" and status != "accepted":
        connection.execute(delete(accepted_players).where(accepted_players.c.entry_id == entry.id))
    saved_snapshot = snapshot or entry.roster_snapshot
    row = (
        connection.execute(
            update(entries)
            .where(entries.c.id == entry.id)
            .values(
                status=status,
                reason=reason,
                roster_snapshot=saved_snapshot.model_dump(mode="json") if saved_snapshot else None,
            )
            .returning(entries)
        )
        .mappings()
        .one()
    )
    return Entry.model_validate(row)


def decide(
    connection: Connection,
    policy: TournamentPolicy,
    entry_id: UUID,
    command: EntryDecision,
    snapshot: RosterSnapshot | None,
    request_id: UUID,
) -> Entry:
    require_mutable_entries(connection, policy)
    entry = get_entry(connection, policy.id, entry_id)
    desired = "accepted" if command.decision == "accept" else "rejected"
    if entry.status == desired and entry.reason == command.reason:
        return entry
    policy.require_open()
    expected = "accepted" if command.decision == "revoke" else "pending"
    if entry.status != expected:
        raise ServiceError(409, "entry_already_resolved", "Статус заявки уже изменился.")
    if command.decision == "accept":
        if snapshot is None:
            raise ServiceError(
                409, "entry_already_resolved", "Обнови список заявок и повтори действие."
            )
        reserve_players(connection, policy, entry, snapshot)
        saved = write_status(connection, entry, "accepted", snapshot=snapshot)
    else:
        saved = write_status(connection, entry, "rejected", reason=command.reason)
    enqueue_decision(
        connection,
        tournament_id=policy.id,
        tournament_name=policy.name,
        captain_id=saved.submitted_by,
        entry_id=saved.id,
        request_id=request_id,
        decision=EntryDecisionDetails(
            decision=command.decision,
            reason=saved.reason,
            team_name=saved.team_name,
        ),
    )
    return saved


def withdraw(
    connection: Connection, policy: TournamentPolicy, entry_id: UUID, player_id: UUID
) -> Entry:
    require_mutable_entries(connection, policy)
    entry = get_entry(connection, policy.id, entry_id)
    if entry.submitted_by != player_id:
        raise ServiceError(404, "entry_not_found", "Заявка не найдена.")
    if entry.status == "withdrawn":
        return entry
    policy.require_open()
    if entry.status not in ("pending", "accepted"):
        raise ServiceError(409, "entry_already_resolved", "Статус заявки уже изменился.")
    return write_status(connection, entry, "withdrawn")
