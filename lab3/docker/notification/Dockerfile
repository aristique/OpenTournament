FROM python:3.13.18-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 app
COPY services/__init__.py services/
COPY services/common services/common
COPY services/notification_service services/notification_service
COPY notification-alembic.ini ./
USER app
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "services.notification_service.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
