# Северный Альянс · перепланирование по промеру

Учебный сценарий рассматривает общий речной рейс на Яне по участку № 1399. Новый промер запускает повторный расчёт по тому же манифесту. Суда, загрузка, ставки и промер упражнения имеют учебное происхождение. Откройте «Перепланирование». Система загрузит расчёт при 104 см. Укажите другую глубину и нажмите «Пересчитать». В разделе «Журнал перевозчика» диспетчер с ключом пилота может сохранить промер, решение и акт приёмки.

## HTTP

Базовый путь `/api/v1/carrier`. Даты передаются с часовым поясом и возвращаются в UTC. Глубина и осадка выражены в сантиметрах, масса в кг, объём в м³, стоимость в рублях. Ответы и обязательность полей описаны в `/api/openapi.json`. [HTTP-модели](../apps/api/arcticflow/monitoring/carrier_replay.py) · [Модели расчёта](../packages/contracts/event_replan.py)

| Метод и путь | Вход | Результат |
|---|---|---|
| `GET /demo` | — | Название, `as_of`, учебный `observation` и рассчитанный `preview` |
| `POST /preview` | Промер и необязательный `as_of` в строке запроса. По умолчанию используется `known_at` промера | `as_of`, `event`, расчёты `before` и `after` в режиме просмотра |
| `POST /events` | Промер | Записанное событие с `id` |
| `POST /snapshots` | `as_of`, необязательный `event_id` | Зафиксированный срез с `id`, `revision`, `source_revision`, `policy_version` и `resource_revision` |
| `POST /planning-runs` | `snapshot_id` | Расчёт с `id`, `snapshot_id` и `preview` |
| `GET /planning-runs/{id}` | ID расчёта | Ранее сохранённый результат |
| `POST /decisions` | `planning_run_id`, `strategy` из сохранённого сравнения, `reason` | Запись выбора диспетчера с `id` |
| `POST /execution-events` | `decision_id`, `lot_id`, `accepted_kg`, `occurred_at`, `published_at`, `known_at`, `source_ref` | Запись факта приёмки с `id` |

Первые два вызова доступны для учебного просмотра. Сохранение и чтение записей расчёта требуют Bearer-ключ пилота. Для локального Compose ключ доступен через `docker compose exec -T backend cat /var/lib/arcticflow/pilot/token`.

Промер содержит `observed_at`, `published_at`, `known_at`, `source_ref` и `depth_cm`. Допустима последовательность `observed_at ≤ published_at ≤ known_at`. Промер может повлиять на расчёт лишь при `known_at ≤ as_of`. Ответ о промере добавляет `id`, `segment`, `origin_class: "synthetic"`, `availability_basis: "replay_clock"` и `received_at`. У предварительного просмотра `received_at` равен `null`, у зарегистрированной записи это серверное время приёма данных. При отсутствии `event_id` срез опирается на последнюю доступную запись. Если указанный промер появится позже `as_of`, срез использует последнюю запись, которую уже можно было знать.

Запись решения добавляет `id`, `snapshot_id`, `origin_class`, `actor`, сценарное `as_of`, серверное `decided_at` и выбранный `plan`. Фактическая приёмка записывается отдельным событием по партии и добавляет `id`, `kind: "final"`, `origin_class`, `availability_basis`, `actor` и `received_at`. К моменту акта должны начаться рейсы, на которых назначена принятая масса. В последующих срезах акт уменьшает остаток партии с момента `known_at`.

Неверный ключ даёт `401`, отсутствующая связанная запись — `404`. Конфликт сохранённого события, устаревший расчёт, непогашенное назначение манифеста и превышение массы приёмки дают `409`. Несогласованные даты и недоступная стратегия дают `422`. Повтор той же операции с теми же данными возвращает прежнюю запись.

## Сравнение

`before` и `after` содержат исходный план `baseline`, варианты `plans` и проверки судов `trips`. `baseline` сохраняет утверждённые места в пределах доступной загрузки. Остальные политики соблюдают общий максимально достижимый порог по приоритетам I и II (`hard_floor_kg`). `critical` максимизирует загрузку оставшихся категорий, `direct_cost` минимизирует транспортные затраты, `total_cost` минимизирует сумму транспортных затрат и учебной оценки остатка.

План возвращает массу к сроку `delivered_kg`, дефицит приоритета I `critical_shortfall_kg`, общий остаток `remaining_kg`, прямые затраты `direct_cost_rub`, оценку остатка `shortfall_cost_rub`, сумму `total_cost_rub`, самый ранний из рубежей мобилизации `latest_start` и последнюю приёмку `acceptance_at`. У каждого перемещения `moves` перечислены `assignments` по партиям, масса, объём и расчётная осадка. `rows` содержат доставленную массу, остаток и причины каждой партии. У `trips` отдельные статус, источник и `max_kg`, равный `null` при неизвестной грузоподъёмности по условиям прохода.

Расчёт перебирает варианты загрузки двух судов с шагом массы из исходного манифеста. Допустимая загрузка зависит от глубины с подкильным запасом, вместимости по массе и объёму, грузовой совместимости, окна, подхода и чужих броней. В сценарии осадка линейно меняется между заданными осадками порожнем и при полной загрузке. Стоимость остатка задана учебными ставками по приоритету. Подтверждение доставки требует отдельного акта. [Учебные параметры](../packages/logistics/routing/event_replan_fixture.py)

## Пример на локальном запуске

```sh
carrier_api='http://127.0.0.1:8080/api/v1/carrier'
carrier_demo=$(curl -fsS "$carrier_api/demo")
carrier_observation=$(printf '%s\n' "$carrier_demo" | jq -c '.observation')
curl -fsS "$carrier_api/preview" \
  -H 'Content-Type: application/json' --data "$carrier_observation" |
  jq '{as_of, baseline_before: .before.baseline.delivered_kg,
    baseline_after: .after.baseline.delivered_kg,
    plans: [.after.plans[] | {strategy, delivered_kg, critical_shortfall_kg, remaining_kg, direct_cost_rub, total_cost_rub}]}'
```

Учебный промер снижает глубину с 135 до 104 см. Он сделан 22.09.2026 в 03:00 UTC, опубликован в 03:15 и доступен к срезу в 03:30. Сценарий задаёт его действие до конца последнего перехода. Шаг загрузки равен 500 кг, запас под килем — 10 см. Утверждённые места перевозят по расчёту 9 т до промера и 4 т после него. Вариант после промера отправляет 4 т на общем судне и 4 т независимым резервом. Вся критическая партия на 8 т укладывается в срок, 7 т остальных категорий остаются. Мобилизация первого судна до 22.09 04:00 UTC, последняя приёмка 24.09 06:00 UTC. Учебная оценка остатка использует 300, 90 и 20 ₽/кг для приоритетов I, II и III.

| Вариант | К сроку, т | Критический дефицит, т | Остаток, т | Перевозка, ₽ | С учётом учебной оценки остатка, ₽ |
|---|---:|---:|---:|---:|---:|
| Исходное распределение до промера | 9 | 4 | 6 | 171 000 | 1 481 000 |
| Перепланирование до промера | 9 | 0 | 6 | 171 000 | 501 000 |
| Исходное распределение после промера | 4 | 4 | 11 | 101 000 | 1 721 000 |
| Перепланирование после промера | 8 | 0 | 7 | 169 000 | 589 000 |

Чтобы проверить сценарий 93 см на тех же временах и участке, замените глубину в данных для просмотра:

```sh
printf '%s\n' "$carrier_observation" | jq '.depth_cm = 93' |
  curl -fsS "$carrier_api/preview" -H 'Content-Type: application/json' --data-binary @- |
  jq '.after.plans[] | select(.strategy == "critical") | {delivered_kg, critical_shortfall_kg, remaining_kg, direct_cost_rub, total_cost_rub, latest_start, acceptance_at}'
```

В этом варианте резерв перевозит 1 т, дефицит приоритета I составляет 7 т, общий остаток — 14 т. Прямые затраты 35 000 ₽, сумма с оценкой остатка — 2 555 000 ₽. Мобилизация до 23.09 08:00 UTC, расчётная приёмка 24.09 06:00 UTC.

Сохранение того же промера и запуска в учебном журнале:

```sh
carrier_token=$(docker compose exec -T backend cat /var/lib/arcticflow/pilot/token)
carrier_post() {
  curl -fsS "$carrier_api/$1" -H "Authorization: Bearer $carrier_token" \
    -H 'Content-Type: application/json' --data "$2"
}
carrier_event_id=$(carrier_post events "$carrier_observation" | jq -er '.id')
carrier_as_of=$(printf '%s\n' "$carrier_demo" | jq -er '.as_of')
carrier_snapshot=$(jq -nc --arg at "$carrier_as_of" --arg event "$carrier_event_id" '{as_of: $at, event_id: $event}')
carrier_snapshot_id=$(carrier_post snapshots "$carrier_snapshot" | jq -er '.id')
carrier_run=$(jq -nc --arg snapshot "$carrier_snapshot_id" '{snapshot_id: $snapshot}')
carrier_run_id=$(carrier_post planning-runs "$carrier_run" | jq -er '.id')
carrier_decision=$(jq -nc --arg run "$carrier_run_id" \
  '{planning_run_id: $run, strategy: "critical", reason: "Сохранить критическую партию"}')
carrier_decision_id=$(carrier_post decisions "$carrier_decision" | jq -er '.id')

carrier_acceptance=$(jq -nc --arg decision "$carrier_decision_id" '{
  decision_id: $decision, lot_id: "yana-food-lot-v1", accepted_kg: 8000,
  occurred_at: "2026-09-24T06:00:00Z", published_at: "2026-09-24T06:10:00Z",
  known_at: "2026-09-24T06:10:00Z", source_ref: "Учебный акт приёмки от 24.09"
}')
carrier_post execution-events "$carrier_acceptance"
```
