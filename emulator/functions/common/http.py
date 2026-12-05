from __future__ import annotations

import json
import os


def response(status: int, body, headers: dict | None = None) -> dict:
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "Access-Control-Allow-Origin": os.environ.get("CORS_ORIGIN", "*"),
            **(headers or {}),
        },
        "body": json.dumps(body, separators=(",", ":"), default=str),
    }


def error(status: int, code: str, detail: str | list[str], headers: dict | None = None) -> dict:
    return response(status, {"error": code, "detail": detail}, headers)
