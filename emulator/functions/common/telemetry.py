from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from . import mavlink

SENSOR_TYPES = ("altitude", "battery", "airspeed", "camera")

MAVLINK_SOURCE = {
    "altitude": ("GLOBAL_POSITION_INT", "relative_alt", "mm"),
    "battery": ("SYS_STATUS", "voltage_battery", "mV"),
    "airspeed": ("VFR_HUD", "airspeed", "m/s"),
    "camera": ("CAMERA_IMAGE_CAPTURED", "file_url", "B"),
}

ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")

ALTITUDE_CEILING_M = 120.0
VERTICAL_SPEED_LIMIT = 15.0
AIRSPEED_LIMIT = 25.0
AIRSPEED_ACCEL_LIMIT = 12.0
BATTERY_CELLS = 4
BATTERY_LOW_V = 3.5 * BATTERY_CELLS
BATTERY_CRITICAL_V = 3.3 * BATTERY_CELLS
GPS_MISMATCH_M = 50.0
MAX_IMAGE_BYTES = 1024 * 1024
MAX_CLOCK_SKEW = timedelta(minutes=5)


class InvalidMessage(ValueError):
    def __init__(self, errors: list[str] | str):
        self.errors = [errors] if isinstance(errors, str) else errors
        super().__init__("; ".join(self.errors))


def parse_timestamp(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def format_timestamp(ts: datetime) -> str:
    return ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate(msg: dict, *, now: datetime | None = None) -> list[str]:
    if not isinstance(msg, dict):
        return ["body must be a JSON object"]
    errors = []
    for name in ("sensor_id", "sensor_type", "value", "unit", "location", "measured_at"):
        if name not in msg:
            errors.append(f"{name}: required")
    if errors:
        return errors

    if not isinstance(msg["sensor_id"], str) or not ID_RE.match(msg["sensor_id"]):
        errors.append("sensor_id: 1-64 chars [A-Za-z0-9_.:-]")
    if msg["sensor_type"] not in SENSOR_TYPES:
        errors.append(f"sensor_type: one of {', '.join(SENSOR_TYPES)}")
    if not _is_number(msg["value"]):
        errors.append("value: number")
    if not isinstance(msg["unit"], str) or not 1 <= len(msg["unit"]) <= 16:
        errors.append("unit: string of 1-16 chars")

    loc = msg["location"]
    if not isinstance(loc, dict) or not _is_number(loc.get("lat")) or not _is_number(loc.get("lon")):
        errors.append("location: {lat: number, lon: number}")
    elif not (-90 <= loc["lat"] <= 90 and -180 <= loc["lon"] <= 180):
        errors.append("location: lat in [-90, 90], lon in [-180, 180]")

    ts = msg["measured_at"]
    if not isinstance(ts, str) or not TS_RE.match(ts):
        errors.append("measured_at: ISO 8601 UTC, e.g. 2026-12-06T10:15:00.123Z")
    else:
        try:
            when = parse_timestamp(ts)
        except ValueError:
            errors.append("measured_at: not a valid date")
        else:
            if when - (now or datetime.now(UTC)) > MAX_CLOCK_SKEW:
                errors.append("measured_at: in the future")

    for name in ("drone_id", "mavlink", "object_key"):
        if name in msg and not isinstance(msg[name], str):
            errors.append(f"{name}: string")
    if msg.get("sensor_type") == "camera" and not msg.get("object_key"):
        errors.append("object_key: required for camera")
    return errors


@dataclass
class Reading:
    message_id: str
    transport: str
    sensor_id: str
    sensor_type: str
    drone_id: str
    measured_at: datetime
    raw_value: float
    raw_unit: str
    value: float
    unit: str
    lat: float
    lon: float
    mavlink: dict | None
    object_key: str | None = None
    delta: float | None = None
    flags: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)

    @property
    def status(self) -> str:
        if any(f in ANOMALY_FLAGS for f in self.flags):
            return "anomaly"
        return "warning" if self.flags else "ok"

    @property
    def measured_at_iso(self) -> str:
        return format_timestamp(self.measured_at)


ANOMALY_FLAGS = {
    "out_of_range",
    "above_ceiling",
    "altitude_jump",
    "battery_critical",
    "overspeed",
    "airspeed_spike",
    "gps_mismatch",
    "image_missing",
    "image_too_large",
}


def _distance_m(lat1, lon1, lat2, lon2) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def normalize(msg: dict, *, message_id: str, now: datetime | None = None) -> Reading:
    errors = validate(msg, now=now)
    if errors:
        raise InvalidMessage(errors)

    sensor_type = msg["sensor_type"]
    msg_name, field_name, wire_unit = MAVLINK_SOURCE[sensor_type]
    drone_id = msg.get("drone_id") or msg["sensor_id"].rsplit("-", 1)[0]

    if msg.get("mqtt_client") and msg["mqtt_client"] != drone_id:
        raise InvalidMessage(f"drone_id {drone_id!r} does not match MQTT client {msg['mqtt_client']!r}")

    if msg["unit"] != wire_unit:
        raise InvalidMessage(f"unit: {sensor_type} is reported in {wire_unit}, got {msg['unit']!r}")

    frame = None
    if "mavlink" in msg:
        try:
            frame = mavlink.decode_b64(msg["mavlink"])
        except mavlink.MavlinkError as exc:
            raise InvalidMessage(f"mavlink: {exc}") from None
        if frame.name != msg_name:
            raise InvalidMessage(f"mavlink: {sensor_type} must be {msg_name}, got {frame.name}")
        if sensor_type == "camera":
            if frame.fields["file_url"] != msg["object_key"]:
                raise InvalidMessage("mavlink: file_url does not match object_key")
        elif not math.isclose(frame.fields[field_name], msg["value"], rel_tol=1e-6, abs_tol=0.01):
            raise InvalidMessage(f"mavlink: {field_name}={frame.fields[field_name]} but value={msg['value']}")

    reading = Reading(
        message_id=message_id,
        transport=msg.get("transport", "http"),
        sensor_id=msg["sensor_id"],
        sensor_type=sensor_type,
        drone_id=drone_id,
        measured_at=parse_timestamp(msg["measured_at"]),
        raw_value=float(msg["value"]),
        raw_unit=msg["unit"],
        value=float(msg["value"]),
        unit=msg["unit"],
        lat=float(msg["location"]["lat"]),
        lon=float(msg["location"]["lon"]),
        mavlink=frame.summary() if frame else None,
        object_key=msg.get("object_key"),
        raw={k: v for k, v in msg.items() if k != "mqtt_client"},
    )
    RULES[sensor_type](reading, frame.fields if frame else {})
    return reading


def _altitude(r: Reading, f: dict) -> None:
    r.value, r.unit = round(r.raw_value / 1000, 3), "m"
    if not -50 <= r.value <= 1000:
        r.flags.append("out_of_range")
    elif r.value > ALTITUDE_CEILING_M:
        r.flags.append("above_ceiling")
    if f:
        r.extra = {
            "alt_msl_m": f["alt"] / 1000,
            "ground_speed_ms": round(math.hypot(f["vx"], f["vy"]) / 100, 2),
            "climb_ms": round(-f["vz"] / 100, 2),
            "heading_deg": f["hdg"] / 100 if f["hdg"] != 65535 else None,
        }
        if _distance_m(f["lat"] / 1e7, f["lon"] / 1e7, r.lat, r.lon) > GPS_MISMATCH_M:
            r.flags.append("gps_mismatch")


def _battery(r: Reading, f: dict) -> None:
    r.value, r.unit = round(r.raw_value / 1000, 3), "V"
    if not 0 <= r.value <= 4.35 * BATTERY_CELLS:
        r.flags.append("out_of_range")
    elif r.value < BATTERY_CRITICAL_V:
        r.flags.append("battery_critical")
    elif r.value < BATTERY_LOW_V:
        r.flags.append("battery_low")
    r.extra = {"cell_v": round(r.value / BATTERY_CELLS, 3)}
    if f:
        r.extra["remaining_pct"] = f["battery_remaining"] if f["battery_remaining"] >= 0 else None
        r.extra["current_a"] = f["current_battery"] / 100 if f["current_battery"] >= 0 else None


def _airspeed(r: Reading, f: dict) -> None:
    r.value, r.unit = round(r.raw_value, 2), "m/s"
    if not 0 <= r.value <= 80:
        r.flags.append("out_of_range")
    elif r.value > AIRSPEED_LIMIT:
        r.flags.append("overspeed")
    r.extra = {"kmh": round(r.value * 3.6, 1)}
    if f:
        r.extra |= {"groundspeed_ms": round(f["groundspeed"], 2), "throttle_pct": f["throttle"], "climb_ms": round(f["climb"], 2)}


def _camera(r: Reading, f: dict) -> None:
    r.value, r.unit = r.raw_value, "B"
    if r.value > MAX_IMAGE_BYTES:
        r.flags.append("image_too_large")
    if f:
        r.extra = {"image_index": f["image_index"], "relative_alt_m": f["relative_alt"] / 1000}


RULES = {"altitude": _altitude, "battery": _battery, "airspeed": _airspeed, "camera": _camera}


def apply_deltas(readings: list[Reading], previous: dict[str, tuple[float, datetime]]) -> None:
    by_sensor: dict[str, list[Reading]] = {}
    for r in readings:
        by_sensor.setdefault(r.sensor_id, []).append(r)

    for sensor_id, items in by_sensor.items():
        items.sort(key=lambda r: r.measured_at)
        prev = previous.get(sensor_id)
        for r in items:
            if prev is not None and r.sensor_type != "camera":
                prev_value, prev_at = prev
                r.delta = round(r.value - prev_value, 3)
                dt = (r.measured_at - prev_at).total_seconds()
                if dt > 0:
                    rate = abs(r.delta) / dt
                    if r.sensor_type == "altitude" and rate > VERTICAL_SPEED_LIMIT:
                        r.flags.append("altitude_jump")
                    elif r.sensor_type == "airspeed" and rate > AIRSPEED_ACCEL_LIMIT and abs(r.delta) > 3:
                        r.flags.append("airspeed_spike")
            prev = (r.value, r.measured_at)
