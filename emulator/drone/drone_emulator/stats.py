from __future__ import annotations

import logging
import time
from collections import Counter

log = logging.getLogger("emulator.stats")


class Stats:
    def __init__(self):
        self.sent = Counter()
        self.errors = Counter()
        self.last_errors: dict[str, str] = {}
        self.started = time.monotonic()
        self._last_total = 0
        self._last_t = self.started

    def ok(self, sensor_type: str) -> None:
        self.sent[sensor_type] += 1

    def fail(self, sensor_type: str, reason: str) -> None:
        self.errors[sensor_type] += 1
        if self.last_errors.get(sensor_type) != reason:
            log.warning("%s: send failed: %s", sensor_type, reason)
        self.last_errors[sensor_type] = reason

    def report(self, final: bool = False) -> None:
        now = time.monotonic()
        total, errors = sum(self.sent.values()), sum(self.errors.values())
        rate = (total - self._last_total) / max(now - self._last_t, 1e-6)
        self._last_total, self._last_t = total, now
        per_type = " ".join(f"{k}={self.sent[k]}/{self.errors[k]}" for k in sorted(set(self.sent) | set(self.errors)))
        prefix = "FINAL" if final else f"t={now - self.started:5.0f}s"
        log.info("%s sent=%d errors=%d rate=%.0f msg/s [sent/errors: %s]", prefix, total, errors, rate, per_type)
