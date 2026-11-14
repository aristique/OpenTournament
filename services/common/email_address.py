from typing import Annotated

from pydantic import BeforeValidator, EmailStr, Field


def normalize_email(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


EmailAddress = Annotated[EmailStr, BeforeValidator(normalize_email), Field(max_length=254)]
