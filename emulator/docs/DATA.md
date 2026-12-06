# Збереження і читання історії

Завдання 4. Схема: [`functions/schema.sql`](../functions/schema.sql), запити: [`functions/common/store.py`](../functions/common/store.py), читання: [`functions/history.py`](../functions/history.py), база: [`infra/database.tf`](../infra/database.tf).

## База

Aurora PostgreSQL 17 Serverless v2, 0–2 ACU, з **RDS Data API**. Окрема від бази лабораторної 1: лаба 3 розгортається і видаляється незалежно. При 15 хв без запитів кластер засинає до 0 ACU і за обчислення не платимо; перший запит його будить (~15 с).

## Таблиці

```
sensors                                   measurements
──────────────────────────────            ─────────────────────────────────────────
sensor_id        text PK  ◄───────────────sensor_id      text  ┐ PK
drone_id         text                     measured_at    timestamptz ┘
sensor_type      text (enum check)        sensor_type, drone_id
unit             text                     value, unit           (СІ: м, В, м/с, Б)
first_seen_at    timestamptz              raw_value, raw_unit   (як прийшло: мм, мВ)
last_measured_at timestamptz              delta                 (з попереднім)
last_value       double                   status ok|warning|anomaly, flags jsonb
last_status, last_flags                   lat, lon
last_lat, last_lon, last_object_key       object_key            (камера)
                                          extra jsonb           (специфічне для типу)
                                          mavlink jsonb         (msg, sysid, compid, seq)
                                          transport, source_message_id, processed_at

індекси: PK (sensor_id, measured_at)  — історія + ідемпотентність
         (drone_id, measured_at DESC) — усе по дрону
         (measured_at DESC) WHERE status <> 'ok' — стрічка аномалій
```

### Одна таблиця з полем типу

| | Одна таблиця (обрано) | Таблиця на тип |
| --- | --- | --- |
| Запит історії | один, той самий для всіх типів | `history` має знати, яку таблицю читати |
| «Усе по дрону», «всі аномалії» | один `SELECT` | `UNION ALL` по таблицях |
| Новий тип датчика | рядок у `CHECK` | нова таблиця, міграція, зміни в коді |
| Специфічні поля | `extra jsonb` (без строгих типів) | окремі колонки з типами й обмеженнями |
| Розмір і обслуговування | одна велика таблиця | кілька менших, окремі індекси/партиції |

Значення всіх типів — одне число з одиницею, а відмінності (струм батареї, курс, номер знімка) не беруть участі у фільтрах, тож вони в `extra`. Якщо дані ростимуть, таблицю розбивають партиціями за часом (`PARTITION BY RANGE (measured_at)`), а не за типом.

`sensors` — це довідник і «останній стан» одночасно: екран Missions читає 12 рядків замість `DISTINCT ON` по всій історії.

### Індекс для історії

Первинний ключ `(sensor_id, measured_at)` — B-tree, який точно відповідає запиту:

```sql
WHERE sensor_id = :id AND measured_at BETWEEN :from AND :to ORDER BY measured_at DESC LIMIT :n
```

Postgres іде по індексу від `:to` назад і зупиняється після `:n` рядків — без сортування й без читання зайвого.

## Запит історії

`GET /sensors/{sensor_id}/history?from=…&to=…&limit=…[&source=rds|dynamodb]`

- `from`, `to` — ISO 8601; за замовчуванням остання година; вікно ≤ 7 діб; `from ≤ to`.
- `limit` — 1…1000, за замовчуванням 100.
- `source` — `rds` (оброблені, Aurora) або `dynamodb` (сирі, [NOSQL.md](NOSQL.md)).
- Відповідь — масив від новіших до старіших; для камери додано `image_url` (підписаний, 10 хв).
- `400` — неправильні параметри, `503` + `Retry-After` — база прокидається.

```bash
curl -s "$API/sensors/uav-02-altitude/history?from=2026-12-06T16:15:00Z&to=2026-12-06T16:16:56.903Z&limit=2"
```

```json
[
  {
    "sensor_id": "uav-02-altitude", "sensor_type": "altitude", "drone_id": "uav-02",
    "value": 120.061, "unit": "m", "raw_value": 120061.0, "raw_unit": "mm", "delta": -0.3,
    "status": "anomaly", "flags": ["above_ceiling"], "object_key": null,
    "measured_at": "2026-12-06T16:16:56.903Z",
    "location": {"lat": 50.385165, "lon": 30.6207811},
    "extra": {"climb_ms": -3.0, "alt_msl_m": 300.061, "heading_deg": 153.58, "ground_speed_ms": 9.85}
  },
  {
    "sensor_id": "uav-02-altitude", "sensor_type": "altitude", "drone_id": "uav-02",
    "value": 120.181, "unit": "m", "raw_value": 120181.0, "raw_unit": "mm", "delta": -0.3,
    "status": "anomaly", "flags": ["above_ceiling"], "object_key": null,
    "measured_at": "2026-12-06T16:16:56.854Z",
    "location": {"lat": 50.3851681, "lon": 30.6207787},
    "extra": {"climb_ms": -3.0, "alt_msl_m": 300.181, "heading_deg": 153.58, "ground_speed_ms": 9.92}
  }
]
```

`GET /sensors` — останній вимір кожного датчика (для екрана Missions).

Читання не вимагає ключа: дані лише для перегляду, ключ у браузері був би публічним однаково. Захист від зловживань — throttling етапу (20 rps на маршрут) і `limit ≤ 1000`.

## Як функція підключається до бази

Функції **не відкривають TCP-з'єднань** і не живуть у VPC. Кожен SQL — HTTPS-виклик `rds-data:ExecuteStatement` / `BatchExecuteStatement` з ARN кластера і ARN секрету:

1. Пароль генерує RDS (`manage_master_user_password`) і тримає в Secrets Manager; у коді, змінних і state його немає.
2. Роль функції має `rds-data:*Statement` на цей кластер і `secretsmanager:GetSecretValue` на цей секрет — більше нічого.
3. Data API бере секрет, тримає пул з'єднань до кластера на своєму боці і повертає результат JSON-ом (`formatRecordsAs=JSON`).
4. Кластер у приватних підмережах без маршрутів, security group без вхідних правил: мережею до нього не дістатися взагалі.

Обробник пише пачку трьома викликами: попередні значення (один `SELECT` з `jsonb_to_recordset` + `LATERAL`), `BatchExecuteStatement` для `sensors`, `BatchExecuteStatement` для `measurements`. Якщо кластер на паузі, `DatabaseResumingException` повторюється з затримкою до 20 с (міграція — 90 с), далі пачка повертається в чергу.

## Чому кількість з'єднань — обмеження для serverless

- Кожне середовище виконання Lambda — окремий процес зі своїм з'єднанням (або пулом). При сплеску з'являються десятки-сотні середовищ, кожне відкриває з'єднання.
- PostgreSQL на кожне з'єднання тримає окремий процес (кілька МБ RAM); `max_connections` залежить від пам'яті інстансу — у малих інстансів це десятки-сотні.
- Середовища живуть хвилини після останнього виклику і тримають з'єднання відкритими: база бачить «зомбі»-з'єднання, а нові отримують `too many connections`.
- TLS + автентифікація на кожен холодний старт додає затримку.

Рішення:

| Рішення | Тут |
| --- | --- |
| HTTP-доступ без з'єднань (Data API, Aurora Serverless) | **так** |
| Обмежити паралельність споживача | `maximum_concurrency = 4` у event source mapping |
| Пакетна обробка | 50 повідомлень = 3 запити |
| Пул-посередник (RDS Proxy, PgBouncer) | не потрібен з Data API; потребував би VPC і NAT/ендпоінтів для функцій |
| З'єднання поза handler (перевикористання теплим середовищем) | клієнти `boto3` створюються один раз на середовище |
