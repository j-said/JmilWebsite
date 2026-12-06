# Бінарні дані в об'єктному сховищі

Бонус 7. Код: [`functions/uploads.py`](../functions/uploads.py), підпис для читання — `_sign_images` у [`functions/history.py`](../functions/history.py), камера емулятора — [`drone/drone_emulator/camera.py`](../drone/drone_emulator/camera.py). Бакет: [`infra/storage.tf`](../infra/storage.tf).

## Послідовність

Четвертий датчик кожного дрона — камера (`uav-01-camera`): кожні 10–30 с знімок JPEG ~35 КБ (960×640, ліміт 1 МБ).

```mermaid
sequenceDiagram
    participant D as Дрон (емулятор)
    participant G as API Gateway
    participant U as Lambda uploads
    participant S as S3 jmil-iot-media
    participant Q as SQS
    participant P as Lambda processor
    participant A as Aurora
    participant H as Lambda history
    participant B as Браузер (Missions)

    D->>G: POST /uploads {sensor_id, content_type} + x-api-key
    G->>U: виклик
    U-->>D: 201 {object_key, upload: {url, fields: policy + підпис}}, 5 хв
    D->>S: POST multipart (fields + file) — напряму, без API Gateway
    S-->>D: 204 (якщо ключ, тип і розмір ≤ 1 МБ відповідають політиці)
    D->>G: POST /telemetry {sensor_type: camera, value: розмір, object_key, mavlink: CAMERA_IMAGE_CAPTURED}
    G->>Q: SendMessage
    Q->>P: пачка
    P->>S: HeadObject (є? розмір?)
    P->>A: measurements.object_key
    B->>H: GET /sensors, /sensors/uav-01-camera/history
    H->>A: SELECT … object_key
    H-->>B: image_url = presigned GET, 10 хв
    B->>S: GET image_url
```

У повідомленні в черзі — лише посилання (`object_key`, розмір, координати, номер знімка). У кадрі `CAMERA_IMAGE_CAPTURED` поле `file_url` = `object_key`; обробник звіряє їх і перевіряє через `HeadObject`, що об'єкт справді є (`image_missing`) і не завеликий (`image_too_large`).

## Чому не через чергу і не в базі

- **Ліміти.** Повідомлення SQS ≤ 256 КБ (тіло REST API ≤ 10 МБ, IoT ≤ 128 КБ) — знімок у 1 МБ просто не пролізе; base64 додає ще +33 %.
- **Ціна.** SQS тарифікує кожні 64 КБ як окремий запит; Lambda платить за час читання байтів і пам'ять; база — за дорогу блочну пам'ять, резервні копії, реплікацію. S3 зберігає байти найдешевше (~$0.024/ГБ·міс), а TTL (lifecycle 7 днів) прибирає їх без участі коду.
- **Продуктивність.** Великі `bytea`/BLOB-и роздувають таблиці, WAL і бекапи, витісняють з кешу «гарячі» рядки; кожне читання історії тягнуло б мегабайти. Функція й база не повинні бути трубою для байтів.
- **Доставка клієнту.** З S3 браузер отримує файл напряму (із CDN за потреби), з ranged-запитами і кешуванням; з бази — лише через функцію, яка віддає ≤ 6 МБ.

Правило: у черзі й базі — **метадані і ключ**, байти — в об'єктному сховищі.

## Що таке підписаний URL

Бакет приватний (`block_public_access`, `BucketOwnerEnforced`, доступ лише через HTTPS). Об'єкт не має публічного посилання. Функція, чия IAM-роль має право на дію (`s3:PutObject` у `uploads`, `s3:GetObject` у `history`), локально — без запиту до S3 — підписує параметри запиту своїми обліковими даними (SigV4): метод, бакет, ключ, термін дії. Будь-хто з таким URL може виконати **саме цю дію над саме цим об'єктом до закінчення терміну**, і нічого більше. Змінити ключ, метод чи продовжити термін неможливо — підпис перестане сходитись.

- **Завантаження:** presigned **POST** (а не PUT), бо POST-політика вміє обмежити розмір: `["content-length-range", 1, 1048576]`, точний `key` і `Content-Type`. Термін — 5 хв.
- **Читання:** presigned **GET** на 10 хв у полі `image_url` відповіді `history`; в базі зберігається лише ключ — URL генерується при кожному читанні.
- Дрон не має AWS-облікових даних і не знає імені бакета наперед; ключ API дає право лише попросити URL для свого `sensor_id`.
- Підпис дійсний не довше, ніж облікові дані ролі Lambda, що його створила (тимчасові, кілька годин) — для 5–10 хв цього досить.
