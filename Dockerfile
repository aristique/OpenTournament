FROM python:3.13.18-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 app
COPY services ./services
COPY alembic.ini identity-alembic.ini team-alembic.ini registration-alembic.ini chat-alembic.ini match-alembic.ini notification-alembic.ini ./
USER app
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "services.tournament_service.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
