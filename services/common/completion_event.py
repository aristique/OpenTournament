from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class CompletionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    launch_id: UUID
    champion_id: UUID
    champion_name: str | None = Field(default=None, min_length=2, max_length=80)


class CompletionAudience(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tournament_name: str = Field(min_length=2, max_length=100)
    recipients: list[UUID] = Field(min_length=1, max_length=161)


class TournamentCompleted(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: UUID
    event_type: Literal["TournamentCompleted"]
    schema_version: Literal[1]
    occurred_at: AwareDatetime
    producer: Literal["match"]
    aggregate_id: UUID
    aggregate_version: Literal[1]
    request_id: UUID
    payload: CompletionPayload
