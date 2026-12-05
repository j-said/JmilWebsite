from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime

import boto3
from botocore.config import Config

from common.http import error, response
from common.telemetry import ID_RE, MAX_IMAGE_BYTES

ALLOWED_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
UPLOAD_URL_TTL = int(os.environ.get("UPLOAD_URL_TTL", "300"))

_s3 = None


def _client():
    global _s3
    if _s3 is None:
        _s3 = boto3.client("s3", config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
    return _s3


def handler(event, context):
    try:
        body = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return error(400, "bad_request", "body must be JSON")
    if not isinstance(body, dict):
        return error(400, "bad_request", "body must be a JSON object")

    sensor_id = body.get("sensor_id")
    content_type = body.get("content_type", "image/jpeg")
    errors = []
    if not isinstance(sensor_id, str) or not ID_RE.match(sensor_id):
        errors.append("sensor_id: 1-64 chars [A-Za-z0-9_.:-]")
    if content_type not in ALLOWED_TYPES:
        errors.append(f"content_type: one of {', '.join(ALLOWED_TYPES)}")
    if errors:
        return error(400, "validation_failed", errors)

    now = datetime.now(UTC)
    key = f"camera/{sensor_id}/{now:%Y/%m/%d/%H%M%S}-{uuid.uuid4().hex[:12]}.{ALLOWED_TYPES[content_type]}"
    post = _client().generate_presigned_post(
        Bucket=os.environ["MEDIA_BUCKET"],
        Key=key,
        Fields={"Content-Type": content_type},
        Conditions=[{"Content-Type": content_type}, ["content-length-range", 1, MAX_IMAGE_BYTES]],
        ExpiresIn=UPLOAD_URL_TTL,
    )
    return response(201, {"object_key": key, "upload": post, "expires_in": UPLOAD_URL_TTL, "max_bytes": MAX_IMAGE_BYTES})
