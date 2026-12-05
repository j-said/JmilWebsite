import json
import os
import re
from datetime import timedelta

import pytest
from conftest import NOW, make_message

import migrate
from common.store import ReadingStore
from common.telemetry import apply_deltas, normalize

DSN = os.environ.get("PG_DSN")
psycopg = pytest.importorskip("psycopg")
pytestmark = pytest.mark.skipif(not DSN, reason="set PG_DSN to run SQL tests")


class PgDataApi:
    def __init__(self, conn):
        self.conn = conn

    @staticmethod
    def _sql(sql):
        return re.sub(r"(?<!:):([a-z_]+)", r"%(\1)s", sql)

    @staticmethod
    def _params(params):
        return {k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in (params or {}).items()}

    def query(self, sql, params=None):
        with self.conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
            cur.execute(self._sql(sql), self._params(params))
            return cur.fetchall()

    def execute(self, sql, params=None):
        with self.conn.cursor() as cur:
            cur.execute(self._sql(sql), self._params(params))
            return cur.rowcount

    def execute_many(self, sql, rows):
        with self.conn.cursor() as cur:
            cur.executemany(self._sql(sql), [self._params(r) for r in rows])


@pytest.fixture
def db():
    with psycopg.connect(DSN, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS measurements, sensors")
        api = PgDataApi(conn)
        for stmt in migrate.statements(migrate.SCHEMA.read_text()):
            api.execute(stmt)
        yield api


def readings(values, start=NOW, step_ms=100, kind="altitude"):
    return [
        normalize(make_message(kind, v, at=start + timedelta(milliseconds=step_ms * i)), message_id=f"m{i}", now=NOW)
        for i, v in enumerate(values)
    ]


def test_schema_is_idempotent(db):
    for stmt in migrate.statements(migrate.SCHEMA.read_text()):
        db.execute(stmt)


def test_save_history_and_idempotency(db):
    store = ReadingStore(db)
    batch = readings([40_000, 41_000, 42_000])
    apply_deltas(batch, store.previous_values(batch))
    store.save(batch)
    store.save(batch)

    hist = store.history("uav-01-altitude", NOW - timedelta(seconds=1), NOW + timedelta(seconds=1), 10)
    assert [h["value"] for h in hist] == [42.0, 41.0, 40.0]
    assert hist[0]["measured_at"] == "2026-12-06T10:00:00.200Z"
    assert hist[0]["location"]["lat"] == pytest.approx(50.4501)
    assert hist[0]["extra"]["heading_deg"] == 90

    nxt = readings([43_000], start=NOW + timedelta(milliseconds=300))
    prev = store.previous_values(nxt)
    assert prev["uav-01-altitude"][0] == 42.0
    apply_deltas(nxt, prev)
    assert nxt[0].delta == 1.0

    limited = store.history("uav-01-altitude", NOW, NOW + timedelta(seconds=1), 2)
    assert len(limited) == 2


def test_sensor_row_keeps_latest(db):
    store = ReadingStore(db)
    store.save(readings([40_000], start=NOW + timedelta(seconds=5)))
    store.save(readings([10_000], start=NOW))
    store.save(readings([10_000], kind="battery"))
    sensors = {s["sensor_id"]: s for s in store.sensors()}
    assert sensors["uav-01-altitude"]["value"] == 40.0
    assert sensors["uav-01-battery"]["unit"] == "V"
    assert sensors["uav-01-battery"]["status"] == "anomaly" and sensors["uav-01-battery"]["flags"] == ["battery_critical"]
