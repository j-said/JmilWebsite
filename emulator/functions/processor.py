from __future__ import annotations

import json
import logging
import os
from collections import Counter

from botocore.exceptions import ClientError

from common.store import clients
from common.telemetry import MAX_IMAGE_BYTES, InvalidMessage, Reading, apply_deltas, normalize

log = logging.getLogger()
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))


def parse_record(record: dict) -> Reading:
    try:
        msg = json.loads(record["body"])
    except json.JSONDecodeError as exc:
        raise InvalidMessage(f"body is not JSON: {exc.msg}") from None
    if isinstance(msg, dict):
        attrs = record.get("messageAttributes") or {}
        if "transport" in attrs and "transport" not in msg:
            msg["transport"] = attrs["transport"].get("stringValue", "http")
    return normalize(msg, message_id=record["messageId"])


def check_image(s3, bucket: str, reading: Reading) -> None:
    try:
        head = s3.head_object(Bucket=bucket, Key=reading.object_key)
    except ClientError as exc:
        if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            reading.flags.append("image_missing")
            return
        raise
    size = head["ContentLength"]
    reading.extra["content_type"] = head.get("ContentType")
    if size > MAX_IMAGE_BYTES and "image_too_large" not in reading.flags:
        reading.flags.append("image_too_large")
    if size != int(reading.raw_value):
        reading.extra["stored_bytes"] = size


def handler(event, context):
    store, raw, s3 = clients()
    records = event.get("Records", [])
    failures: list[str] = []
    readings: list[Reading] = []

    for record in records:
        try:
            readings.append(parse_record(record))
        except InvalidMessage as exc:
            receive_count = int(record.get("attributes", {}).get("ApproximateReceiveCount", 1))
            log.warning(
                "rejected message",
                extra={"message_id": record["messageId"], "errors": exc.errors, "receive_count": receive_count},
            )
            failures.append(record["messageId"])

    bucket = os.environ.get("MEDIA_BUCKET")
    try:
        if bucket:
            for r in readings:
                if r.sensor_type == "camera":
                    check_image(s3, bucket, r)

        apply_deltas(readings, store.previous_values(readings))
        if raw:
            raw.put(readings)
        store.save(readings)
    except Exception:
        log.exception("batch failed, returning %d messages to the queue", len(readings))
        return {"batchItemFailures": [{"itemIdentifier": r["messageId"]} for r in records]}

    for r in readings:
        if r.status == "anomaly":
            log.info(
                "%s %s %s",
                r.status,
                r.sensor_id,
                ",".join(r.flags),
                extra={"sensor_id": r.sensor_id, "value": r.value, "unit": r.unit, "flags": r.flags},
            )

    log.info(
        "processed batch",
        extra={
            "received": len(records),
            "stored": len(readings),
            "failed": len(failures),
            "by_type": dict(Counter(r.sensor_type for r in readings)),
            "by_status": dict(Counter(r.status for r in readings)),
            "by_transport": dict(Counter(r.transport for r in readings)),
        },
    )
    return {"batchItemFailures": [{"itemIdentifier": mid} for mid in failures]}
