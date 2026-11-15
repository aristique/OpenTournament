import json
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from services.common.service_client import ServiceClient, ServiceError, error_code


class AccountReference(BaseModel):
    id: UUID
    display_name: str = Field(min_length=2, max_length=50)


class CatalogGame(BaseModel):
    code: str
    name: str
    team_size: int


class TeamServiceClient(ServiceClient):
    def account(self, nickname: str, service_token: str) -> AccountReference:
        status, body = self.request(
            "/internal/v1/accounts/lookup",
            data=json.dumps({"nickname": nickname}).encode(),
            headers={"Content-Type": "application/json", "X-Service-Token": service_token},
        )
        if status == 404 and error_code(body) == "account_not_found":
            raise ServiceError(404, "account_not_found", "Игрок с таким никнеймом не найден.")
        if status == 200:
            try:
                return AccountReference.model_validate_json(body)
            except ValidationError:
                pass
        raise ServiceError(
            503, "dependency_unavailable", "Сервис учётных записей временно недоступен."
        )

    def game(self, code: str) -> CatalogGame:
        status, body = self.request("/api/v1/games/" + code)
        if status == 404 and error_code(body) == "game_not_found":
            raise ServiceError(404, "game_not_found", "Игра не найдена.")
        if status == 200:
            try:
                game = CatalogGame.model_validate_json(body)
                if game.code == code:
                    return game
            except ValidationError:
                pass
        raise ServiceError(503, "dependency_unavailable", "Каталог игр временно недоступен.")
