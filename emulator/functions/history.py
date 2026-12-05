from __future__ import annotations

import logging
import os
from datetime import timedelta

from common.db import DatabaseUnavailable
from common.http import error, response
from common.store import clients, default_window
from common.telemetry import ID_RE, parse_timestamp

log = logging.getLogger()
log.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

DEFAULT_LIMIT = 100
MAX_LIMIT = 1000
MAX_WINDOW = timedelta(days=7)
IMAGE_URL_TTL = int(os.environ.get("IMAGE_URL_TTL", "600"))


class BadRequest(ValueError):
    pass


def parse_query(params: dict) -> tuple:
    default_from, default_to = default_window()
    try:
        to_ts = parse_timestamp(params["to"]) if params.get("to") else default_to
        from_ts = parse_timestamp(params["from"]) if params.get("from") else to_ts - (default_to - default_from)
    except ValueError:
        raise BadRequest("from/to: ISO 8601, e.g. 2026-12-06T10:00:00Z") from None
    if from_ts > to_ts:
        raise BadRequest("from must not be after to")
    if to_ts - from_ts > MAX_WINDOW:
        raise BadRequest("window is limited to 7 days")

    try:
        limit = int(params.get("limit") or DEFAULT_LIMIT)
    except ValueError:
        raise BadRequest("limit: integer") from None
    if not 1 <= limit <= MAX_LIMIT:
        raise BadRequest(f"limit: 1..{MAX_LIMIT}")

    source = params.get("source") or "rds"
    if source not in ("rds", "dynamodb"):
        raise BadRequest("source: rds or dynamodb")
    return from_ts, to_ts, limit, source


def _sign_images(s3, items: list[dict]) -> None:
    bucket = os.environ.get("MEDIA_BUCKET")
    for item in items:
        if bucket and item.get("object_key"):
            item["image_url"] = s3.generate_presigned_url(
                "get_object", Params={"Bucket": bucket, "Key": item["object_key"]}, ExpiresIn=IMAGE_URL_TTL
            )
            item["image_url_expires_in"] = IMAGE_URL_TTL


def handler(event, context):
    store, raw, s3 = clients()
    resource = event.get("resource", "")
    params = event.get("queryStringParameters") or {}

    try:
        if resource == "/sensors":
            items = store.sensors()
        elif resource == "/sensors/{sensor_id}/history":
            sensor_id = (event.get("pathParameters") or {}).get("sensor_id", "")
            if not ID_RE.match(sensor_id):
                return error(400, "bad_request", "sensor_id: 1-64 chars [A-Za-z0-9_.:-]")
            from_ts, to_ts, limit, source = parse_query(params)
            if source == "dynamodb":
                if raw is None:
                    return error(400, "bad_request", "raw store is not configured")
                items = raw.history(sensor_id, from_ts, to_ts, limit)
            else:
                items = store.history(sensor_id, from_ts, to_ts, limit)
        else:
            return error(404, "not_found", resource)
    except BadRequest as exc:
        return error(400, "bad_request", str(exc))
    except DatabaseUnavailable:
        return error(503, "database_resuming", "database is waking up, retry in a few seconds", {"Retry-After": "5"})

    _sign_images(s3, items)
    return response(200, items)
