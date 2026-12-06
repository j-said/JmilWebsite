from __future__ import annotations

import json
import os
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import cache

import boto3
from boto3.dynamodb.conditions import Key
from botocore.config import Config

from .db import DataApi
from .telemetry import Reading, format_timestamp, parse_timestamp

ISO = """to_char({col} AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')"""

PREVIOUS_SQL = f"""
SELECT q.sensor_id, p.value, {ISO.format(col="p.measured_at")} AS measured_at
FROM jsonb_to_recordset(CAST(:pairs AS jsonb)) AS q(sensor_id text, before timestamptz)
CROSS JOIN LATERAL (
    SELECT m.value, m.measured_at FROM measurements m
    WHERE m.sensor_id = q.sensor_id AND m.measured_at < q.before
    ORDER BY m.measured_at DESC LIMIT 1
) p
"""

UPSERT_SENSOR_SQL = """
INSERT INTO sensors (sensor_id, drone_id, sensor_type, unit, last_measured_at, last_value,
                     last_status, last_flags, last_lat, last_lon, last_object_key)
VALUES (:sensor_id, :drone_id, :sensor_type, :unit, CAST(:measured_at AS timestamptz), :value,
        :status, CAST(:flags AS jsonb), :lat, :lon, :object_key)
ON CONFLICT (sensor_id) DO UPDATE SET
    last_measured_at = EXCLUDED.last_measured_at,
    last_value = EXCLUDED.last_value,
    last_status = EXCLUDED.last_status,
    last_flags = EXCLUDED.last_flags,
    last_lat = EXCLUDED.last_lat,
    last_lon = EXCLUDED.last_lon,
    last_object_key = COALESCE(EXCLUDED.last_object_key, sensors.last_object_key)
WHERE sensors.last_measured_at <= EXCLUDED.last_measured_at
"""

INSERT_MEASUREMENT_SQL = """
INSERT INTO measurements (sensor_id, measured_at, sensor_type, drone_id, value, unit, raw_value, raw_unit,
                          delta, status, flags, lat, lon, object_key, extra, mavlink, transport,
                          source_message_id)
VALUES (:sensor_id, CAST(:measured_at AS timestamptz), :sensor_type, :drone_id, :value, :unit, :raw_value,
        :raw_unit, :delta, :status, CAST(:flags AS jsonb), :lat, :lon, :object_key, CAST(:extra AS jsonb),
        CAST(:mavlink AS jsonb), :transport, :message_id)
ON CONFLICT (sensor_id, measured_at) DO NOTHING
"""

HISTORY_SQL = f"""
SELECT sensor_id, sensor_type, drone_id, value, unit, raw_value, raw_unit, delta, status,
       flags::text AS flags, lat, lon, object_key, extra::text AS extra,
       {ISO.format(col="measured_at")} AS measured_at
FROM measurements
WHERE sensor_id = :sensor_id
  AND measured_at >= CAST(:from_ts AS timestamptz)
  AND measured_at <= CAST(:to_ts AS timestamptz)
ORDER BY measured_at DESC
LIMIT :limit
"""

SENSORS_SQL = f"""
SELECT sensor_id, drone_id, sensor_type, unit, last_value AS value, last_status AS status,
       last_flags::text AS flags, last_lat AS lat, last_lon AS lon, last_object_key AS object_key,
       {ISO.format(col="last_measured_at")} AS measured_at
FROM sensors
ORDER BY drone_id, sensor_type
"""


class ReadingStore:
    def __init__(self, db: DataApi):
        self.db = db

    def previous_values(self, readings: list[Reading]) -> dict[str, tuple[float, datetime]]:
        earliest: dict[str, datetime] = {}
        for r in readings:
            if r.sensor_id not in earliest or r.measured_at < earliest[r.sensor_id]:
                earliest[r.sensor_id] = r.measured_at
        if not earliest:
            return {}
        pairs = [{"sensor_id": s, "before": format_timestamp(t)} for s, t in earliest.items()]
        rows = self.db.query(PREVIOUS_SQL, {"pairs": pairs})
        return {row["sensor_id"]: (row["value"], parse_timestamp(row["measured_at"])) for row in rows}

    def save(self, readings: list[Reading]) -> None:
        latest: dict[str, Reading] = {}
        for r in readings:
            if r.sensor_id not in latest or r.measured_at > latest[r.sensor_id].measured_at:
                latest[r.sensor_id] = r

        self.db.execute_many(
            UPSERT_SENSOR_SQL,
            [
                {
                    "sensor_id": r.sensor_id,
                    "drone_id": r.drone_id,
                    "sensor_type": r.sensor_type,
                    "unit": r.unit,
                    "measured_at": r.measured_at_iso,
                    "value": r.value,
                    "status": r.status,
                    "flags": r.flags,
                    "lat": r.lat,
                    "lon": r.lon,
                    "object_key": r.object_key,
                }
                for r in sorted(latest.values(), key=lambda r: r.sensor_id)
            ],
        )
        self.db.execute_many(
            INSERT_MEASUREMENT_SQL,
            [
                {
                    "sensor_id": r.sensor_id,
                    "measured_at": r.measured_at_iso,
                    "sensor_type": r.sensor_type,
                    "drone_id": r.drone_id,
                    "value": r.value,
                    "unit": r.unit,
                    "raw_value": r.raw_value,
                    "raw_unit": r.raw_unit,
                    "delta": r.delta,
                    "status": r.status,
                    "flags": r.flags,
                    "lat": r.lat,
                    "lon": r.lon,
                    "object_key": r.object_key,
                    "extra": r.extra,
                    "mavlink": r.mavlink,
                    "transport": r.transport,
                    "message_id": r.message_id,
                }
                for r in sorted(readings, key=lambda r: (r.sensor_id, r.measured_at))
            ],
        )

    def history(self, sensor_id: str, from_ts: datetime, to_ts: datetime, limit: int) -> list[dict]:
        rows = self.db.query(
            HISTORY_SQL,
            {"sensor_id": sensor_id, "from_ts": format_timestamp(from_ts), "to_ts": format_timestamp(to_ts), "limit": limit},
        )
        return [_row_out(row) for row in rows]

    def sensors(self) -> list[dict]:
        return [_row_out(row) for row in self.db.query(SENSORS_SQL)]


def _row_out(row: dict) -> dict:
    out = {k: v for k, v in row.items() if k not in ("lat", "lon", "flags", "extra")}
    out["location"] = {"lat": row.get("lat"), "lon": row.get("lon")}
    out["flags"] = json.loads(row["flags"]) if row.get("flags") else []
    if "extra" in row:
        out["extra"] = json.loads(row["extra"]) if row["extra"] else {}
    return out


class RawStore:
    def __init__(self, table_name: str, ttl_days: int = 7, resource=None):
        self.table = (resource or boto3.resource("dynamodb")).Table(table_name)
        self.ttl_days = ttl_days

    @classmethod
    def from_env(cls) -> RawStore | None:
        name = os.environ.get("RAW_TABLE")
        return cls(name, int(os.environ.get("RAW_TTL_DAYS", "7"))) if name else None

    def put(self, readings: list[Reading]) -> None:
        expires = int(time.time()) + self.ttl_days * 86400
        with self.table.batch_writer(overwrite_by_pkeys=["sensor_id", "measured_at"]) as batch:
            for r in readings:
                item = json.loads(json.dumps(r.raw), parse_float=Decimal)
                item |= {
                    "sensor_id": r.sensor_id,
                    "measured_at": r.measured_at_iso,
                    "drone_id": r.drone_id,
                    "transport": r.transport,
                    "message_id": r.message_id,
                    "expires_at": expires,
                }
                batch.put_item(Item=item)

    def history(self, sensor_id: str, from_ts: datetime, to_ts: datetime, limit: int) -> list[dict]:
        resp = self.table.query(
            KeyConditionExpression=Key("sensor_id").eq(sensor_id)
            & Key("measured_at").between(format_timestamp(from_ts), format_timestamp(to_ts)),
            ScanIndexForward=False,
            Limit=limit,
        )
        items = []
        for item in resp["Items"]:
            out = json.loads(json.dumps(item, default=_decimal))
            out.pop("expires_at", None)
            items.append(out)
        return items


def _decimal(value):
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    raise TypeError(type(value))


def default_window(hours: int = 1) -> tuple[datetime, datetime]:
    now = datetime.now(UTC)
    return now - timedelta(hours=hours), now


@cache
def s3_client():
    return boto3.client("s3", config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))


@cache
def clients() -> tuple[ReadingStore, RawStore | None, object]:
    return ReadingStore(DataApi.from_env()), RawStore.from_env(), s3_client()
