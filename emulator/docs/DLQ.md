# Черга недоставлених повідомлень

Бонус 5. Інфраструктура: [`infra/queue.tf`](../infra/queue.tf), скрипт: [`scripts/dlq.sh`](../scripts/dlq.sh).

## Налаштування

| Параметр | Значення | Навіщо |
| --- | --- | --- |
| `redrive_policy.maxReceiveCount` | 3 | після третьої невдалої спроби SQS переносить повідомлення в DLQ |
| DLQ `message_retention_seconds` | 14 діб (максимум) | час на розбір |
| `redrive_allow_policy` | лише з `jmil-iot-telemetry` | DLQ не приймає чужі повідомлення |
| основна черга `visibility_timeout_seconds` | 180 = 6 × timeout функції | повідомлення не повертається, поки функція ще працює з ним |
| `function_response_types` | `ReportBatchItemFailures` | у повтор (і в DLQ) іде лише зіпсоване повідомлення, а не вся пачка |
| alarm `jmil-iot-telemetry-dlq-not-empty` | > 0 повідомлень | email через SNS (`alert_email`) |

Як рахуються спроби: функція повертає `batchItemFailures` з id повідомлення → SQS не видаляє його → через visibility timeout воно знову видиме, `ApproximateReceiveCount` росте → на 4-му отриманні (> 3) SQS кладе його в DLQ замість доставки функції.

## Демонстрація

Емулятор уміє надіслати «отруєні» повідомлення: валідний JSON (API Gateway їх приймає, `202`), але з пошкодженим байтом у кадрі MAVLink — перевірку CRC проходить лише обробник.

```bash
cd drone
python -m drone_emulator --env-file .env --duration 60 --poison 3 --invalid 2
```

```
WARNING emulator: poison 1/3: valid JSON, corrupted MAVLink frame -> should end up in the DLQ
INFO    emulator: invalid 1/2 rejected as expected: HTTP 400: validation_failed: [object has missing required properties (["value"])]
INFO    emulator.stats: t=5s sent=823 errors=0 rate=165 msg/s [...]
```

`--invalid` до черги не доходить (його відсікає API Gateway з `400`), `--poison` — доходить. У журналі функції (тричі на кожне, з інтервалом 180 с):

```bash
aws logs tail /aws/lambda/jmil-iot-processor --follow --filter-pattern '"rejected message"'
```

```json
{"level":"WARNING","message":"rejected message","message_id":"…","errors":["mavlink: GLOBAL_POSITION_INT: bad CRC 0x…, expected 0x…"],"receive_count":1}
```

Через ~6–7 хвилин:

```bash
scripts/dlq.sh count
# jmil-iot-telemetry:     0  0
# jmil-iot-telemetry-dlq: 3  0
scripts/dlq.sh peek
```

Обробка решти не зупинялась: у тих самих пачках інші повідомлення збережені (`stored` у `processed batch`), історія росте, екран Missions оновлюється. Це перевіряє і тест `tests/test_processor.py::test_bad_message_fails_alone`.

## Хто і як розбирає DLQ

DLQ — це не смітник, а черга інцидентів. Повідомлення там означає, що або пристрій шле некоректні дані, або в обробнику помилка.

1. **Сповіщення.** Alarm на `ApproximateNumberOfMessagesVisible > 0` шле email черговому інженеру (власнику конвеєра), не оператору дронів.
2. **Діагностика.** `scripts/dlq.sh peek` + журнал функції за `message_id` (`rejected message` містить причину). Класифікація:
   - *пошкоджені дані з пристрою* (CRC, `value` ≠ кадр, чужий `mqtt_client`) — передати власнику флоту (прошивка, радіоканал, скомпрометований сертифікат — тоді деактивувати його в IoT Core);
   - *порушення контракту* (новий `sensor_type`, інші одиниці) — оновити схему/правила обробника;
   - *баг обробника* — виправити код.
3. **Повторна обробка.** Після виправлення коду: `scripts/dlq.sh redrive` (`start-message-move-task`) повертає повідомлення в основну чергу; завдяки ідемпотентності повтор безпечний.
4. **Видалення.** Те, що не має сенсу обробляти (сміття, атака), — `scripts/dlq.sh purge` після фіксації причини. Повідомлення, що лишились, самі зникнуть через 14 діб.

Можливе покращення: постійні помилки (`InvalidMessage`) одразу відправляти в DLQ з причиною в атрибутах, не витрачаючи три спроби; тимчасові — повторювати.
