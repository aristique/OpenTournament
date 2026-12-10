# OpenTournament · лабораторная №3

OpenTournament обслуживает каталог игр, турнирные заявки, команды, сетку матчей, чаты и уведомления. Лабораторная добавляет варианты развёртывания существующего приложения. Базовая ревизия — `c53ed4235fe8642fc778dad40f22a3d8501f424b`.

## Подготовка на Linux

Установите Git, Python 3, curl, Docker Engine с Compose v2, kubectl и Minikube. Для профиля выделяются 4 CPU и 6144 МиБ памяти. Нужен доступ к реестрам образов и индексу Python-пакетов. Убедитесь, что `docker info` работает от вашего пользователя. Другие ОС не проверялись.

Сохраните bundle в текущий каталог, затем выполните:

```sh
git clone https://github.com/aristique/OpenTournament.git
cd OpenTournament
git bundle verify ../OpenTournament-lab3.bundle
git fetch ../OpenTournament-lab3.bundle refs/heads/lab3/containers-and-kubernetes:refs/heads/lab3/containers-and-kubernetes
git switch lab3/containers-and-kubernetes
```

## Архитектура

Браузер и curl обращаются к Nginx на порту 8080 хоста. Он отдаёт web-интерфейс, передаёт публичные API-запросы в FastAPI и закрывает маршруты /internal/. В кластере Nginx разрешает имена ClusterIP Services через DNS Pod при старте. Все приложения слушают TCP 8000.

| Service | Ответственность |
|---|---|
| identity | Аккаунты, сессии, друзья |
| team | Состав команд и приглашения |
| tournament | Каталог игр, турниры, управление этапами |
| registration | Заявки, решения и допуск |
| match | Сетка, результаты и исправления |
| chat | Личные и командные сообщения |
| notification | Уведомления по событиям |

Каждый backend получает собственную роль и базу на одном PostgreSQL. Внутренние синхронные запросы идут по HTTP, например team обращается к identity. RabbitMQ доставляет события о матчах, решениях по заявкам и завершении турниров. Разделение PostgreSQL по логическим базам позволяет мигрировать схемы отдельно, сохраняя скромные требования к стенду. У PostgreSQL и брокера отдельные PVC. Один экземпляр каждого означает перерыв в обслуживании при его перезапуске.

Семь Dockerfile используют общий базовый slim-образ, кешируемый слой зависимостей, отдельный контекстный фильтр и UID 10001. В каждый образ копируются общий Python-код, один сервис и его конфигурация Alembic. Миграция запускается тем же образом с другой командой. Основной процесс задан в exec-форме CMD. Исходный набор фиксированных версий зависимостей сохранён.

## Compose

Из корня проекта:

```sh
./lab3/compose.sh up --build -d
./lab3/compose.sh ps -a
./lab3/compose.sh logs --tail=30 web tournament
```

Дождитесь успешного завершения init/migrate и состояния healthy у приложений. Откройте http://127.0.0.1:8080 и выполните запросы ниже. Остановите Compose перед пробросом того же порта из Kubernetes командой `./lab3/compose.sh down`. Именованные тома сохраняются.

## Настройки и Kubernetes

Скрипты создают локальный .env с помощью генератора проекта. Сохраните его при повторных запусках с теми же томами. Бизнес-сервисы получают адреса DNS и параметры подключения через ConfigMap settings, а нужные пароли и межсервисные токены — через отдельные ссылки на ключи Secret credentials. Secret создаётся локально во время запуска. Значения .env не входят в поставку. Адрес браузера по умолчанию — именно http://127.0.0.1:8080, он также используется для проверки Origin.

```sh
./lab3/deploy.sh
k() { kubectl --context opentournament-lab3 -n opentournament "$@"; }
k get pods,services,deployments
k get jobs,pvc
k logs deployment/team --tail=20
k port-forward service/web 8080:8000
```

Оставьте port-forward работать. В другом терминале выполните API-проверки. Скрипт строит образы внутри отдельного профиля Minikube, создаёт namespace, конфигурацию, хранилища и инфраструктуру, ждёт готовности PostgreSQL и RabbitMQ, затем завершения шести задач создания БД и семи миграций. После этого запускаются приложения и gateway. Requests резервируют ресурсы при планировании, limits ограничивают потребление. /health проверяет живой процесс, /ready использует штатную проверку готовности сервиса. Неуспешная readiness исключает Pod из готовых адресов Service. Повторные сбои liveness вызывают перезапуск контейнера.

## API и защита

Подходят для Compose и проброса Kubernetes. Первые два GET возвращают JSON каталога и турниров. Третий проверяет ответ Identity для гостя (ожидается 401). Заголовок X-Request-ID можно сопоставить с логами gateway.

```sh
curl -fsSi http://127.0.0.1:8080/api/v1/games
curl -fsSi http://127.0.0.1:8080/api/v1/tournaments
curl -si http://127.0.0.1:8080/api/v1/auth/session
```

Для демонстрации выбрана team: составы хранятся в PostgreSQL, репликам доступна одна база. В новом терминале определите функцию k, как выше. Откройте наблюдение `k get pods -l app=team -w` в отдельном окне:

```sh
k scale deployment/team --replicas=3
k rollout status deployment/team
k get pods -l app=team -o wide
victim=$(k get pods -l app=team -o jsonpath='{.items[0].metadata.name}')
k delete pod "$victim"
k rollout status deployment/team
k get pods -l app=team -o custom-columns=NAME:.metadata.name,UID:.metadata.uid,READY:.status.containerStatuses[0].ready
k logs deployment/web --tail=20
k scale deployment/team --replicas=1
```

Сравните имена и UID до и после удаления. ReplicaSet поддерживает указанное Deployment число экземпляров. Service сохраняет адрес при замене Pod. Для остановки стенда используйте `minikube stop -p opentournament-lab3`. При ошибке смотрите `k get events --sort-by=.metadata.creationTimestamp`, `k describe pod ИМЯ` и `k logs job/ИМЯ`.

## Фактические проверки и выводы

| Проверка в облачной Linux-среде | Результат |
|---|---|
| Compose v2.39.4, пользовательский скрипт с COMPOSE_BIN, config -q и config --services | Валидная конфигурация, 23 позиции с учётом разовых задач |
| Тот же скрипт, up --build -d | Ошибка подключения к unix:///var/run/docker.sock. Контейнеры не запущены |
| deploy.sh | minikube отсутствует. Также отсутствуют Docker/Podman, containerd, kind/k3d, KVM, cgroup и готовый kubeconfig |
| Строгие JSON-схемы Kubernetes v1.32.0 | Прошли 10 Deployment, 10 Service, 13 Job, 3 ConfigMap, 2 PVC и 1 Namespace |
| Python | Синтаксический разбор файлов services прошёл |

По сравнению с исходным Dockerfile каждый backend включает один прикладной пакет вместо семи. Измерение размера готовых образов требует сборки. Одноразовые операции Compose представлены в Kubernetes явными Job. Данные о задержке API, реальном числе Ready Pod, замене Pod, размерах образов и времени старта в облаке получить не удалось. Эти показатели и запросы выше следует зафиксировать на Linux-стенде с работающим движком. Для сравнения размеров после сборки выполните `docker image ls 'opentournament/*'`.
