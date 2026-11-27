from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

BracketFormat = Literal["single_elimination", "double_elimination"]
MatchStage = Literal["upper", "lower", "grand_final", "reset"]
MatchStatus = Literal["waiting", "ready", "completed", "not_required"]
Outcome = Literal["winner", "loser"]
Participants = tuple[UUID | None, UUID | None]


@dataclass(frozen=True)
class Seed:
    team_id: UUID


@dataclass(frozen=True)
class FromMatch:
    match_id: str
    outcome: Outcome


Source = Seed | FromMatch


@dataclass(frozen=True)
class Match:
    id: str
    stage: MatchStage
    round_number: int
    sources: tuple[Source, Source]
    best_of: int
    replay_of: str | None = None

    @property
    def winner(self) -> FromMatch:
        return FromMatch(self.id, "winner")

    @property
    def loser(self) -> FromMatch:
        return FromMatch(self.id, "loser")


@dataclass(frozen=True)
class Bracket:
    team_capacity: int
    bracket_format: BracketFormat
    matches: tuple[Match, ...]
    final_id: str
    reset_id: str | None = None

    def match(self, match_id: str) -> Match:
        for match in self.matches:
            if match.id == match_id:
                return match
        raise KeyError(match_id)

    def _resolve(self, source: Source, winners: Mapping[str, UUID]) -> UUID | None:
        if isinstance(source, Seed):
            return source.team_id
        winner = winners.get(source.match_id)
        if winner is None or source.outcome == "winner":
            return winner
        left, right = self.participants(source.match_id, winners)
        return right if winner == left else left

    def _reset_not_required(self, match: Match, winners: Mapping[str, UUID]) -> bool:
        if match.replay_of is None or match.replay_of not in winners:
            return False
        upper_finalist, _ = self.participants(match.replay_of, winners)
        return winners[match.replay_of] == upper_finalist

    def participants(self, match_id: str, winners: Mapping[str, UUID]) -> Participants:
        match = self.match(match_id)
        if self._reset_not_required(match, winners):
            return None, None
        left, right = match.sources
        return self._resolve(left, winners), self._resolve(right, winners)

    def status(self, match_id: str, winners: Mapping[str, UUID]) -> MatchStatus:
        match = self.match(match_id)
        if self._reset_not_required(match, winners):
            return "not_required"
        if match_id in winners:
            return "completed"
        left, right = self.participants(match_id, winners)
        return "waiting" if left is None or right is None else "ready"

    def record_winner(
        self, match_id: str, team_id: UUID, winners: Mapping[str, UUID]
    ) -> dict[str, UUID]:
        if self.status(match_id, winners) != "ready":
            raise ValueError("Match is not ready for a result")
        if team_id not in self.participants(match_id, winners):
            raise ValueError("Winner must be one of the participants")
        return {**winners, match_id: team_id}

    def champion(self, winners: Mapping[str, UUID]) -> UUID | None:
        if self.reset_id is not None and self.status(self.reset_id, winners) != "not_required":
            return winners.get(self.reset_id)
        return winners.get(self.final_id)


def generate_bracket(
    seeded_teams: Sequence[UUID],
    *,
    team_capacity: int,
    bracket_format: BracketFormat,
    match_best_of: int,
    final_best_of: int,
) -> Bracket:
    """Build a deterministic bracket from the draw order supplied by the caller."""
    if team_capacity not in (4, 8, 16, 32) or len(seeded_teams) != team_capacity:
        raise ValueError("A full draw of 4, 8, 16 or 32 teams is required")
    if len(set(seeded_teams)) != team_capacity:
        raise ValueError("Teams in the draw must be distinct")
    if bracket_format not in ("single_elimination", "double_elimination"):
        raise ValueError("Unsupported bracket format")
    if (
        type(match_best_of) is not int
        or type(final_best_of) is not int
        or match_best_of not in (1, 3, 5)
        or final_best_of not in (1, 3, 5)
    ):
        raise ValueError("Unsupported series length")

    is_double = bracket_format == "double_elimination"
    sources: tuple[Source, ...] = tuple(Seed(team) for team in seeded_teams)
    upper: list[tuple[Match, ...]] = []
    while len(sources) > 1:
        round_number = len(upper) + 1
        match_count = len(sources) // 2
        best_of = final_best_of if match_count == 1 and not is_double else match_best_of
        matches = tuple(
            Match(f"U{round_number}.{i + 1}", "upper", round_number, (left, right), best_of)
            for i, (left, right) in enumerate(zip(sources[::2], sources[1::2], strict=True))
        )
        upper.append(matches)
        sources = tuple(match.winner for match in matches)

    upper_matches = tuple(match for round_matches in upper for match in round_matches)
    upper_final = upper[-1][0]
    if not is_double:
        return Bracket(team_capacity, bracket_format, upper_matches, upper_final.id)

    lower_sources = tuple(match.loser for match in upper[0])
    lower: list[Match] = []
    for upper_round_number, drops in enumerate(upper[1:], start=2):
        merge_round = 2 * upper_round_number - 3
        survivors = tuple(
            Match(f"L{merge_round}.{i + 1}", "lower", merge_round, (left, right), match_best_of)
            for i, (left, right) in enumerate(
                zip(lower_sources[::2], lower_sources[1::2], strict=True)
            )
        )
        lower.extend(survivors)
        transfer_round = merge_round + 1
        # Cross the upper drops in pairs to delay repeats between the same opponents.
        crossed_drops = (
            drops
            if len(drops) == 1
            else tuple(drops[i + 1 if i % 2 == 0 else i - 1] for i in range(len(drops)))
        )
        transferred = tuple(
            Match(
                f"L{transfer_round}.{i + 1}",
                "lower",
                transfer_round,
                (match.winner, drop.loser),
                match_best_of,
            )
            for i, (match, drop) in enumerate(zip(survivors, crossed_drops, strict=True))
        )
        lower.extend(transferred)
        lower_sources = tuple(match.winner for match in transferred)

    grand_final = Match(
        "GF", "grand_final", 1, (upper_final.winner, lower[-1].winner), final_best_of
    )
    reset = Match(
        "GF-R",
        "reset",
        2,
        (grand_final.winner, grand_final.loser),
        final_best_of,
        replay_of=grand_final.id,
    )
    return Bracket(
        team_capacity,
        bracket_format,
        (*upper_matches, *lower, grand_final, reset),
        grand_final.id,
        reset.id,
    )
