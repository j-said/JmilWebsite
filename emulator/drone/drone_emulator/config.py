from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

MIN_INTERVAL_MS, MAX_INTERVAL_MS = 20, 100
SENSOR_TYPES = ("altitude", "battery", "airspeed")


class ConfigError(ValueError):
    pass


def load_env_file(path: str | Path) -> None:
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def _num(name: str, default, cast=float):
    raw = os.environ.get(name, "").strip()
    try:
        return cast(raw) if raw else default
    except ValueError:
        raise ConfigError(f"{name}: {cast.__name__} expected, got {raw!r}") from None


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    return default if not raw else raw in ("1", "true", "yes", "on")


@dataclass
class Config:
    transport: str = "http"
    api_url: str = ""
    api_key: str = ""
    drone_ids: list[str] = field(default_factory=lambda: ["uav-01", "uav-02", "uav-03"])
    intervals_ms: dict[str, int] = field(default_factory=lambda: {"altitude": 50, "battery": 100, "airspeed": 40})
    camera_enabled: bool = True
    camera_period_s: tuple[float, float] = (10.0, 30.0)
    duration_s: float = 600.0
    home: tuple[float, float] = (50.3880, 30.6195)
    home_alt_msl_m: float = 180.0
    mqtt_endpoint: str = ""
    mqtt_port: int = 8883
    mqtt_cert_dir: str = "certs"
    mqtt_topic_root: str = "jmil/drones"
    max_in_flight: int = 64
    log_interval_s: float = 5.0
    anomalies: bool = True
    seed: int = 42

    @classmethod
    def from_env(cls) -> Config:
        cfg = cls()
        cfg.transport = os.environ.get("TRANSPORT", cfg.transport).strip().lower()
        cfg.api_url = os.environ.get("API_URL", "").strip().rstrip("/")
        cfg.api_key = os.environ.get("API_KEY", "").strip()

        if ids := os.environ.get("DRONE_IDS", "").strip():
            cfg.drone_ids = [d.strip() for d in ids.split(",") if d.strip()]
        elif count := _num("DRONES", 0, int):
            cfg.drone_ids = [f"uav-{i:02d}" for i in range(1, count + 1)]

        for sensor in SENSOR_TYPES:
            cfg.intervals_ms[sensor] = _num(f"RATE_{sensor.upper()}_MS", cfg.intervals_ms[sensor], int)

        cfg.camera_enabled = _bool("CAMERA_ENABLED", cfg.camera_enabled)
        cfg.camera_period_s = (_num("CAMERA_MIN_S", 10), _num("CAMERA_MAX_S", 30))
        cfg.duration_s = _num("DURATION_S", cfg.duration_s)
        cfg.home = (_num("HOME_LAT", cfg.home[0]), _num("HOME_LON", cfg.home[1]))
        cfg.home_alt_msl_m = _num("HOME_ALT_MSL_M", cfg.home_alt_msl_m)
        cfg.mqtt_endpoint = os.environ.get("MQTT_ENDPOINT", "").strip()
        cfg.mqtt_port = _num("MQTT_PORT", cfg.mqtt_port, int)
        cfg.mqtt_cert_dir = os.environ.get("MQTT_CERT_DIR", cfg.mqtt_cert_dir)
        cfg.mqtt_topic_root = os.environ.get("MQTT_TOPIC_ROOT", cfg.mqtt_topic_root).strip("/")
        cfg.max_in_flight = _num("MAX_IN_FLIGHT", cfg.max_in_flight, int)
        cfg.log_interval_s = _num("LOG_INTERVAL_S", cfg.log_interval_s)
        cfg.anomalies = _bool("ANOMALIES", cfg.anomalies)
        cfg.seed = _num("SEED", cfg.seed, int)
        cfg.validate()
        return cfg

    def validate(self) -> None:
        errors = []
        if self.transport not in ("http", "mqtt"):
            errors.append("TRANSPORT: http or mqtt")
        if not self.api_url and (self.transport == "http" or self.camera_enabled):
            errors.append("API_URL: required (telemetry over HTTP, camera uploads)")
        if self.api_url and not self.api_url.startswith(("http://", "https://")):
            errors.append("API_URL: must start with http:// or https://")
        if not self.api_key and (self.transport == "http" or self.camera_enabled):
            errors.append("API_KEY: required")
        if self.transport == "mqtt" and not self.mqtt_endpoint:
            errors.append("MQTT_ENDPOINT: required for TRANSPORT=mqtt")
        if not 1 <= len(self.drone_ids) <= 9:
            errors.append("DRONES: 1..9")
        for sensor, ms in self.intervals_ms.items():
            if not MIN_INTERVAL_MS <= ms <= MAX_INTERVAL_MS:
                errors.append(f"RATE_{sensor.upper()}_MS: {MIN_INTERVAL_MS}..{MAX_INTERVAL_MS} ms, got {ms}")
        lo, hi = self.camera_period_s
        if self.camera_enabled and not 10 <= lo <= hi <= 30:
            errors.append("CAMERA_MIN_S/CAMERA_MAX_S: 10 <= min <= max <= 30")
        if self.duration_s < 0:
            errors.append("DURATION_S: >= 0 (0 = until stopped)")
        if errors:
            raise ConfigError("; ".join(errors))

    def describe(self) -> str:
        rates = ", ".join(f"{k}={v}ms" for k, v in self.intervals_ms.items())
        target = self.mqtt_endpoint if self.transport == "mqtt" else f"{self.api_url}/telemetry"
        cam = f"camera every {self.camera_period_s[0]:g}-{self.camera_period_s[1]:g}s" if self.camera_enabled else "camera off"
        return (
            f"transport={self.transport} target={target} drones={','.join(self.drone_ids)} "
            f"rates: {rates}; {cam}; duration={self.duration_s:g}s"
        )
