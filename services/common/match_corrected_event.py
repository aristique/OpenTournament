from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from services.common.event_envelope import EventEnvelope
from services.common.match_ready_event import ReadyMatchDetails
from services.common.match_result import SeriesResult


class MatchCorrectionDetails(ReadyMatchDetails):
    previous_result: SeriesResult
    result: SeriesResult


class MatchCorrectedPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    launch_id: UUID
    match_correction: MatchCorrectionDetails


class MatchCorrected(EventEnvelope):
    event_type: Literal["MatchCorrected"]
    producer: Literal["match"]
    payload: MatchCorrectedPayload
