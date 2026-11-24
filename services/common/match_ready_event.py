from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from services.common.event_envelope import EventEnvelope


class ReadyMatchDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match_id: str = Field(pattern=r"^(?:[UL][1-8]\.[1-9][0-9]?|GF(?:-R)?)$")
    best_of: Literal[1, 3, 5]
    left_team_id: UUID
    left_team_name: str = Field(min_length=2, max_length=80)
    right_team_id: UUID
    right_team_name: str = Field(min_length=2, max_length=80)


class MatchReadyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    launch_id: UUID
    match_ready: ReadyMatchDetails


class MatchReady(EventEnvelope):
    event_type: Literal["MatchReady"]
    producer: Literal["match"]
    payload: MatchReadyPayload
