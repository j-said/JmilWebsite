from __future__ import annotations

import math
import random
from dataclasses import dataclass

EARTH_R = 6_371_000.0
STEP = 0.02

CRUISE_SPEED = 10.0
CLIMB_RATE = 3.0
DESCENT_RATE = 1.5
CELLS = 4
LOW_CELL_V = 3.55


@dataclass
class State:
    phase: str
    lat: float
    lon: float
    alt_rel: float
    alt_msl: float
    vn: float
    ve: float
    vd: float
    heading: float
    airspeed: float
    groundspeed: float
    throttle: int
    voltage: float
    current: float
    remaining: int
    boot_ms: int
    mission_no: int


class Drone:
    def __init__(self, drone_id: str, index: int, home: tuple[float, float], home_alt_msl: float, *, seed: int, anomalies: bool):
        self.id = drone_id
        self.index = index
        self.sysid = index + 1
        self.home = home
        self.home_alt_msl = home_alt_msl
        self.rng = random.Random(seed * 1000 + index)
        self.anomalies = anomalies

        self.cruise_alt = 50.0 + 15.0 * (index % 4)
        self.capacity_ah = (2.2, 1.8, 1.3)[index % 3]
        self.waypoints = self._survey(angle_deg=30 + 120 * index, distance=260 + 40 * index)

        self.t = 0.0
        self.x = self.y = 0.0
        self.alt = 0.0
        self.vx = self.vy = self.vz = 0.0
        self.heading = 0.0
        self.soc = 1.0
        self.current = 0.4
        self.phase = "PREFLIGHT"
        self.phase_t = 0.0
        self.wp = 0
        self.mission_no = 1
        self.wind = (self.rng.uniform(-3, 3), self.rng.uniform(-3, 3))
        self.gust = 0.0
        self.gust_left = 0.0
        self.baro_glitch_left = 0.0

    @staticmethod
    def _survey(angle_deg: float, distance: float) -> list[tuple[float, float, float | None]]:
        a = math.radians(angle_deg)
        cx, cy = distance * math.sin(a), distance * math.cos(a)
        ux, uy = math.cos(a), -math.sin(a)
        px, py = math.sin(a), math.cos(a)
        points = []
        for leg in range(5):
            off = (leg - 2) * 35
            ends = (-80, 80) if leg % 2 == 0 else (80, -80)
            for along in ends:
                points.append((cx + ux * along + px * off, cy + uy * along + py * off, None))
        return points

    def advance_to(self, t: float) -> None:
        while self.t + STEP <= t:
            self._step(STEP)
            self.t += STEP

    def _set_phase(self, phase: str) -> None:
        self.phase, self.phase_t = phase, 0.0

    def _fly_towards(self, tx: float, ty: float, speed: float) -> float:
        dx, dy = tx - self.x, ty - self.y
        dist = math.hypot(dx, dy)
        if dist > 0.5:
            v = min(speed, dist / 2 + 1)
            self.vx += (dx / dist * v - self.vx) * 0.08
            self.vy += (dy / dist * v - self.vy) * 0.08
            self.heading = math.degrees(math.atan2(dx, dy)) % 360
        else:
            self.vx *= 0.9
            self.vy *= 0.9
        return dist

    def _climb_to(self, target: float, rate: float) -> bool:
        diff = target - self.alt
        self.vz += (max(-rate, min(rate, diff)) - self.vz) * 0.1
        return abs(diff) < 0.3

    def _step(self, dt: float) -> None:
        self.phase_t += dt
        cell_v = self.voltage / CELLS

        if self.phase == "PREFLIGHT":
            self.vx = self.vy = self.vz = 0.0
            if self.phase_t > 3:
                self._set_phase("TAKEOFF")
        elif self.phase == "TAKEOFF":
            self._fly_towards(0, 0, 0)
            if self._climb_to(self.cruise_alt, CLIMB_RATE):
                self._set_phase("MISSION")
        elif self.phase == "MISSION":
            tx, ty, _ = self.waypoints[self.wp]
            target_alt = self.cruise_alt
            if self.anomalies and self.index == 1 and self.wp in (4, 5):
                target_alt = 126.0
            self._climb_to(target_alt, CLIMB_RATE)
            if self._fly_towards(tx, ty, CRUISE_SPEED) < 3:
                self.wp += 1
                if self.wp >= len(self.waypoints):
                    self._set_phase("RTL")
            if cell_v < LOW_CELL_V:
                self._set_phase("RTL")
        elif self.phase == "RTL":
            self._climb_to(max(self.cruise_alt, 40), CLIMB_RATE)
            if self._fly_towards(0, 0, CRUISE_SPEED) < 1.5:
                self._set_phase("LAND")
        elif self.phase == "LAND":
            self._fly_towards(0, 0, 1)
            self._climb_to(0, DESCENT_RATE)
            if self.alt <= 0.05:
                self.alt = 0.0
                self.vz = 0.0
                self._set_phase("LANDED")
        elif self.phase == "LANDED":
            self.vx = self.vy = self.vz = 0.0
            if self.phase_t > 8:
                self.soc = 1.0
                self.wp = 0
                self.mission_no += 1
                self._set_phase("PREFLIGHT")

        self.x += self.vx * dt
        self.y += self.vy * dt
        self.alt = max(0.0, self.alt + self.vz * dt)

        airborne = self.phase in ("TAKEOFF", "MISSION", "RTL", "LAND")
        speed = math.hypot(self.vx, self.vy)
        self.current = (14.0 + 0.35 * speed + 4.0 * max(self.vz, 0)) if airborne else 0.4
        self.soc = max(0.0, self.soc - self.current * dt / 3600 / self.capacity_ah)

        self.wind = (self.wind[0] + self.rng.gauss(0, 0.02), self.wind[1] + self.rng.gauss(0, 0.02))
        if self.gust_left > 0:
            self.gust_left -= dt
            if self.gust_left <= 0:
                self.gust = 0.0
        elif self.anomalies and airborne and self.rng.random() < 0.002 * dt / STEP / 50:
            self.gust, self.gust_left = self.rng.uniform(7, 10), 0.4
        if self.baro_glitch_left > 0:
            self.baro_glitch_left -= dt
        elif self.anomalies and airborne and self.rng.random() < 0.001 * dt / STEP / 50:
            self.baro_glitch_left = 0.15

    @property
    def voltage(self) -> float:
        soc = self.soc
        cell = 3.30 + 0.55 * soc + 0.35 * soc**4 - (0.25 if soc < 0.08 else 0.0)
        return CELLS * cell - self.current * 0.012

    def _latlon(self) -> tuple[float, float]:
        lat0, lon0 = self.home
        lat = lat0 + math.degrees(self.y / EARTH_R)
        lon = lon0 + math.degrees(self.x / (EARTH_R * math.cos(math.radians(lat0))))
        return lat, lon

    def state(self) -> State:
        lat, lon = self._latlon()
        ax, ay = self.vx - self.wind[0], self.vy - self.wind[1]
        airborne = self.alt > 0.2
        airspeed = math.hypot(ax, ay) + self.gust if airborne else 0.0
        alt = self.alt + (35.0 if self.baro_glitch_left > 0 else 0.0)
        return State(
            phase=self.phase,
            lat=lat,
            lon=lon,
            alt_rel=alt,
            alt_msl=self.home_alt_msl + alt,
            vn=self.vy,
            ve=self.vx,
            vd=-self.vz,
            heading=self.heading,
            airspeed=airspeed,
            groundspeed=math.hypot(self.vx, self.vy),
            throttle=int(min(100, 35 + self.current * 1.6)) if airborne else 0,
            voltage=self.voltage,
            current=self.current,
            remaining=max(0, min(100, round(self.soc * 100))),
            boot_ms=int(self.t * 1000),
            mission_no=self.mission_no,
        )
