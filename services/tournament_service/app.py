from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class Game(BaseModel):
    code: str
    name: str
    team_size: int


class ErrorResponse(BaseModel):
    code: str
    message: str
    details: dict[str, str]
    request_id: str


GAMES = {
    "cs2": Game(code="cs2", name="Counter-Strike 2", team_size=5),
    "dota2": Game(code="dota2", name="Dota 2", team_size=5),
    "valorant": Game(code="valorant", name="VALORANT", team_size=5),
}

app = FastAPI(title="OpenTournament: tournament service", version="0.1.0")


@app.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok", "service": "tournament-service"}


@app.get("/api/v1/games")
def list_games() -> list[Game]:
    return list(GAMES.values())


@app.get("/api/v1/games/{code}", response_model=Game, responses={404: {"model": ErrorResponse}})
def get_game(code: str) -> Game | JSONResponse:
    game = GAMES.get(code)
    if game is not None:
        return game

    error = ErrorResponse(
        code="game_not_found",
        message="Игра не найдена.",
        details={"game_code": code},
        request_id=str(uuid4()),
    )
    return JSONResponse(status_code=404, content=error.model_dump())
