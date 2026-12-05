from __future__ import annotations

import logging
import re
from pathlib import Path

from common.db import DataApi

log = logging.getLogger()
log.setLevel("INFO")

SCHEMA = Path(__file__).with_name("schema.sql")


def statements(sql: str) -> list[str]:
    sql = re.sub(r"--[^\n]*", "", sql)
    return [s.strip() for s in re.split(r";\s*$", sql, flags=re.MULTILINE) if s.strip()]


def handler(event, context):
    db = DataApi.from_env(resume_wait=90)
    applied = 0
    for stmt in statements(SCHEMA.read_text()):
        db.execute(stmt)
        applied += 1
    log.info("schema applied", extra={"statements": applied})
    return {"applied": applied}
