from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ScoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left_score: int = Field(strict=True, ge=0, le=3)
    right_score: int = Field(strict=True, ge=0, le=3)
    expected_version: int = Field(strict=True, ge=0)


class SeriesResult(BaseModel):
    left_score: int
    right_score: int
    winner_id: UUID
    recorded_at: datetime
    version: int
