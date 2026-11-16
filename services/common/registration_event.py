from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from services.common.event_envelope import EventEnvelope

RegistrationAction = Literal["accept", "reject", "revoke"]


class EntryDecisionDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: RegistrationAction
    reason: str | None = Field(max_length=500)
    team_name: str = Field(min_length=2, max_length=80)


class RegistrationDecisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tournament_id: UUID
    tournament_name: str = Field(min_length=2, max_length=100)
    captain_id: UUID
    entry_decision: EntryDecisionDetails


class RegistrationDecided(EventEnvelope):
    event_type: Literal["RegistrationDecided"]
    producer: Literal["registration"]
    payload: RegistrationDecisionPayload
