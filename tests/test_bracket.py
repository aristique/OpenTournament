from collections import Counter
from collections.abc import Iterator
from random import Random
from uuid import UUID

import pytest

from services.match_service.bracket import Bracket, BracketFormat, generate_bracket


def teams(size: int) -> tuple[UUID, ...]:
    return tuple(UUID(int=index + 1) for index in range(size))


def draw(size: int, bracket_format: BracketFormat) -> Bracket:
    return generate_bracket(
        teams(size),
        team_capacity=size,
        bracket_format=bracket_format,
        match_best_of=1,
        final_best_of=5,
    )


def test_four_team_single_elimination() -> None:
    a, b, c, d = teams(4)
    bracket = draw(4, "single_elimination")
    assert len(bracket.matches) == 3
    assert bracket.participants("U1.1", {}) == (a, b)
    assert bracket.participants("U1.2", {}) == (c, d)
    assert bracket.status("U2.1", {}) == "waiting"
    with pytest.raises(ValueError):
        bracket.record_winner("U2.1", a, {})
    with pytest.raises(ValueError):
        bracket.record_winner("U1.1", c, {})
    winners = bracket.record_winner("U1.1", b, {})
    winners = bracket.record_winner("U1.2", c, winners)
    assert bracket.status("U2.1", winners) == "ready"
    assert bracket.participants("U2.1", winners) == (b, c)
    assert bracket.champion(winners) is None
    assert bracket.champion(bracket.record_winner("U2.1", c, winners)) == c


@pytest.mark.parametrize("field", ["match_best_of", "final_best_of"])
def test_series_length_cannot_be_a_boolean(field: str) -> None:
    series = {"match_best_of": 3, "final_best_of": 5}
    series[field] = True
    with pytest.raises(ValueError, match="series length"):
        generate_bracket(teams(4), team_capacity=4, bracket_format="double_elimination", **series)


@pytest.mark.parametrize("bracket_format", ["single_elimination", "double_elimination"])
@pytest.mark.parametrize(("ordinary", "final"), [(5, 1), (3, 5)])
def test_ordinary_and_final_series_are_independent(
    bracket_format: BracketFormat, ordinary: int, final: int
) -> None:
    bracket = generate_bracket(
        teams(8),
        team_capacity=8,
        bracket_format=bracket_format,
        match_best_of=ordinary,
        final_best_of=final,
    )
    final_ids = {bracket.final_id, bracket.reset_id}
    assert bracket.match("U1.1").best_of == ordinary
    assert bracket.match(bracket.final_id).best_of == final
    for match in bracket.matches:
        if match.id not in final_ids:
            assert match.best_of == ordinary
    if bracket.reset_id:
        assert bracket.match(bracket.reset_id).best_of == final


def test_result_branches_preserve_previous_results_and_other_matches() -> None:
    a, b, c, _ = teams(4)
    bracket = draw(4, "double_elimination")
    original: dict[str, UUID] = {}
    left_branch = bracket.record_winner("U1.1", a, original)
    right_branch = bracket.record_winner("U1.1", b, original)
    next_result = bracket.record_winner("U1.2", c, left_branch)
    assert original == {}
    assert left_branch == {"U1.1": a}
    assert right_branch == {"U1.1": b}
    assert next_result == {"U1.1": a, "U1.2": c}
    assert bracket.participants("U2.1", right_branch) == (b, None)
    with pytest.raises(ValueError):
        bracket.record_winner("U1.1", b, left_branch)
    assert left_branch == {"U1.1": a}


@pytest.mark.parametrize("upset", [False, True])
def test_four_team_double_elimination_final(upset: bool) -> None:
    a, b, c, _ = teams(4)
    bracket = draw(4, "double_elimination")
    winners: dict[str, UUID] = {}
    for match_id, winner in (("U1.1", a), ("U1.2", c), ("L1.1", b), ("U2.1", a), ("L2.1", c)):
        winners = bracket.record_winner(match_id, winner, winners)
    assert bracket.participants("GF", winners) == (a, c)
    assert bracket.status("GF-R", winners) == "waiting"
    winners = bracket.record_winner("GF", c if upset else a, winners)
    if upset:
        assert bracket.champion(winners) is None
        assert set(bracket.participants("GF-R", winners)) == {a, c}
        winners = bracket.record_winner("GF-R", c, winners)
        assert bracket.champion(winners) == c
    else:
        assert bracket.status("GF-R", winners) == "not_required"
        with pytest.raises(ValueError):
            bracket.record_winner("GF-R", a, winners)
        assert bracket.champion(winners) == a


def test_eight_team_drop_crosses_the_upper_round() -> None:
    a, b, c, d, e, f, g, h = teams(8)
    bracket = draw(8, "double_elimination")
    winners: dict[str, UUID] = {}
    for match_id, winner in (
        ("U1.1", a),
        ("U1.2", c),
        ("U1.3", e),
        ("U1.4", g),
        ("U2.1", a),
        ("U2.2", e),
        ("L1.1", b),
        ("L1.2", f),
    ):
        winners = bracket.record_winner(match_id, winner, winners)
    assert bracket.participants("L2.1", winners) == (b, g)
    assert bracket.participants("L2.2", winners) == (f, c)
    assert {d, h}.isdisjoint(bracket.participants("L2.1", winners))


def all_results(bracket: Bracket, winners: dict[str, UUID]) -> Iterator[dict[str, UUID]]:
    for match in bracket.matches:
        if bracket.status(match.id, winners) == "ready":
            for side in bracket.participants(match.id, winners):
                assert side is not None
                yield from all_results(bracket, bracket.record_winner(match.id, side, winners))
            return
    yield winners


def verify_finished(bracket: Bracket, winners: dict[str, UUID], max_losses: int) -> None:
    champion = bracket.champion(winners)
    assert champion in teams(bracket.team_capacity)
    losses: Counter[UUID] = Counter()
    for match in bracket.matches:
        if match.id not in winners:
            assert bracket.status(match.id, winners) == "not_required"
            continue
        left, right = bracket.participants(match.id, winners)
        assert left is not None and right is not None and left != right
        winner = winners[match.id]
        assert winner in (left, right)
        loser = right if winner == left else left
        expected_losses = {
            "upper": (0, 0),
            "lower": (1, 1),
            "grand_final": (0, 1),
            "reset": (1, 1),
        }
        assert (losses[left], losses[right]) == expected_losses[match.stage]
        losses[loser] += 1
    for team in teams(bracket.team_capacity):
        assert (losses[team] < max_losses) if team == champion else (losses[team] == max_losses)


@pytest.mark.parametrize(
    ("bracket_format", "losses", "expected_scenarios"),
    [("single_elimination", 1, 8), ("double_elimination", 2, 96)],
)
def test_all_outcomes_for_four_teams(
    bracket_format: BracketFormat, losses: int, expected_scenarios: int
) -> None:
    bracket = draw(4, bracket_format)
    scenarios = list(all_results(bracket, {}))
    assert len(scenarios) == expected_scenarios
    for winners in scenarios:
        verify_finished(bracket, winners, losses)


@pytest.mark.parametrize("size", [4, 8, 16, 32])
@pytest.mark.parametrize("bracket_format", ["single_elimination", "double_elimination"])
def test_bracket_structure_and_progression(size: int, bracket_format: BracketFormat) -> None:
    bracket = draw(size, bracket_format)
    double = bracket_format == "double_elimination"
    assert bracket == draw(size, bracket_format)
    assert len({match.id for match in bracket.matches}) == len(bracket.matches)
    assert len(bracket.matches) == (2 * size - 1 if double else size - 1)
    assert sum(match.best_of == 5 for match in bracket.matches) == (2 if double else 1)
    initial = [
        side
        for match in bracket.matches
        if bracket.status(match.id, {}) == "ready"
        for side in bracket.participants(match.id, {})
    ]
    assert initial == list(teams(size))

    for scenario in range(16):
        random = Random(scenario)
        winners: dict[str, UUID] = {}
        for match in bracket.matches:
            if bracket.status(match.id, winners) == "not_required":
                continue
            assert bracket.status(match.id, winners) == "ready"
            winner = random.choice(bracket.participants(match.id, winners))
            assert winner is not None
            winners = bracket.record_winner(match.id, winner, winners)
        verify_finished(bracket, winners, 2 if double else 1)


@pytest.mark.parametrize(
    ("capacity", "seeded"), [(4, teams(3)), (2, teams(2)), (4, (teams(1)[0],) * 4)]
)
def test_only_full_distinct_supported_rosters(capacity: int, seeded: tuple[UUID, ...]) -> None:
    with pytest.raises(ValueError):
        generate_bracket(
            seeded,
            team_capacity=capacity,
            bracket_format="single_elimination",
            match_best_of=1,
            final_best_of=3,
        )
