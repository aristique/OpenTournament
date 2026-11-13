from pathlib import Path
from secrets import token_hex


def main() -> None:
    destination = Path(__file__).resolve().parents[1] / ".env"
    content = (
        "COMPOSE_PROJECT_NAME=opentournament-dev\n"
        "TOURNAMENT_PORT=8001\n"
        f"POSTGRES_PASSWORD={token_hex(32)}\n"
        f"APP_DB_PASSWORD={token_hex(32)}\n"
    )
    try:
        with destination.open("x", encoding="utf-8", newline="\n") as output:
            output.write(content)
    except FileExistsError:
        print("Local .env already exists; it was not changed.")
    else:
        print("Created local .env with generated passwords. Do not commit it.")


if __name__ == "__main__":
    main()
