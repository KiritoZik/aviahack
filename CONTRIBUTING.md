# Правила разработки ArcticFlow

[Запуск и первый показ](README.md) · [Состояние модулей и владельцы](docs/DEVELOPMENT_READINESS.md) · [Приёмка на карте](docs/DISPATCH_ACCEPTANCE.md)

## Ветки

Команда собирает текущую разработку в `develop`. Для выпуска проверяет сквозной сценарий на этой ветке и открывает отдельный PR из `develop` в `main`. В `main` хранятся готовые версии продукта.

| Участник | Постоянная ветка | Зона |
|---|---|---|
| Софа | `role/api` | `apps/api/`, интеграция и контракты |
| Даня | `role/web` | `apps/web/` |
| Катя | `role/forecast` | `packages/forecast/` |
| Искандер | `role/logistics` | `packages/logistics/` |

Каждый ведёт свою ветку и открывает из неё PR в `develop` на очередную законченную задачу. После объединения базового каркаса и после каждого следующего PR подтяните `origin/develop` в свою ветку. Сохраняйте ветку для следующей задачи.

## Pull request

Откройте PR в `develop` и своими словами напишите, что изменилось и как это проверили. Попросите одного коллегу посмотреть изменения. Если затронули чужой модуль, позовите его владельца.

Конфликты автор разбирает в рабочей ветке вместе с владельцем затронутого кода. После проверки и одобрения объедините PR через Create a merge commit.

## Контракты и порядок интеграции

Изменение [формата обмена](packages/contracts/README.md) согласуйте с Софой, Даней и владельцами затронутых вычислений. В одном PR обновите схему, DTO, типы клиента, примеры и проверки. Укажите ID, единицы, UTC, `known_at/as_of`, происхождение, поздний вход, неизвестное значение и ожидаемый результат. [Контрольный пример](data/fixtures/decision-early.json).

Для v1 добавляйте совместимые необязательные поля. Для несовместимого изменения выпустите новую версию. Схему опубликованной базы расширяйте новой миграцией.

## Отдельный экземпляр

Для проверки ветки разработки с нуля используйте `git clone --branch develop --single-branch https://github.com/KiritoZik/aviahack.git` и перейдите в `aviahack`. Следующие команды для sh или bash создают отдельную базу и выбирают свободный порт. Применяйте их из корня проекта в одном терминале.

```sh
export COMPOSE_PROJECT_NAME="af-check-$(date +%s)-$$" ARCTICFLOW_PORT=0
docker compose up --build --wait
./scripts/smoke.sh
docker compose port frontend 80
```

В ссылках из README замените `127.0.0.1:8080` на напечатанный адрес. После проверок выполните `docker compose down` в том же терминале. Тома сохранятся. Для повторного запуска с теми же данными используйте прежнее имя проекта.

Для постоянных локальных параметров есть [пример `.env`](.env.example). Учётные данные PostgreSQL применяются при создании тома. Список сценариев доступен по `/api/v1/scenarios`, описание API — по `/api/openapi.json` на том же адресе.

## Проверки перед объединением

Для изменений кода, данных или сборки пройдите запуск и smoke выше. В PR укажите результат и конкретный проверенный сценарий. Для документации проверьте ссылки, регистр путей и изменённые команды. Дождитесь [проверок CI](.github/workflows/check.yml).

- [Проверка эталонов в Docker](docs/defense/11-evidence-index.md#проверка-в-docker) использует образ запущенного API.
- `./scripts/check-replanning.sh` проверяет два коридора, конфликты брони и приёмку. `./scripts/check-upgrade.sh` проверяет перенос заполненной базы версии 0007. Оба скрипта используют свои временные проекты.
- Для тестов Python создайте виртуальное окружение Python 3.12 и установите зависимости, как в CI.

```sh
python -m pip install --require-hashes -r apps/api/requirements.lock
python -m pip install httpx2==2.18.0
PYTHONPATH=apps/api:packages python -m unittest discover -s tests -v
```

### Проверка диспетчерской в Chromium

Нужны Node.js, npm и отдельный экземпляр с чистой базой. Запускайте в терминале, где заданы `COMPOSE_PROJECT_NAME` и `ARCTICFLOW_PORT`. Проверки записывают учебные решения и акты, проходят карту, сезонные ограничения, возврат из истории и экспорт.

```sh
test_tools=$(mktemp -d)
npm install --prefix "$test_tools" playwright@1.58.2
"$test_tools/node_modules/.bin/playwright" install chromium
NODE_PATH="$test_tools/node_modules" node tests/browser_replanning.cjs
NODE_PATH="$test_tools/node_modules" node tests/browser_seasonal.cjs
```
