import pytest

from common import mavlink

pymavlink = pytest.importorskip("pymavlink.dialects.v20.common", reason="pymavlink cross-check")


def _pack(msg, seq=7, sysid=2, compid=1):
    mav = pymavlink.MAVLink(None, srcSystem=sysid, srcComponent=compid)
    mav.seq = seq
    return msg.pack(mav)


CASES = [
    pymavlink.MAVLink_global_position_int_message(1234, 504501000, 305234000, 230000, 45000, 120, -40, -150, 9000),
    pymavlink.MAVLink_sys_status_message(0x3F, 0x3F, 0x3F, 250, 15600, 1250, 0, 0, 0, 0, 0, 0, 72, 0, 0, 0),
    pymavlink.MAVLink_vfr_hud_message(12.5, 11.75, 90, 55, 230.0, -0.5),
    pymavlink.MAVLink_camera_image_captured_message(
        1000, 1765015200000000, 0, 504501000, 305234000, 230000, 45000, [1, 0, 0, 0], 3, 1, b"camera/uav-01-camera/x.jpg"
    ),
]


@pytest.mark.parametrize("msg", CASES, ids=lambda m: m.get_type())
def test_decodes_frames_built_by_pymavlink(msg):
    frame = mavlink.decode(_pack(msg))
    assert frame.name == msg.get_type()
    assert (frame.seq, frame.sysid, frame.compid) == (7, 2, 1)
    for name in msg.get_fieldnames():
        expected = getattr(msg, name)
        got = frame.fields[name]
        if isinstance(expected, bytes):
            expected = expected.decode()
        if isinstance(expected, float) or isinstance(got, float):
            assert got == pytest.approx(expected, rel=1e-6)
        elif isinstance(expected, list):
            assert got == pytest.approx(expected)
        else:
            assert got == expected, name


@pytest.mark.parametrize("msg", CASES, ids=lambda m: m.get_type())
def test_encoder_matches_pymavlink_bytes(msg):
    values = {n: getattr(msg, n) for n in msg.get_fieldnames()}
    assert mavlink.encode(msg.get_type(), values, seq=7, sysid=2, compid=1) == _pack(msg)


def test_corrupted_byte_fails_crc():
    raw = bytearray(_pack(CASES[0]))
    raw[14] ^= 0xFF
    with pytest.raises(mavlink.MavlinkError, match="bad CRC"):
        mavlink.decode(bytes(raw))


def test_rejects_garbage():
    with pytest.raises(mavlink.MavlinkError):
        mavlink.decode_b64("not base64!!")
    with pytest.raises(mavlink.MavlinkError, match="magic"):
        mavlink.decode(b"\xfe" + b"\0" * 20)
