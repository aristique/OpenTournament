from collections.abc import Collection
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection

from services.common.match_corrected_event import MatchCorrectionDetails
from services.common.match_result import CorrectionInput, ScoreInput, SeriesResult
from services.common.service_client import ServiceError
from services.match_service.bracket import Bracket, FromMatch, Match, Seed, Source
from services.match_service.database import (
    brackets,
    completion_outbox,
    result_history,
    series_results,
)
from services.match_service.events import enqueue_correction
from services.match_service.fixtures import BracketView, Slot, read_bracket
from services.match_service.readiness import enqueue_ready_matches


class RecordScore(ScoreInput):
    recorded_by: UUID


class CorrectScore(CorrectionInput):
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


def blocked_corrections(graph: Bracket, played: Collection[str]) -> set[str]:
    parents: set[str] = set()
    pending = list(played)
    while pending:
        for source in graph.match(pending.pop()).sources:
            if isinstance(source, FromMatch) and source.match_id not in parents:
                parents.add(source.match_id)
                pending.append(source.match_id)
    return parents


def report_champion(
    connection: Connection,
    tournament_id: UUID,
    graph: Bracket,
    winners: dict[str, UUID],
    request_id: UUID,
) -> None:
    champion = graph.champion(winners)
    if champion is not None:
        launch_id = connection.execute(
            select(brackets.c.launch_id).where(brackets.c.tournament_id == tournament_id)
        ).scalar_one()
        connection.execute(
            insert(completion_outbox).values(
                tournament_id=tournament_id,
                launch_id=launch_id,
                champion_id=champion,
                request_id=request_id,
            )
        )


def visible_bracket(connection: Connection, tournament_id: UUID) -> BracketView:
    drawn = read_bracket(connection, tournament_id)
    results = saved_results(connection, tournament_id)
    if not results:
        return drawn
    graph = restore_graph(drawn)
    winners = {match_id: result.winner_id for match_id, result in results.items()}
    drawn.champion_id = graph.champion(winners)
    blocked = blocked_corrections(graph, results.keys())
    history: dict[str, list[SeriesResult]] = {}
    for row in connection.execute(
        select(result_history.c.match_id, result_history.c.result)
        .where(result_history.c.tournament_id == tournament_id)
        .order_by(result_history.c.version.desc())
    ):
        history.setdefault(row.match_id, []).append(SeriesResult.model_validate(row.result))
    for fixture in drawn.matches:
        fixture.status = graph.status(fixture.id, winners)
        fixture.result = results.get(fixture.id)
        fixture.history = history.get(fixture.id, [])
        fixture.can_correct = (
            fixture.result is not None and drawn.champion_id is None and fixture.id not in blocked
        )
        left, right = graph.participants(fixture.id, winners)
        fixture.slots[0].team_id = left
        fixture.slots[1].team_id = right
    return drawn


def winner_for_score(
    graph: Bracket, match_id: str, winners: dict[str, UUID], command: ScoreInput
) -> UUID:
    try:
        match = graph.match(match_id)
    except KeyError:
        raise ServiceError(404, "match_not_found", "Встреча не найдена.") from None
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
    return left if command.left_score > command.right_score else right


def record_score(
    connection: Connection,
    tournament_id: UUID,
    match_id: str,
    command: RecordScore,
    request_id: UUID,
) -> SeriesResult:
    drawn = read_bracket(connection, tournament_id, lock=True)
    graph = restore_graph(drawn)
    results = saved_results(connection, tournament_id)
    previous = results.get(match_id)
    if previous is not None:
        if (
            previous.version == 1
            and command.expected_version == 0
            and (previous.left_score, previous.right_score)
            == (command.left_score, command.right_score)
        ):
            return previous
        raise ServiceError(409, "result_conflict", "Результат встречи уже сохранён.")
    if command.expected_version != 0:
        raise ServiceError(409, "result_conflict", "Обнови сетку перед сохранением результата.")
    winners = {key: result.winner_id for key, result in results.items()}
    winner = winner_for_score(graph, match_id, winners, command)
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
    updated_winners = {**winners, match_id: winner}
    enqueue_ready_matches(
        connection,
        tournament_id,
        graph,
        {team.team_id: team.team_name for team in drawn.teams},
        winners,
        updated_winners,
        request_id,
    )
    report_champion(connection, tournament_id, graph, updated_winners, request_id)
    return SeriesResult.model_validate(row)


def correct_score(
    connection: Connection,
    tournament_id: UUID,
    match_id: str,
    command: CorrectScore,
    request_id: UUID,
) -> SeriesResult:
    drawn = read_bracket(connection, tournament_id, lock=True)
    graph = restore_graph(drawn)
    results = saved_results(connection, tournament_id)
    previous = results.get(match_id)
    if previous is None:
        raise ServiceError(404, "result_not_found", "Результат встречи не найден.")
    same_score = (previous.left_score, previous.right_score) == (
        command.left_score,
        command.right_score,
    )
    if (
        same_score
        and previous.version == command.expected_version + 1
        and previous.reason == command.reason
    ):
        return previous
    if previous.version != command.expected_version:
        raise ServiceError(409, "result_conflict", "Счёт уже изменился. Обнови сетку.")
    winners = {key: result.winner_id for key, result in results.items()}
    if graph.champion(winners) is not None:
        raise ServiceError(409, "tournament_completed", "Турнир завершён. Счёт зафиксирован.")
    if match_id in blocked_corrections(graph, results.keys()):
        raise ServiceError(409, "dependent_match_played", "Одна из следующих встреч уже сыграна.")
    if same_score:
        raise ServiceError(422, "score_unchanged", "Укажи исправленный счёт.")
    winner = winner_for_score(graph, match_id, winners, command)
    scope = (series_results.c.tournament_id == tournament_id) & (
        series_results.c.match_id == match_id
    )
    recorded_by = connection.execute(select(series_results.c.recorded_by).where(scope)).scalar_one()
    connection.execute(
        insert(result_history).values(
            tournament_id=tournament_id,
            match_id=match_id,
            version=previous.version,
            result=previous.model_dump(mode="json"),
            recorded_by=recorded_by,
        )
    )
    row = (
        connection.execute(
            update(series_results)
            .where(scope)
            .values(
                left_score=command.left_score,
                right_score=command.right_score,
                winner_id=winner,
                recorded_by=command.recorded_by,
                recorded_at=func.now(),
                version=previous.version + 1,
                reason=command.reason,
            )
            .returning(series_results)
        )
        .mappings()
        .one()
    )
    current = SeriesResult.model_validate(row)
    left, right = graph.participants(match_id, winners)
    assert left is not None and right is not None
    team_names = {team.team_id: team.team_name for team in drawn.teams}
    enqueue_correction(
        connection,
        tournament_id,
        MatchCorrectionDetails.model_validate(
            {
                "match_id": match_id,
                "best_of": graph.match(match_id).best_of,
                "left_team_id": left,
                "left_team_name": team_names[left],
                "right_team_id": right,
                "right_team_name": team_names[right],
                "previous_result": previous,
                "result": current,
            }
        ),
        request_id,
    )
    updated_winners = {**winners, match_id: winner}
    enqueue_ready_matches(
        connection,
        tournament_id,
        graph,
        {team.team_id: team.team_name for team in drawn.teams},
        winners,
        updated_winners,
        request_id,
    )
    report_champion(connection, tournament_id, graph, updated_winners, request_id)
    return current
