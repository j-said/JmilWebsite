import base64
from datetime import UTC, datetime, timedelta

import pytest

from common import mavlink

LAT, LON = 50.4501, 30.5234
NOW = datetime(2026, 12, 6, 10, 0, 0, tzinfo=UTC)


def iso(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


def frame_b64(name: str, values: dict, **kw) -> str:
    return base64.b64encode(mavlink.encode(name, values, **kw)).decode()


def corrupt(frame: str) -> str:
    raw = bytearray(base64.b64decode(frame))
    raw[12] ^= 0x5A
    return base64.b64encode(bytes(raw)).decode()


def make_message(sensor_type: str = "altitude", value=None, *, at: datetime = NOW, drone="uav-01", **overrides) -> dict:
    lat7, lon7 = int(LAT * 1e7), int(LON * 1e7)
    if sensor_type == "altitude":
        value = 45_000 if value is None else value
        frame = frame_b64(
            "GLOBAL_POSITION_INT", {"lat": lat7, "lon": lon7, "alt": 180_000 + value, "relative_alt": value, "hdg": 9000}
        )
        unit = "mm"
    elif sensor_type == "battery":
        value = 15_600 if value is None else value
        frame = frame_b64("SYS_STATUS", {"voltage_battery": value, "current_battery": 1250, "battery_remaining": 72})
        unit = "mV"
    elif sensor_type == "airspeed":
        value = 12.5 if value is None else value
        frame = frame_b64("VFR_HUD", {"airspeed": value, "groundspeed": value - 1, "throttle": 55})
        unit = "m/s"
    else:
        value = 120_000 if value is None else value
        key = overrides.get("object_key", f"camera/{drone}-camera/a.jpg")
        frame = frame_b64(
            "CAMERA_IMAGE_CAPTURED",
            {"lat": lat7, "lon": lon7, "relative_alt": 45_000, "image_index": 3, "capture_result": 1, "file_url": key},
        )
        unit = "B"
        overrides.setdefault("object_key", key)
    msg = {
        "sensor_id": f"{drone}-{sensor_type}",
        "sensor_type": sensor_type,
        "drone_id": drone,
        "value": value,
        "unit": unit,
        "location": {"lat": LAT, "lon": LON},
        "measured_at": iso(at),
        "mavlink": frame,
    }
    msg.update(overrides)
    return msg


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def later():
    return lambda ms: NOW + timedelta(milliseconds=ms)
