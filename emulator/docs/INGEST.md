# Приймання даних у чергу

Завдання 2. Інфраструктура: [`infra/api.tf`](../infra/api.tf), [`infra/iot.tf`](../infra/iot.tf), [`infra/queue.tf`](../infra/queue.tf), схема — [`infra/schemas/telemetry.json`](../infra/schemas/telemetry.json).

## Схема повідомлення

| Поле | Тип | Обов'язкове | Опис |
| --- | --- | --- | --- |
| `sensor_id` | рядок `^[A-Za-z0-9_.:-]{1,64}$` | так | `uav-01-altitude` |
| `sensor_type` | `altitude` \| `battery` \| `airspeed` \| `camera` | так | тип датчика |
| `value` | число | так | значення в одиницях кадру MAVLink |
| `unit` | рядок 1–16 | так | `mm`, `mV`, `m/s`, `B` |
| `location` | `{lat: -90..90, lon: -180..180}` | так | координати дрона в момент вимірювання |
| `measured_at` | ISO 8601 UTC, `…Z` | так | `2026-12-06T16:15:24.140Z` |
| `drone_id` | рядок | ні | `uav-01` |
| `mavlink` | base64 | ні | оригінальний кадр MAVLink v2, з якого взято значення |
| `object_key` | рядок | для камери | ключ знімка в S3 |

## Приклад

```bash
API=$(terraform -chdir=infra output -raw api_url)
KEY=$(terraform -chdir=infra output -raw api_key)

curl -i "$API/telemetry" \
  -H "x-api-key: $KEY" -H "Content-Type: application/json" \
  -d '{
    "sensor_id": "uav-01-altitude",
    "sensor_type": "altitude",
    "drone_id": "uav-01",
    "value": 50000,
    "unit": "mm",
    "location": {"lat": 50.3891877, "lon": 30.6218502},
    "measured_at": "2026-12-06T16:02:34.297Z",
    "mavlink": "/RwAAAABASEAAEzqAAClxwgeBoZAEnCCAwBQwwAAMQMmAgAAJA171Q=="
  }'
```

```
HTTP/2 202
{"message_id": "4b6f0c1e-…", "status": "queued"}
```

Помилки:

| Ситуація | Відповідь |
| --- | --- |
| немає / неправильний `x-api-key` | `403 {"error":"forbidden","detail":"Forbidden"}` |
| тіло не відповідає схемі | `400 validation_failed: [object has missing required properties (["value"])]` |
| не `application/json` | `415` |
| перевищено ліміт ключа (500 rps, 400 000/добу) | `429`, `Retry-After: 1` |
| SQS відмовив | `502 {"error":"queue_unavailable", …}` |

Тіло `400` — простий текст: рядок `$context.error.validationErrorString` містить лапки без екранування, тож у JSON він інколи дає невалідний документ ([AWS re:Post](https://repost.aws/questions/QULV8Keo55TZ-_PxJbCoIs-Q/return-proper-json-validation-errors-from-api-gateway-response)).

## Як це влаштовано

API Gateway REST (v1), а не HTTP API (v2): лише REST API вміє одночасно ключі API з usage plan, валідацію тіла за JSON-схемою і пряму AWS-інтеграцію з mapping-шаблоном. Тому приймач — **без жодної функції**:

1. Метод `POST /telemetry` з `api_key_required = true` → ключ перевіряє usage plan (там же throttling і добова квота).
2. Request validator `body` перевіряє тіло моделлю `Telemetry` (draft-04).
3. Інтеграція `AWS` → `sqs:path/<account>/jmil-iot-telemetry`, роль `jmil-iot-apigw-sqs` з єдиним правом `sqs:SendMessage` на цю чергу. Шаблон:
   `Action=SendMessage&MessageBody=$util.urlEncode($input.body)&MessageAttribute.1.Name=transport…` — тіло йде в чергу без змін, транспорт і тип датчика — атрибутами.
4. Відповідь SQS перетворюється в `202 {"message_id": …}`.

### MQTT (AWS IoT Core)

Другий вхід для тих самих повідомлень — `TRANSPORT=mqtt` в емуляторі.

- Кожен дрон — IoT thing (`uav-01`…) з власним сертифікатом X.509 (mTLS, порт 8883). Ключі генерує IoT Core, `scripts/emulator-env.sh` кладе їх у `drone/certs/` (у git не потрапляють).
- Політика `jmil-iot-drone-telemetry`: `iot:Connect` лише з client id = ім'я thing, до якого прикріплений сертифікат; `iot:Publish` лише в `jmil/drones/${iot:Connection.Thing.ThingName}/telemetry`. Subscribe/Receive не дозволені — дрон не може нічого отримати, тобто керування фізично неможливе.
- Правило `jmil_iot_telemetry`: `SELECT *, topic(3) AS mqtt_client, 'mqtt' AS transport FROM 'jmil/drones/+/telemetry'` → SQS. Помилки дії правила — у `/aws/iot/jmil-iot-rule-errors`.
- QoS 1: брокер підтверджує PUBACK, емулятор рахує повідомлення надісланим лише після нього.

IoT Core не валідує JSON, тому функція-обробник перевіряє ту саму схему ще раз і порівнює `mqtt_client` з `drone_id` — дрон не може видати себе за інший.

#### Чому MQTT для датчиків

| | HTTP | MQTT |
| --- | --- | --- |
| З'єднання | запит-відповідь, заголовки на кожне повідомлення | одне постійне TCP/TLS, 2-байтовий заголовок |
| Напрям | лише клієнт → сервер | pub/sub в обидва боки (тут свідомо вимкнено) |
| Гарантії | повтор на клієнті | QoS 0/1/2, persistent session, last will |
| Автентифікація | ключ/токен у заголовку | X.509 на пристрій, політика на рівні топіка |
| Ціна в AWS | REST API ≈ $3.5 / млн | IoT Core ≈ $1 / млн + правило |

Для пристроїв на поганому зв'язку MQTT економніший і надійніший; HTTP залишено, бо його вимагає контракт лабораторної і він простіший для `curl`.

## Чому приймач лише складає дані в чергу

- **Швидка й передбачувана відповідь.** Дрон отримує `202` за мілісекунди незалежно від того, чи жива база, чи холодна функція, чи прокидається Aurora (~15 с після паузи).
- **Розв'язка навантаження.** 165 повідомлень/с від емулятора — пікові; черга вирівнює їх у пачки по 50 для функції, а `maximum_concurrency` обмежує тиск на базу. Без черги кожен запит означав би окремий запис у базу і окреме з'єднання.
- **Нічого не губиться.** Якщо обробка впала, повідомлення лишається в черзі й повторюється; невиправні — йдуть у DLQ. Приймач, що пише в базу сам, при її недоступності може лише повернути помилку і сподіватися, що клієнт повторить.
- **Розширюваність.** Новий споживач (аналітика, сповіщення) підключається до черги/теми, приймач не змінюється.
- **Менше коду на «гарячому» шляху** — менше того, що може зламатися і за що треба платити: тут приймач взагалі не має коду.
