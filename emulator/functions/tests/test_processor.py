import json
from datetime import timedelta

import pytest
from conftest import NOW, corrupt, make_message

import processor


class FakeStore:
    def __init__(self, fail=False):
        self.saved = []
        self.fail = fail

    def previous_values(self, readings):
        return {}

    def save(self, readings):
        if self.fail:
            raise RuntimeError("db down")
        self.saved.extend(readings)


class FakeRaw:
    def __init__(self):
        self.items = []

    def put(self, readings):
        self.items.extend(readings)


def record(msg, mid, receive_count=1):
    body = msg if isinstance(msg, str) else json.dumps(msg)
    return {
        "messageId": mid,
        "body": body,
        "attributes": {"ApproximateReceiveCount": str(receive_count)},
        "messageAttributes": {},
    }


@pytest.fixture
def fakes(monkeypatch):
    store, raw = FakeStore(), FakeRaw()
    monkeypatch.setattr(processor, "clients", lambda: (store, raw, None))
    monkeypatch.delenv("MEDIA_BUCKET", raising=False)
    monkeypatch.setattr("common.telemetry.MAX_CLOCK_SKEW", timedelta(days=3650))
    return store, raw


def test_bad_message_fails_alone(fakes):
    store, raw = fakes
    good = [make_message(t, at=NOW + timedelta(milliseconds=i)) for i, t in enumerate(("altitude", "battery", "airspeed"))]
    poison = make_message("altitude")
    poison["mavlink"] = corrupt(poison["mavlink"])
    event = {"Records": [record(m, f"ok-{i}") for i, m in enumerate(good)] + [record(poison, "bad"), record("{oops", "notjson")]}

    result = processor.handler(event, None)

    assert result == {"batchItemFailures": [{"itemIdentifier": "bad"}, {"itemIdentifier": "notjson"}]}
    assert sorted(r.sensor_type for r in store.saved) == ["airspeed", "altitude", "battery"]
    assert len(raw.items) == 3


def test_storage_failure_retries_whole_batch(fakes, monkeypatch):
    store = FakeStore(fail=True)
    monkeypatch.setattr(processor, "clients", lambda: (store, FakeRaw(), None))
    event = {"Records": [record(make_message(), "a"), record(make_message("battery"), "b")]}
    assert processor.handler(event, None) == {"batchItemFailures": [{"itemIdentifier": "a"}, {"itemIdentifier": "b"}]}


def test_transport_attribute(fakes):
    store, _ = fakes
    rec = record(make_message(), "a")
    rec["messageAttributes"] = {"transport": {"stringValue": "http", "dataType": "String"}}
    processor.handler(
        {"Records": [rec, record(make_message("battery") | {"transport": "mqtt", "mqtt_client": "uav-01"}, "b")]}, None
    )
    assert {r.sensor_type: r.transport for r in store.saved} == {"altitude": "http", "battery": "mqtt"}
