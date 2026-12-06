# Архітектура конвеєра

Флот дронів-розвідників шле телеметрію MAVLink. Дрони лише звітують: жодного каналу керування немає (IoT-політика не дає їм права підписки, HTTP API приймає дані тільки в один бік).

```
                         ┌──────────── HTTPS POST /telemetry (x-api-key) ────────────┐
 drone/ ─────────────────┤                                                           ▼
 3 дрони × 3 датчики     │                                 API Gateway (REST) ── JSON-schema ── 400
 + камера                │                                     │ AWS-інтеграція (без функції)
                         └── MQTT/TLS 8883 (X.509) ── IoT Core ─┤ topic rule
                                                                ▼
                                                SQS jmil-iot-telemetry ──(3 невдалі спроби)──► DLQ ──► CloudWatch alarm ──► SNS email
                                                                │ event source mapping, batch 50, ≤4 паралельно
                                                                ▼
                                                   Lambda processor (диспетчер за sensor_type)
                                    ┌───────────────────────────┼───────────────────────────┐
                                    ▼                           ▼                           ▼
                          DynamoDB telemetry-raw      Aurora Serverless v2 (Data API)    S3 media (HeadObject)
                          сирі повідомлення           sensors + measurements

 Missions (SPA) / curl ── GET /sensors, GET /sensors/{id}/history ── API Gateway ── Lambda history ──► Aurora | DynamoDB, presigned GET S3
 Камера: POST /uploads ── Lambda uploads ──► presigned POST ── дрон ──► S3 напряму ── потім звичайне повідомлення в чергу
```

## Компоненти

| Компонент | Ресурс | Призначення |
| --- | --- | --- |
| Емулятор | `drone/` (Docker) | Модель польоту, MAVLink v2 кадри (pymavlink), HTTP або MQTT, знімки камери. Єдиний не-serverless процес. |
| HTTP-приймач | API Gateway REST `jmil-iot-api`, `POST /telemetry` | Перевіряє ключ (usage plan), валідує тіло JSON-схемою, кладе тіло в SQS як є. `202` з `message_id` або `400`. |
| MQTT-приймач | IoT Core: thing і сертифікат на кожен дрон, policy, topic rule | Те саме для MQTT: правило `SELECT *, topic(3) AS mqtt_client ...` пересилає повідомлення в ту саму чергу. |
| Черга | SQS `jmil-iot-telemetry` + `-dlq` | Буфер між прийманням і обробкою; повтори; DLQ після 3 спроб. |
| Обробка | Lambda `jmil-iot-processor` | Валідація, перевірка кадру MAVLink (CRC, тип, значення), перерахунок одиниць, діапазони, відхилення від попереднього, аномалії; запис у DynamoDB і Aurora. |
| Реляційна БД | Aurora PostgreSQL Serverless v2, Data API, 0–2 ACU | `sensors` (останній стан) і `measurements` (історія). Без мережевого доступу, лише Data API через IAM. |
| Нереляційна БД | DynamoDB `jmil-iot-telemetry-raw` | Сирі повідомлення: `sensor_id` + `measured_at`, TTL 7 днів. |
| Об'єктне сховище | S3 `jmil-iot-media-*` | Знімки камери; приватний, доступ лише через підписані URL. |
| Читання | Lambda `jmil-iot-history` | `GET /sensors`, `GET /sensors/{id}/history` (Aurora або DynamoDB). |
| Підпис завантажень | Lambda `jmil-iot-uploads` | `POST /uploads` → presigned POST (≤ 1 МБ, 5 хв). |
| Міграції | Lambda `jmil-iot-migrate` | `schema.sql` через Data API, викликається Terraform при зміні файлу. |
| Моніторинг | CloudWatch Logs (JSON), alarms | Журнали функцій, DLQ не порожня, вік найстарішого повідомлення > 2 хв. |
| Інтерфейс | `client/` → сторінка `/missions` | Флот, карта з треком, графіки, остання світлина, перемикач Aurora/DynamoDB. |

## Датчики

| `sensor_type` | Повідомлення MAVLink | Поле | `unit` у запиті | Зберігається як |
| --- | --- | --- | --- | --- |
| `altitude` | `GLOBAL_POSITION_INT` (33) | `relative_alt` | `mm` | м |
| `battery` | `SYS_STATUS` (1) | `voltage_battery` | `mV` | В |
| `airspeed` | `VFR_HUD` (74) | `airspeed` | `m/s` | м/с (+ км/год в `extra`) |
| `camera` | `CAMERA_IMAGE_CAPTURED` (263) | `file_url` = ключ S3 | `B` (розмір файлу) | ключ об'єкта |

`sensor_id` = `<дрон>-<тип>`, наприклад `uav-02-altitude`.

## Чому так

- **Немає постійно запущених процесів.** Усе, крім емулятора, — керовані сервіси й функції з оплатою за виклик. Aurora при простої 15 хв засинає до 0 ACU.
- **Приймання без коду.** API Gateway сам перевіряє ключ і схему і пише в SQS — нічого не стартує холодно, нічого падає на приймачі. Див. [INGEST.md](INGEST.md).
- **Два транспорти — одна черга.** HTTP для лабораторного контракту, MQTT для реальних пристроїв; обробка однакова, транспорт видно в полі `transport`.
- **Функції поза VPC.** Data API (HTTPS + IAM) замість TCP-з'єднань: без NAT, без RDS Proxy, без вичерпання з'єднань. Див. [DATA.md](DATA.md).

Деталі: [INGEST.md](INGEST.md) · [PROCESSING.md](PROCESSING.md) · [DATA.md](DATA.md) · [DLQ.md](DLQ.md) · [NOSQL.md](NOSQL.md) · [BLOB.md](BLOB.md)
