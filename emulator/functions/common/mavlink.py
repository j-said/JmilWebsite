from __future__ import annotations

import base64
import binascii
import struct
from dataclasses import dataclass, field

MAGIC_V2 = 0xFD
HEADER_LEN = 10
SIGNATURE_LEN = 13
IFLAG_SIGNED = 0x01


class MavlinkError(ValueError):
    pass


@dataclass(frozen=True)
class MessageSpec:
    msgid: int
    name: str
    crc_extra: int
    fields: tuple[tuple[str, str], ...]
    _struct: struct.Struct = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        object.__setattr__(self, "_struct", struct.Struct("<" + "".join(c for _, c in self.fields)))

    @property
    def size(self) -> int:
        return self._struct.size

    def unpack(self, payload: bytes) -> dict:
        values = list(self._struct.unpack(payload.ljust(self.size, b"\0")))
        out = {}
        for name, code in self.fields:
            count = int(code[:-1]) if code[:-1].isdigit() and code[-1] != "s" else 1
            if count > 1:
                out[name] = values[:count]
                del values[:count]
                continue
            value = values.pop(0)
            if code.endswith("s"):
                value = value.split(b"\0", 1)[0].decode("utf-8", errors="replace")
            out[name] = value
        return out

    def pack(self, values: dict) -> bytes:
        flat = []
        for name, code in self.fields:
            value = values.get(name, 0)
            if code.endswith("s"):
                flat.append(value.encode() if isinstance(value, str) else (value or b""))
            elif code[:-1].isdigit():
                flat.extend(value or [0] * int(code[:-1]))
            else:
                flat.append(value)
        return self._struct.pack(*flat)


MESSAGES: dict[int, MessageSpec] = {
    spec.msgid: spec
    for spec in (
        MessageSpec(
            1,
            "SYS_STATUS",
            124,
            (
                ("onboard_control_sensors_present", "I"),
                ("onboard_control_sensors_enabled", "I"),
                ("onboard_control_sensors_health", "I"),
                ("load", "H"),
                ("voltage_battery", "H"),
                ("current_battery", "h"),
                ("drop_rate_comm", "H"),
                ("errors_comm", "H"),
                ("errors_count1", "H"),
                ("errors_count2", "H"),
                ("errors_count3", "H"),
                ("errors_count4", "H"),
                ("battery_remaining", "b"),
                ("onboard_control_sensors_present_extended", "I"),
                ("onboard_control_sensors_enabled_extended", "I"),
                ("onboard_control_sensors_health_extended", "I"),
            ),
        ),
        MessageSpec(
            33,
            "GLOBAL_POSITION_INT",
            104,
            (
                ("time_boot_ms", "I"),
                ("lat", "i"),
                ("lon", "i"),
                ("alt", "i"),
                ("relative_alt", "i"),
                ("vx", "h"),
                ("vy", "h"),
                ("vz", "h"),
                ("hdg", "H"),
            ),
        ),
        MessageSpec(
            74,
            "VFR_HUD",
            20,
            (
                ("airspeed", "f"),
                ("groundspeed", "f"),
                ("alt", "f"),
                ("climb", "f"),
                ("heading", "h"),
                ("throttle", "H"),
            ),
        ),
        MessageSpec(
            263,
            "CAMERA_IMAGE_CAPTURED",
            133,
            (
                ("time_utc", "Q"),
                ("time_boot_ms", "I"),
                ("lat", "i"),
                ("lon", "i"),
                ("alt", "i"),
                ("relative_alt", "i"),
                ("q", "4f"),
                ("image_index", "i"),
                ("camera_id", "B"),
                ("capture_result", "b"),
                ("file_url", "205s"),
            ),
        ),
    )
}

MESSAGES_BY_NAME = {spec.name: spec for spec in MESSAGES.values()}


@dataclass(frozen=True)
class Frame:
    msgid: int
    name: str
    seq: int
    sysid: int
    compid: int
    fields: dict

    def summary(self) -> dict:
        return {"msg": self.name, "msgid": self.msgid, "sysid": self.sysid, "compid": self.compid, "seq": self.seq}


def x25_crc(data: bytes, crc: int = 0xFFFF) -> int:
    for byte in data:
        tmp = byte ^ (crc & 0xFF)
        tmp = (tmp ^ (tmp << 4)) & 0xFF
        crc = ((crc >> 8) ^ (tmp << 8) ^ (tmp << 3) ^ (tmp >> 4)) & 0xFFFF
    return crc


def decode(frame: bytes) -> Frame:
    if len(frame) < HEADER_LEN + 2:
        raise MavlinkError(f"frame too short: {len(frame)} bytes")
    if frame[0] != MAGIC_V2:
        raise MavlinkError(f"not a MAVLink v2 frame (magic 0x{frame[0]:02X})")

    length, incompat, _compat, seq, sysid, compid = frame[1:7]
    msgid = int.from_bytes(frame[7:10], "little")
    if incompat & ~IFLAG_SIGNED:
        raise MavlinkError(f"unsupported incompat flags 0x{incompat:02X}")

    expected = HEADER_LEN + length + 2 + (SIGNATURE_LEN if incompat & IFLAG_SIGNED else 0)
    if len(frame) != expected:
        raise MavlinkError(f"frame length {len(frame)} != {expected}")

    spec = MESSAGES.get(msgid)
    if spec is None:
        raise MavlinkError(f"unsupported message id {msgid}")
    if length > spec.size:
        raise MavlinkError(f"{spec.name}: payload {length} B > {spec.size} B")

    payload = frame[HEADER_LEN : HEADER_LEN + length]
    (crc,) = struct.unpack_from("<H", frame, HEADER_LEN + length)
    calc = x25_crc(bytes([spec.crc_extra]), x25_crc(frame[1 : HEADER_LEN + length]))
    if crc != calc:
        raise MavlinkError(f"{spec.name}: bad CRC 0x{crc:04X}, expected 0x{calc:04X}")

    return Frame(msgid, spec.name, seq, sysid, compid, spec.unpack(payload))


def decode_b64(text: str) -> Frame:
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise MavlinkError(f"mavlink is not valid base64: {exc}") from None
    return decode(raw)


def encode(name: str, values: dict, *, seq: int = 0, sysid: int = 1, compid: int = 1) -> bytes:
    spec = MESSAGES_BY_NAME[name]
    payload = spec.pack(values).rstrip(b"\0") or b"\0"
    header = bytes([MAGIC_V2, len(payload), 0, 0, seq & 0xFF, sysid, compid]) + spec.msgid.to_bytes(3, "little")
    crc = x25_crc(bytes([spec.crc_extra]), x25_crc(header[1:] + payload))
    return header + payload + struct.pack("<H", crc)
