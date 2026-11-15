from pathlib import Path
from secrets import token_hex


def main() -> None:
    destination = Path(__file__).resolve().parents[1] / ".env"
    defaults = {
        "COMPOSE_PROJECT_NAME": "opentournament-dev",
        "TOURNAMENT_PORT": "8001",
        "IDENTITY_PORT": "8002",
        "TEAM_PORT": "8003",
        "REGISTRATION_PORT": "8004",
        "CHAT_PORT": "8005",
        "MATCH_PORT": "8006",
        "NOTIFICATION_PORT": "8007",
        "WEB_PORT": "8080",
        "WEB_ALLOWED_ORIGIN": "http://127.0.0.1:8080",
        "TEAM_ALLOWED_ORIGIN": "http://127.0.0.1:8003",
        "TEAM_IDENTITY_TOKEN": token_hex(32),
        "TOURNAMENT_ALLOWED_ORIGIN": "http://127.0.0.1:8001",
        "TOURNAMENT_IDENTITY_TOKEN": token_hex(32),
        "TOURNAMENT_REGISTRATION_TOKEN": token_hex(32),
        "TOURNAMENT_MATCH_TOKEN": token_hex(32),
        "MATCH_DB_PASSWORD": token_hex(32),
        "RABBITMQ_PASSWORD": token_hex(32),
        "NOTIFICATION_DB_PASSWORD": token_hex(32),
        "NOTIFICATION_IDENTITY_TOKEN": token_hex(32),
        "NOTIFICATION_TOURNAMENT_TOKEN": token_hex(32),
        "NOTIFICATION_ALLOWED_ORIGIN": "http://127.0.0.1:8007",
        "TEAM_DB_PASSWORD": token_hex(32),
        "REGISTRATION_ALLOWED_ORIGIN": "http://127.0.0.1:8004",
        "REGISTRATION_DB_PASSWORD": token_hex(32),
        "REGISTRATION_IDENTITY_TOKEN": token_hex(32),
        "REGISTRATION_TEAM_TOKEN": token_hex(32),
        "CHAT_ALLOWED_ORIGIN": "http://127.0.0.1:8005",
        "CHAT_DB_PASSWORD": token_hex(32),
        "CHAT_IDENTITY_TOKEN": token_hex(32),
        "AUTH_ALLOWED_ORIGIN": "http://127.0.0.1:8002",
        "SESSION_COOKIE_SECURE": "false",
        "SESSION_TTL_SECONDS": "28800",
        "AUTH_RATE_LIMIT": "30",
        "AUTH_RATE_WINDOW_SECONDS": "60",
        "POSTGRES_PASSWORD": token_hex(32),
        "APP_DB_PASSWORD": token_hex(32),
        "IDENTITY_DB_PASSWORD": token_hex(32),
    }
    content = "".join(f"{key}={value}\n" for key, value in defaults.items())
    try:
        with destination.open("x", encoding="utf-8", newline="\n") as output:
            output.write(content)
    except FileExistsError:
        current = destination.read_text(encoding="utf-8")
        existing = {
            line.split("=", 1)[0].strip()
            for line in current.splitlines()
            if "=" in line and not line.lstrip().startswith("#")
        }
        missing = {key: value for key, value in defaults.items() if key not in existing}
        if not missing:
            print("Local .env already contains all settings; it was not changed.")
            return
        with destination.open("a", encoding="utf-8", newline="\n") as output:
            if current and not current.endswith("\n"):
                output.write("\n")
            output.writelines(f"{key}={value}\n" for key, value in missing.items())
        print("Added missing local settings; existing values were preserved.")
    else:
        print("Created local .env with generated passwords. Do not commit it.")


if __name__ == "__main__":
    main()
