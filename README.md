# OpenTournament

Учебная платформа любительских турниров для лабораторной работы №2 по микросервисной архитектуре.

**Локально реализована T001: минимальный API сервиса турниров.** Остальные возможности общего ТЗ ещё не реализованы. По указанию пользователя изменения этого этапа сохраняются локально, без отправки на GitHub.

## Запуск текущего результата

Python 3.13, PowerShell, команды из корня проекта:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn services.tournament_service.app:app --host 127.0.0.1 --port 8000
```

Если окружение уже подготовлено, достаточно последней команды. Остановка — Ctrl+C.

- [Проверка работоспособности](http://127.0.0.1:8000/health/live) — 200, status=ok.
- [Каталог игр](http://127.0.0.1:8000/api/v1/games) — CS2, Dota 2, VALORANT.
- [Отдельная игра](http://127.0.0.1:8000/api/v1/games/cs2) — 200, данные CS2.
- [Неизвестная игра](http://127.0.0.1:8000/api/v1/games/unknown) — 404, game_not_found.
- [Swagger UI](http://127.0.0.1:8000/docs) — просмотр и выполнение запросов; OpenAPI находится на /openapi.json.

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m ruff check services tests
.\.venv\Scripts\python.exe -m ruff format --check services tests
```

Подробный [разбор кода и запуска T001](docs/tasks/T001-guide.md). Данные фиксированы в приложении; БД, Docker, авторизация и остальные требования полного сервиса лабораторной в T001 не добавляются.

Пользователем выбраны:

- Counter-Strike 2, Dota 2 и VALORANT;
- турниры на 4, 8, 16 или 32 команды;
- сетка с выбыванием после одного поражения и верхняя/нижняя сетки с возможным повтором гранд-финала;
- составы по пять игроков без запасных; BO1/BO3/BO5 с отдельным форматом обычных встреч и финала;
- шесть backend-микросервисов, локальный запуск и небольшой пользовательский интерфейс;
- баланс скорости, расхода ресурсов и понятности реализации.
- фиксируемая случайная жеребьёвка, вход с сохранением после обновления страницы и уведомления внутри приложения.

## Документация

- [Локальный список задач](docs/tasks/README.md)
- [Краткая финальная сверка объёма](docs/spec-review.md)
- [Полное техническое задание — проект для согласования](docs/specification.md)
- [Поэтапная разработка и обучение](docs/learning-plan.md)
- [Термины проекта](GLOSSARY.md)
- [Предлагаемая схема сервисов и владельцев данных](docs/architecture.md)
- [Исследование реальных интерфейсов](docs/frontend-reference-research.md)
- [Предлагаемый дизайн и UX](docs/design-brief.md)
- [Сохраняемый вход: технические варианты и компромиссы](docs/session-design-research.md)
- [Подтверждённый объём и открытые решения](docs/project-scope.md)
- [Требования методички](docs/requirements.md)
- [Существенные архитектурные решения](docs/adr/)
- [Сравнение backend-стеков](docs/backend-stack-research.md)
- [Сравнение инфраструктуры](docs/infrastructure-stack-research.md)
- [Правила турнирных сеток и источники](docs/tournament-rules-research.md)

Принятый backend-стек полного проекта: Python/FastAPI, PostgreSQL, RabbitMQ, REST, Docker Compose. В T001 проверены Python/FastAPI/Uvicorn и инструменты тестирования; версии закреплены в файлах зависимостей. PostgreSQL/RabbitMQ/Compose и frontend этим этапом не проверялись.

Реализация выполняется небольшими проверяемыми этапами с объяснением синтаксиса, архитектуры и упражнением на понимание. Критерий завершения — рабочие сценарии и способность автора объяснить их на защите.
