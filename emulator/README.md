# Лабораторна робота №3 — телеметрія дронів на serverless

Флот дронів-розвідників JmilDrones звітує телеметрію за протоколом **MAVLink v2** через **HTTPS** або **MQTT** (AWS IoT Core). Приймання, обробка і читання — лише керовані сервіси AWS і функції Lambda; постійно працює тільки емулятор. Дрони лише звітують — каналу керування немає.

Результат видно на сторінці **Missions** сайту (`/missions`): флот, карта з треком, графіки висоти/батареї/швидкості з аномаліями, останній знімок камери.

- Публічна адреса приймача: `terraform -chdir=infra output -raw ingest_url` → `https://<api-id>.execute-api.eu-central-1.amazonaws.com/v1/telemetry` (створюється при `apply`, видаляється після захисту)
- MQTT: `terraform -chdir=infra output -raw mqtt_endpoint`, порт 8883, топік `jmil/drones/<дрон>/telemetry`

## Архітектура

```
emulator ─HTTPS─► API Gateway (ключ, JSON-схема) ─┐
         ─MQTT──► IoT Core (X.509, topic rule) ───┴─► SQS ─► Lambda processor ─► Aurora Serverless v2 (Data API)
                                                    │                         └► DynamoDB (сирі), S3 HeadObject
                                                    └─► DLQ ─► alarm
emulator ─POST /uploads─► Lambda uploads ─► presigned POST ─► S3
Missions / curl ─GET /sensors[/{id}/history]─► API Gateway ─► Lambda history ─► Aurora | DynamoDB (+ presigned GET)
```

Детально: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Структура

```
emulator/
  drone/            емулятор: drone_emulator/ (політ, MAVLink, HTTP/MQTT, камера), dev_receiver.py, Dockerfile
  functions/        Lambda: processor, history, uploads, migrate; common/ (MAVLink-декодер, правила, Data API); schema.sql; tests/
  infra/            Terraform: API Gateway, IoT Core, SQS+DLQ, Lambda, Aurora, DynamoDB, S3, alarms; schemas/telemetry.json
  scripts/          emulator-env.sh (.env і сертифікати з outputs), dlq.sh
  docs/             ARCHITECTURE, INGEST, PROCESSING, DATA, DLQ, NOSQL, BLOB
client/src/pages/MissionsPage.jsx   екран Missions (основний сайт)
```

## Завдання

| Завдання | Де |
| --- | --- |
| 1. Емулятор | [`drone/`](drone/README.md): 3 типи датчиків × N дронів, інтервали 20–100 мс з конфігурації, лічильники в журналі, Dockerfile |
| 2. Приймання в чергу | API Gateway → SQS без функції, ключ, JSON-схема, `202`/`400`; + MQTT через IoT Core — [INGEST.md](docs/INGEST.md) |
| 3. Обробка функціями | диспетчер за `sensor_type`, перевірка кадру MAVLink, одиниці, діапазони, відхилення, аномалії, ідемпотентність — [PROCESSING.md](docs/PROCESSING.md) |
| 4. Збереження і історія | Aurora Serverless v2 + Data API, `GET /sensors/{id}/history` — [DATA.md](docs/DATA.md) |
| 5*. DLQ | 3 спроби → DLQ, alarm, демо `--poison` — [DLQ.md](docs/DLQ.md) |
| 6*. NoSQL | DynamoDB `sensor_id` + `measured_at`, `?source=dynamodb` — [NOSQL.md](docs/NOSQL.md) |
| 7*. Камера + S3 | presigned POST/GET — [BLOB.md](docs/BLOB.md) |

## Розгортання

Потрібні Terraform ≥ 1.10, AWS CLI з профілем, Docker (або Python 3.12+). Бюджет зі сповіщенням — з лабораторної 1 ([`infra/bootstrap`](../infra/bootstrap)).

```bash
cd emulator
export AWS_PROFILE=<профіль>
cp infra/terraform.tfvars.example infra/terraform.tfvars   # alert_email
terraform -chdir=infra init
terraform -chdir=infra apply            # ~10 хв, найдовше — Aurora
terraform -chdir=infra output migration_result   # {"applied": 4}
```

Секрети не потрапляють у репозиторій: пароль бази генерує RDS (Secrets Manager), ключ API і ключі сертифікатів — лише в state і в git-ignored `drone/.env`, `drone/certs/`.

Екран Missions: змінна GitHub `MISSIONS_API_URL` для CI фронтенду або локально

```bash
gh variable set MISSIONS_API_URL --body "$(terraform -chdir=emulator/infra output -raw api_url)"
VITE_MISSIONS_API_URL=$(terraform -chdir=emulator/infra output -raw api_url) npm --prefix client run dev
```

## Демонстрація (5–10 хв)

```bash
scripts/emulator-env.sh http                     # або mqtt
docker build -t jmil-drone-emulator drone
docker run --rm --user "$(id -u)" --env-file drone/.env -v "$PWD/drone/certs:/app/certs:ro" jmil-drone-emulator   # 600 с і зупинка

aws logs tail /aws/lambda/jmil-iot-processor --follow --format short       # обробка в реальному часі
API=$(terraform -chdir=infra output -raw api_url)
curl -s "$API/sensors" | jq '.[] | {sensor_id, value, unit, status, flags}'
curl -s "$API/sensors/uav-02-altitude/history?limit=5" | jq
curl -s "$API/sensors/uav-02-altitude/history?limit=5&source=dynamodb" | jq

docker run --rm --env-file drone/.env jmil-drone-emulator --duration 30 --poison 3 --invalid 2
scripts/dlq.sh count                             # через ~7 хв: 3 у DLQ
```

Наповнення бази без `psql` (через Data API):

```bash
aws rds-data execute-statement --resource-arn "$(terraform -chdir=infra output -raw db_cluster_arn)" \
  --secret-arn "$(terraform -chdir=infra output -raw db_secret_arn)" --database telemetry \
  --sql "SELECT sensor_type, status, count(*) FROM measurements GROUP BY 1, 2 ORDER BY 1, 2" --format-records-as JSON
```

## Тести

```bash
cd functions
pip install -r requirements-dev.txt
pytest                                   # декодер MAVLink (звірка з pymavlink), правила, обробник
docker run -d --rm --name emulator-pg -e POSTGRES_PASSWORD=pg -p 55432:5432 postgres:17-alpine
PG_DSN=postgresql://postgres:pg@localhost:55432/postgres pytest tests/test_sql.py   # справжній SQL
```

## Вартість

Орієнтовно, eu-central-1, без безкоштовного рівня, за **1 млн повідомлень** через HTTP (≈ 100 хв роботи емулятора з 3 дронами при 165 повідомл./с):

| Сервіс | Розрахунок | ≈ $ |
| --- | --- | --- |
| API Gateway REST | 1 млн запитів × $3.5/млн | 3.5 |
| SQS | 1 млн SendMessage + ~40 тис. Receive/Delete пачками | 0.4 |
| Lambda processor | 20 тис. викликів × ~0.4 с × 0.25 ГБ = 2 000 ГБ·с (arm64) | 0.03 |
| RDS Data API | ~60 тис. викликів | 0.02 |
| Aurora Serverless v2 | ~1 ACU × 1.7 год + сховище | 0.3 |
| DynamoDB | 1 млн записів (WRU) | 1.5 |
| **Разом** | | **≈ 6** |

Через MQTT замість API Gateway: IoT Core ≈ $1/млн повідомлень + правило ≈ $0.3 → ≈ $3.5 разом. Без DynamoDB-бонусу — ще −$1.5. Безкоштовний рівень покриває 1 млн запитів SQS, Lambda і API Gateway на місяць.

Найдорожче при забутих ресурсах — Aurora: на паузі (0 ACU) платимо лише за сховище, але кожен запит її будить. Після захисту:

```bash
terraform -chdir=infra destroy
```
