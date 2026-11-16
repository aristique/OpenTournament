from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from services.common.event_envelope import EventEnvelope


class CompletionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    launch_id: UUID
    champion_id: UUID
    champion_name: str | None = Field(default=None, min_length=2, max_length=80)


class CompletionAudience(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tournament_name: str = Field(min_length=2, max_length=100)
    recipients: list[UUID] = Field(min_length=1, max_length=161)


class TournamentCompleted(EventEnvelope):
    event_type: Literal["TournamentCompleted"]
    producer: Literal["match"]
    aggregate_version: Literal[1]
    payload: CompletionPayload
