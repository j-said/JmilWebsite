from datetime import timedelta

import pytest
from conftest import NOW, corrupt, make_message

from common.telemetry import InvalidMessage, apply_deltas, normalize, validate


def test_valid_message_has_no_errors():
    assert validate(make_message(), now=NOW) == []


@pytest.mark.parametrize(
    ("patch", "error"),
    [
        ({"sensor_type": "humidity"}, "sensor_type"),
        ({"value": "12"}, "value"),
        ({"location": {"lat": 120, "lon": 0}}, "location"),
        ({"measured_at": "2026-12-06 10:00:00"}, "measured_at"),
        ({"measured_at": "2027-01-01T00:00:00Z"}, "future"),
        ({"sensor_id": "has space"}, "sensor_id"),
    ],
)
def test_contract_errors(patch, error):
    errors = validate(make_message() | patch, now=NOW)
    assert any(error in e for e in errors), errors


def test_missing_fields_are_listed():
    msg = make_message()
    del msg["value"], msg["unit"]
    assert validate(msg, now=NOW) == ["value: required", "unit: required"]


def test_altitude_is_converted_to_metres():
    r = normalize(make_message("altitude", 45_000), message_id="m1", now=NOW)
    assert (r.value, r.unit, r.raw_value, r.raw_unit) == (45.0, "m", 45_000, "mm")
    assert r.status == "ok"
    assert r.mavlink["msg"] == "GLOBAL_POSITION_INT"
    assert r.extra["heading_deg"] == 90


def test_altitude_above_ceiling_is_anomaly():
    r = normalize(make_message("altitude", 131_000), message_id="m1", now=NOW)
    assert r.flags == ["above_ceiling"] and r.status == "anomaly"


@pytest.mark.parametrize(
    ("mv", "flag", "status"), [(15_600, None, "ok"), (13_800, "battery_low", "warning"), (13_000, "battery_critical", "anomaly")]
)
def test_battery_thresholds(mv, flag, status):
    r = normalize(make_message("battery", mv), message_id="m1", now=NOW)
    assert r.unit == "V" and r.value == mv / 1000
    assert r.flags == ([flag] if flag else []) and r.status == status
    assert r.extra["remaining_pct"] == 72 and r.extra["current_a"] == 12.5


def test_airspeed_extra_and_overspeed():
    r = normalize(make_message("airspeed", 27.0), message_id="m1", now=NOW)
    assert r.extra["kmh"] == 97.2 and "overspeed" in r.flags


def test_camera_requires_matching_frame():
    r = normalize(make_message("camera"), message_id="m1", now=NOW)
    assert r.object_key.startswith("camera/") and r.extra["image_index"] == 3
    with pytest.raises(InvalidMessage, match="file_url"):
        normalize(make_message("camera") | {"object_key": "camera/other.jpg"}, message_id="m1", now=NOW)


def test_value_must_match_frame():
    msg = make_message("altitude", 45_000) | {"value": 46_000}
    with pytest.raises(InvalidMessage, match="relative_alt"):
        normalize(msg, message_id="m1", now=NOW)


def test_frame_type_must_match_sensor():
    battery_frame = make_message("battery")["mavlink"]
    with pytest.raises(InvalidMessage, match="GLOBAL_POSITION_INT"):
        normalize(make_message("altitude") | {"mavlink": battery_frame}, message_id="m1", now=NOW)


def test_corrupted_frame_is_rejected():
    msg = make_message("altitude")
    msg["mavlink"] = corrupt(msg["mavlink"])
    with pytest.raises(InvalidMessage, match="CRC"):
        normalize(msg, message_id="m1", now=NOW)


def test_mqtt_client_cannot_spoof_drone():
    with pytest.raises(InvalidMessage, match="MQTT client"):
        normalize(make_message() | {"mqtt_client": "uav-02"}, message_id="m1", now=NOW)


def test_unit_must_be_wire_unit():
    with pytest.raises(InvalidMessage, match="unit"):
        normalize(make_message("altitude") | {"unit": "m"}, message_id="m1", now=NOW)


def test_gps_mismatch_flag():
    msg = make_message("altitude") | {"location": {"lat": 50.46, "lon": 30.5234}}
    assert "gps_mismatch" in normalize(msg, message_id="m1", now=NOW).flags


def test_deltas_use_previous_value_and_batch_order():
    t = [NOW + timedelta(milliseconds=50 * i) for i in range(3)]
    readings = [
        normalize(make_message("altitude", v, at=ts), message_id=str(i), now=NOW)
        for i, (v, ts) in enumerate(zip([46_000, 45_000, 47_000], t, strict=True))
    ]
    readings.reverse()
    apply_deltas(readings, {"uav-01-altitude": (44.5, NOW - timedelta(milliseconds=50))})
    by_time = sorted(readings, key=lambda r: r.measured_at)
    assert [r.delta for r in by_time] == [1.5, -1.0, 2.0]
    assert all("altitude_jump" in r.flags for r in by_time)


def test_airspeed_spike():
    a = normalize(make_message("airspeed", 12.0), message_id="a", now=NOW)
    b = normalize(make_message("airspeed", 19.0, at=NOW + timedelta(milliseconds=100)), message_id="b", now=NOW)
    apply_deltas([a, b], {})
    assert a.delta is None and b.delta == 7.0 and "airspeed_spike" in b.flags
