from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.engine import Connection

from services.common.match_result import ScoreInput, SeriesResult
from services.common.service_client import ServiceError
from services.match_service.bracket import Bracket, FromMatch, Match, Seed, Source
from services.match_service.database import series_results
from services.match_service.fixtures import BracketView, Slot, read_bracket


class RecordScore(ScoreInput):
    recorded_by: UUID


def original_source(slot: Slot) -> Source:
    if slot.team_id is not None:
        return Seed(slot.team_id)
    if slot.match_id is None or slot.outcome is None:
        raise ValueError("A persisted slot must refer to a team or to a previous match")
    return FromMatch(slot.match_id, slot.outcome)


def restore_graph(drawn: BracketView) -> Bracket:
    matches = tuple(
        Match(
            fixture.id,
            fixture.stage,
            fixture.round_number,
            (original_source(fixture.slots[0]), original_source(fixture.slots[1])),
            fixture.best_of,
            fixture.slots[0].match_id if fixture.stage == "reset" else None,
        )
        for fixture in drawn.matches
    )
    final_id = next(match.id for match in reversed(matches) if match.stage != "reset")
    reset_id = next((match.id for match in matches if match.stage == "reset"), None)
    return Bracket(len(drawn.teams), drawn.bracket_format, matches, final_id, reset_id)


def saved_results(connection: Connection, tournament_id: UUID) -> dict[str, SeriesResult]:
    rows = connection.execute(
        select(series_results).where(series_results.c.tournament_id == tournament_id)
    ).mappings()
    return {row["match_id"]: SeriesResult.model_validate(row) for row in rows}


def visible_bracket(connection: Connection, tournament_id: UUID) -> BracketView:
    drawn = read_bracket(connection, tournament_id)
    results = saved_results(connection, tournament_id)
    if not results:
        return drawn
    graph = restore_graph(drawn)
    winners = {match_id: result.winner_id for match_id, result in results.items()}
    for fixture in drawn.matches:
        fixture.status = graph.status(fixture.id, winners)
        fixture.result = results.get(fixture.id)
        left, right = graph.participants(fixture.id, winners)
        fixture.slots[0].team_id = left
        fixture.slots[1].team_id = right
    drawn.champion_id = graph.champion(winners)
    return drawn


def record_score(
    connection: Connection, tournament_id: UUID, match_id: str, command: RecordScore
) -> SeriesResult:
    drawn = read_bracket(connection, tournament_id, lock=True)
    graph = restore_graph(drawn)
    try:
        match = graph.match(match_id)
    except KeyError:
        raise ServiceError(404, "match_not_found", "Встреча не найдена.") from None
    results = saved_results(connection, tournament_id)
    previous = results.get(match_id)
    if previous is not None:
        if (previous.left_score, previous.right_score, previous.version - 1) == (
            command.left_score,
            command.right_score,
            command.expected_version,
        ):
            return previous
        raise ServiceError(409, "result_conflict", "Результат встречи уже сохранён.")
    if command.expected_version != 0:
        raise ServiceError(409, "result_conflict", "Обнови сетку перед сохранением результата.")
    winners = {key: result.winner_id for key, result in results.items()}
    left, right = graph.participants(match_id, winners)
    if left is None or right is None:
        raise ServiceError(409, "match_not_ready", "Встреча ещё не готова к записи результата.")
    required = match.best_of // 2 + 1
    high = max(command.left_score, command.right_score)
    low = min(command.left_score, command.right_score)
    if high != required or low >= required:
        raise ServiceError(
            422, "invalid_series_score", f"Для BO{match.best_of} нужно {required} побед."
        )
    winner = left if command.left_score > command.right_score else right
    row = (
        connection.execute(
            insert(series_results)
            .values(
                tournament_id=tournament_id,
                match_id=match_id,
                left_score=command.left_score,
                right_score=command.right_score,
                winner_id=winner,
                recorded_by=command.recorded_by,
                version=1,
            )
            .returning(series_results)
        )
        .mappings()
        .one()
    )
    return SeriesResult.model_validate(row)
