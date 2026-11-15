from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class ScoreInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left_score: int = Field(strict=True, ge=0, le=3)
    right_score: int = Field(strict=True, ge=0, le=3)
    expected_version: int = Field(strict=True, ge=0)


class CorrectionInput(ScoreInput):
    expected_version: int = Field(strict=True, ge=1)
    reason: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]+$"
        ),
    ]


class SeriesResult(BaseModel):
    left_score: int
    right_score: int
    winner_id: UUID
    recorded_at: datetime
    version: int
    reason: str | None = None
