from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class EventEnvelope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    event_type: str
    schema_version: Literal[1]
    occurred_at: AwareDatetime
    producer: str
    aggregate_id: UUID
    aggregate_version: int = Field(ge=1)
    request_id: UUID
