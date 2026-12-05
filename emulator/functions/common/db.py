from __future__ import annotations

import json
import logging
import os
import time

import boto3
from botocore.exceptions import ClientError

log = logging.getLogger(__name__)


class DatabaseUnavailable(RuntimeError):
    pass


def _param(name: str, value) -> dict:
    if value is None:
        v = {"isNull": True}
    elif isinstance(value, bool):
        v = {"booleanValue": value}
    elif isinstance(value, int):
        v = {"longValue": value}
    elif isinstance(value, float):
        v = {"doubleValue": value}
    elif isinstance(value, (dict, list)):
        v = {"stringValue": json.dumps(value, separators=(",", ":"))}
    else:
        v = {"stringValue": str(value)}
    return {"name": name, "value": v}


def _is_resuming(exc: ClientError) -> bool:
    err = exc.response.get("Error", {})
    text = f"{err.get('Code', '')} {err.get('Message', '')}".lower()
    return "resuming" in text


class DataApi:
    def __init__(self, *, cluster_arn: str, secret_arn: str, database: str, client=None, resume_wait: float = 20.0):
        self.cluster_arn = cluster_arn
        self.secret_arn = secret_arn
        self.database = database
        self.client = client or boto3.client("rds-data")
        self.resume_wait = resume_wait

    @classmethod
    def from_env(cls, **kwargs) -> DataApi:
        return cls(
            cluster_arn=os.environ["DB_CLUSTER_ARN"],
            secret_arn=os.environ["DB_SECRET_ARN"],
            database=os.environ.get("DB_NAME", "telemetry"),
            **kwargs,
        )

    def _call(self, fn, **kwargs):
        deadline = time.monotonic() + self.resume_wait
        delay = 1.0
        while True:
            try:
                return fn(resourceArn=self.cluster_arn, secretArn=self.secret_arn, database=self.database, **kwargs)
            except ClientError as exc:
                if not _is_resuming(exc):
                    raise
                if time.monotonic() + delay > deadline:
                    raise DatabaseUnavailable("database is resuming, retry later") from exc
                log.info("database is resuming, waiting %.0fs", delay)
                time.sleep(delay)
                delay = min(delay * 2, 5.0)

    def query(self, sql: str, params: dict | None = None) -> list[dict]:
        resp = self._call(
            self.client.execute_statement,
            sql=sql,
            parameters=[_param(k, v) for k, v in (params or {}).items()],
            formatRecordsAs="JSON",
        )
        return json.loads(resp.get("formattedRecords") or "[]")

    def execute(self, sql: str, params: dict | None = None) -> int:
        resp = self._call(
            self.client.execute_statement,
            sql=sql,
            parameters=[_param(k, v) for k, v in (params or {}).items()],
        )
        return resp.get("numberOfRecordsUpdated", 0)

    def execute_many(self, sql: str, rows: list[dict]) -> None:
        if rows:
            self._call(
                self.client.batch_execute_statement,
                sql=sql,
                parameterSets=[[_param(k, v) for k, v in row.items()] for row in rows],
            )
