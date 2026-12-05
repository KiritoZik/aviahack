# ArcticFlow

ArcticFlow помогает диспетчеру отследить исполнение плана северного завоза, оценить риск для поставки и сравнить варианты корректировки. Текущий репозиторий содержит запускаемый каркас. Экран показывает сценарии, загруженные в PostgreSQL. Следующая задача команды — первый сквозной сценарий от снимка плана до варианта доставки.

## Быстрый запуск

Нужны Docker Engine или Docker Desktop с Compose и свободный локальный порт 8080. При первой сборке требуется доступ к реестрам образов и пакетов.

```sh
docker compose up --build --wait
./scripts/smoke.sh
```

- [Приложение](http://127.0.0.1:8080/)
- [Интерактивная документация API](http://127.0.0.1:8080/api/docs) · [OpenAPI JSON](http://127.0.0.1:8080/api/openapi.json)
- [Каталог сценариев](http://127.0.0.1:8080/api/v1/scenarios)

Compose запускает PostgreSQL 17, выполняет миграции Alembic и загружает учебный каталог, запускает FastAPI и отдаёт React-сборку через Nginx. HTTP API и приложение работают с одного адреса. PostgreSQL и FastAPI доступны через сеть Compose. После скачивания и сборки образов обычный перезапуск демонстрации обходится без загрузки пакетов. Интерактивная страница Swagger UI использует CDN; JSON-схема доступна локально.

Для другого порта выполните `ARCTICFLOW_PORT=8081 docker compose up --build --wait`. Постоянные значения можно задать в `.env` по примеру `.env.example`. Системные параметры PostgreSQL и пароль применяются при создании пустого тома. Они предназначены для локальной разработки с привязкой HTTP к loopback. После правок повторите команду запуска. `docker compose down` остановит сервисы и сохранит том базы. Для диагностики используйте `docker compose ps -a` и `docker compose logs db migrate backend frontend`.

## Где что лежит

| Путь | Что здесь искать |
|---|---|
| [apps/api/arcticflow](apps/api/arcticflow/) | HTTP в `api/`, каталог и загрузка в `monitoring/`. |
| [packages/forecast](packages/forecast/) и [packages/logistics](packages/logistics/) | Прогноз Кати и вычисления Искандера. |
| [apps/api/alembic](apps/api/alembic/) | Версии схемы PostgreSQL. Первая миграция создаёт каталог сценариев. |
| [apps/web/src](apps/web/src/) | Экран каталога и клиент REST API. |
| [contracts](packages/contracts/) и [data/synthetic](data/synthetic/) | Описание обмена между компонентами и входные данные демонстрации. Сейчас в данных есть каталог сценариев. |
| [compose.yaml](compose.yaml) и [scripts](scripts/) | Запуск стека и сквозная проверка каталога. |
| [docs](docs/) и [ArcticFlow_v0.4](docs/ArcticFlow_v0.4/) | В первом каталоге смотрите текущую готовность команды, во втором — спецификацию, архитектуру и материалы исследования. |

Результаты проверки и границы текущего каркаса собраны в [аудите репозитория](REPOSITORY_AUDIT.md).

## Разработка в команде

Начните с [памятки по ролям](START_HERE.md) и [открытых решений первой итерации](docs/DEVELOPMENT_READINESS.md). Ветки, PR и порядок интеграции описаны в [правилах команды](CONTRIBUTING.md). Форматы обмена приведены в [контрактах](packages/contracts/README.md). Инструкции Codex находятся в [AGENTS.md](AGENTS.md).

В [материалах аудита v0.4](docs/ArcticFlow_v0.4/AUDIT_REPORT.md) сохранено обоснование модели. Свежие решения о PostgreSQL, React и Compose отражены в [журнале решений](docs/ArcticFlow_v0.4/DECISIONS.md). PDF v0.4 зафиксировал состояние исходного аудита.
