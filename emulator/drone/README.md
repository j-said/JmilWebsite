# Емулятор телеметрії дронів

Завдання 1. Флот із N дронів (за замовчуванням 3) літає за місією «змійкою» над своїм сектором і звітує. Керування немає: емулятор нічого не приймає.

Кожен дрон має три датчики з власною частотою і камеру:

| Датчик | MAVLink | `value`, `unit` | Інтервал (`RATE_*_MS`) |
| --- | --- | --- | --- |
| `altitude` | `GLOBAL_POSITION_INT.relative_alt` | мм, `mm` | 50 мс |
| `battery` | `SYS_STATUS.voltage_battery` | мВ, `mV` | 100 мс |
| `airspeed` | `VFR_HUD.airspeed` | м/с, `m/s` | 40 мс |
| `camera` | `CAMERA_IMAGE_CAPTURED.file_url` | розмір знімка, `B` | 10–30 с |

Повідомлення (поле `mavlink` — справжній кадр MAVLink v2 від pymavlink, base64):

```json
{
  "sensor_id": "uav-01-altitude",
  "sensor_type": "altitude",
  "drone_id": "uav-01",
  "value": 50000,
  "unit": "mm",
  "location": {"lat": 50.3891877, "lon": 30.6218502},
  "measured_at": "2026-12-06T16:02:34.297Z",
  "mavlink": "/RwAAAABASEAAEzqAAClxwgeBoZAEnCCAwBQwwAAMQMmAgAAJA171Q=="
}
```

Модель польоту (`flight.py`): підготовка → зліт до 50/65/80 м → обліт 5 галсів → повернення → посадка → заміна батареї → знову. Батарея розряджається від навантаження; в `uav-03` зношена батарея, тож спрацьовує failsafe (повернення при низькій напрузі). З `ANOMALIES=true` трапляються пориви вітру (стрибок швидкості), збої барометра (+35 м на 150 мс), а `uav-02` проходить третій галс на 126 м — вище дозволених 120.

## Конфігурація

Змінні середовища або файл `--env-file .env` (змінні середовища важливіші). Повний перелік — [`.env.example`](.env.example).

| Змінна | За замовчуванням | |
| --- | --- | --- |
| `TRANSPORT` | `http` | `http` — `POST $API_URL/telemetry`; `mqtt` — AWS IoT Core |
| `API_URL`, `API_KEY` | — | адреса етапу API і ключ (`x-api-key`) |
| `DRONES` / `DRONE_IDS` | `3` | кількість або список |
| `RATE_ALTITUDE_MS`, `RATE_BATTERY_MS`, `RATE_AIRSPEED_MS` | 50, 100, 40 | 20…100, інакше емулятор не стартує |
| `CAMERA_ENABLED`, `CAMERA_MIN_S`, `CAMERA_MAX_S` | true, 10, 30 | |
| `DURATION_S` | 600 | зупинка після N секунд (0 — до Ctrl+C) |
| `MQTT_ENDPOINT`, `MQTT_CERT_DIR` | —, `certs` | `certs/<дрон>.cert.pem`, `.private.key`, `AmazonRootCA1.pem` |

## Запуск

Після `terraform apply` скрипт заповнює `.env` і `certs/` з outputs:

```bash
../scripts/emulator-env.sh http        # або mqtt
```

Docker:

```bash
docker build -t jmil-drone-emulator .
docker run --rm --user "$(id -u)" --env-file .env -v "$PWD/certs:/app/certs:ro" jmil-drone-emulator
docker run --rm --env-file .env jmil-drone-emulator --duration 60 --poison 3 --invalid 2   # демо DLQ і 400
docker run --rm jmil-drone-emulator --sample                                               # приклад повідомлень
```

Локально:

```bash
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
python -m drone_emulator --env-file .env
```

Без хмари — з локальним приймачем, який відповідає як API Gateway (403/400/202) і перевіряє кадри MAVLink:

```bash
python dev_receiver.py --port 8080 --api-key dev &
API_URL=http://localhost:8080 API_KEY=dev python -m drone_emulator --duration 30
```

## Журнал

Кожні 5 с — лічильники надісланих повідомлень і помилок (усього і по типах), швидкість і стан флоту; в кінці — підсумок:

```
INFO emulator.stats: t=   10s sent=1654 errors=0 rate=166 msg/s [sent/errors: airspeed=750/0 altitude=600/0 battery=299/0 camera=3/0]
INFO emulator: fleet uav-01:TAKEOFF/21m/16.3V uav-02:TAKEOFF/21m/16.3V uav-03:TAKEOFF/21m/16.2V
INFO emulator: uav-03: snapshot 1 uploaded (35 KB) -> camera/uav-03-camera/2026/12/06/160241-e76656d682ed.jpg
INFO emulator.stats: FINAL sent=4133 errors=0 rate=165 msg/s [...]
```

Помилка кожного виду пишеться один раз при першій появі (`WARNING … send failed: HTTP 429 …`), далі лише рахується. Одночасно в польоті не більше `MAX_IN_FLIGHT` (64) запитів; якщо мережа не встигає, датчик пропускає такти, а не накопичує чергу.
