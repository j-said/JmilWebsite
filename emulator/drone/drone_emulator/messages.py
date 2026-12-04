from __future__ import annotations

import base64
import time
from datetime import UTC, datetime

from pymavlink.dialects.v20 import common as mavlink2

from .flight import State

MAV_COMP_ID_AUTOPILOT1 = 1
MAV_COMP_ID_CAMERA = 100
SENSORS_PRESENT = 0x01 | 0x02 | 0x04 | 0x08 | 0x20 | 0x2000000


def utc_now_iso() -> str:
    now = datetime.now(UTC)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


class MavlinkLink:
    def __init__(self, sysid: int, compid: int):
        self.mav = mavlink2.MAVLink(None, srcSystem=sysid, srcComponent=compid)

    def pack(self, msg) -> bytes:
        frame = msg.pack(self.mav)
        self.mav.seq = (self.mav.seq + 1) % 256
        return bytes(frame)


def _envelope(drone_id: str, sensor_type: str, value, unit: str, s: State, frame: bytes, measured_at: str) -> dict:
    return {
        "sensor_id": f"{drone_id}-{sensor_type}",
        "sensor_type": sensor_type,
        "drone_id": drone_id,
        "value": value,
        "unit": unit,
        "location": {"lat": round(s.lat, 7), "lon": round(s.lon, 7)},
        "measured_at": measured_at,
        "mavlink": base64.b64encode(frame).decode(),
    }


def altitude(drone_id: str, link: MavlinkLink, s: State) -> dict:
    rel_mm = int(round(s.alt_rel * 1000))
    msg = mavlink2.MAVLink_global_position_int_message(
        time_boot_ms=s.boot_ms,
        lat=int(round(s.lat * 1e7)),
        lon=int(round(s.lon * 1e7)),
        alt=int(round(s.alt_msl * 1000)),
        relative_alt=rel_mm,
        vx=int(round(s.vn * 100)),
        vy=int(round(s.ve * 100)),
        vz=int(round(s.vd * 100)),
        hdg=int(round(s.heading * 100)) % 36000,
    )
    return _envelope(drone_id, "altitude", rel_mm, "mm", s, link.pack(msg), utc_now_iso())


def battery(drone_id: str, link: MavlinkLink, s: State) -> dict:
    mv = int(round(s.voltage * 1000))
    msg = mavlink2.MAVLink_sys_status_message(
        onboard_control_sensors_present=SENSORS_PRESENT,
        onboard_control_sensors_enabled=SENSORS_PRESENT,
        onboard_control_sensors_health=SENSORS_PRESENT,
        load=300,
        voltage_battery=mv,
        current_battery=int(round(s.current * 100)),
        battery_remaining=s.remaining,
        drop_rate_comm=0,
        errors_comm=0,
        errors_count1=0,
        errors_count2=0,
        errors_count3=0,
        errors_count4=0,
    )
    return _envelope(drone_id, "battery", mv, "mV", s, link.pack(msg), utc_now_iso())


def airspeed(drone_id: str, link: MavlinkLink, s: State) -> dict:
    value = round(s.airspeed, 2)
    msg = mavlink2.MAVLink_vfr_hud_message(
        airspeed=value,
        groundspeed=round(s.groundspeed, 2),
        heading=int(s.heading) % 360,
        throttle=s.throttle,
        alt=round(s.alt_msl, 2),
        climb=round(-s.vd, 2),
    )
    return _envelope(drone_id, "airspeed", value, "m/s", s, link.pack(msg), utc_now_iso())


def camera(drone_id: str, link: MavlinkLink, s: State, *, object_key: str, size: int, index: int) -> dict:
    msg = mavlink2.MAVLink_camera_image_captured_message(
        time_boot_ms=s.boot_ms,
        time_utc=int(time.time() * 1_000_000),
        camera_id=0,
        lat=int(round(s.lat * 1e7)),
        lon=int(round(s.lon * 1e7)),
        alt=int(round(s.alt_msl * 1000)),
        relative_alt=int(round(s.alt_rel * 1000)),
        q=[1.0, 0.0, 0.0, 0.0],
        image_index=index,
        capture_result=1,
        file_url=object_key.encode(),
    )
    msg_json = _envelope(drone_id, "camera", size, "B", s, link.pack(msg), utc_now_iso())
    msg_json["object_key"] = object_key
    return msg_json


def corrupt(message: dict) -> dict:
    raw = bytearray(base64.b64decode(message["mavlink"]))
    raw[12] ^= 0x5A
    return message | {"mavlink": base64.b64encode(bytes(raw)).decode()}


BUILDERS = {"altitude": altitude, "battery": battery, "airspeed": airspeed}
