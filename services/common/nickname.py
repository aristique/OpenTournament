from typing import Annotated
from unicodedata import normalize

from pydantic import AfterValidator, BeforeValidator, Field


def normalize_nickname(value: object) -> object:
    return normalize("NFKC", value.strip()).casefold() if isinstance(value, str) else value


def validate_nickname(value: str) -> str:
    if not any(char.isalnum() for char in value) or not all(
        char.isalnum() or char in "_-" for char in value
    ):
        raise ValueError("Используйте буквы, цифры, дефис или подчёркивание.")
    return value


Nickname = Annotated[
    str,
    BeforeValidator(normalize_nickname),
    Field(min_length=2, max_length=32),
    AfterValidator(validate_nickname),
]
