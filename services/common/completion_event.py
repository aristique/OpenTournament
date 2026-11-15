from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict


class CompletionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    launch_id: UUID
    champion_id: UUID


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
