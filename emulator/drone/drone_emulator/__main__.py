from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import random
import signal
import sys

from . import camera, messages
from .config import Config, ConfigError, load_env_file
from .flight import Drone
from .stats import Stats
from .transport import ApiClient, HttpTransport, MqttTransport, SendError

log = logging.getLogger("emulator")


class Emulator:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.stats = Stats()
        self.stop = asyncio.Event()
        self.api = ApiClient(cfg) if cfg.api_url else None
        self.transport = MqttTransport(cfg) if cfg.transport == "mqtt" else HttpTransport(self.api)
        self.inflight = asyncio.Semaphore(cfg.max_in_flight)
        self.tasks: set[asyncio.Task] = set()
        self.drones = [
            Drone(d, i, cfg.home, cfg.home_alt_msl_m, seed=cfg.seed, anomalies=cfg.anomalies) for i, d in enumerate(cfg.drone_ids)
        ]
        self.links = {d.id: messages.MavlinkLink(d.sysid, messages.MAV_COMP_ID_AUTOPILOT1) for d in self.drones}
        self.camera_links = {d.id: messages.MavlinkLink(d.sysid, messages.MAV_COMP_ID_CAMERA) for d in self.drones}
        self.loop = asyncio.get_running_loop()
        self.t0 = self.loop.time()

    def state(self, drone: Drone):
        drone.advance_to(self.loop.time() - self.t0)
        return drone.state()

    async def _send(self, drone_id: str, sensor_type: str, message: dict) -> None:
        try:
            await self.transport.send(drone_id, message)
            self.stats.ok(sensor_type)
        except SendError as exc:
            self.stats.fail(sensor_type, str(exc))
        except Exception as exc:
            self.stats.fail(sensor_type, f"{type(exc).__name__}: {exc}")
        finally:
            self.inflight.release()

    async def dispatch(self, drone_id: str, sensor_type: str, message: dict) -> None:
        await self.inflight.acquire()
        task = asyncio.create_task(self._send(drone_id, sensor_type, message))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def sensor_loop(self, drone: Drone, sensor_type: str) -> None:
        interval = self.cfg.intervals_ms[sensor_type] / 1000
        build = messages.BUILDERS[sensor_type]
        await asyncio.sleep(random.uniform(0, interval))
        next_at = self.loop.time()
        while not self.stop.is_set():
            await self.dispatch(drone.id, sensor_type, build(drone.id, self.links[drone.id], self.state(drone)))
            next_at += interval
            delay = next_at - self.loop.time()
            if delay < -interval:
                next_at = self.loop.time()
            await asyncio.sleep(max(delay, 0))

    async def camera_loop(self, drone: Drone) -> None:
        lo, hi = self.cfg.camera_period_s
        index = 0
        await asyncio.sleep(random.uniform(2, lo))
        while not self.stop.is_set():
            s = self.state(drone)
            if s.alt_rel > 2:
                index += 1
                await self.capture(drone, s, index)
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=random.uniform(lo, hi))
            except TimeoutError:
                pass

    async def capture(self, drone: Drone, s, index: int) -> None:
        sensor_id = f"{drone.id}-camera"
        try:
            image = await asyncio.to_thread(camera.snapshot, drone.id, s, index)
            presigned = await self.api.presign_upload(sensor_id, "image/jpeg")
            await self.api.upload(presigned, image, f"{index:04d}.jpg")
        except Exception as exc:
            self.stats.fail("camera", f"upload: {exc}")
            return
        message = messages.camera(
            drone.id, self.camera_links[drone.id], s, object_key=presigned["object_key"], size=len(image), index=index
        )
        log.info("%s: snapshot %d uploaded (%d KB) -> %s", drone.id, index, len(image) // 1024, presigned["object_key"])
        await self.dispatch(drone.id, "camera", message)

    async def send_bad(self, poison: int, invalid: int) -> None:
        drone = self.drones[0]
        for i in range(poison):
            msg = messages.corrupt(messages.altitude(drone.id, self.links[drone.id], self.state(drone)))
            log.warning("poison %d/%d: valid JSON, corrupted MAVLink frame -> should end up in the DLQ", i + 1, poison)
            await self.dispatch(drone.id, "poison", msg)
            await asyncio.sleep(0.05)
        for i in range(invalid):
            msg = messages.battery(drone.id, self.links[drone.id], self.state(drone))
            del msg["value"]
            msg["sensor_type"] = "humidity"
            if self.cfg.transport == "http":
                try:
                    await self.api.post_telemetry(msg)
                    log.error("invalid %d/%d was accepted", i + 1, invalid)
                except SendError as exc:
                    log.info("invalid %d/%d rejected as expected: %s", i + 1, invalid, exc)
            else:
                await self.dispatch(drone.id, "invalid", msg)

    async def reporter(self) -> None:
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), timeout=self.cfg.log_interval_s)
            except TimeoutError:
                self.stats.report()
                phases = " ".join(f"{d.id}:{d.phase}/{d.state().alt_rel:.0f}m/{d.voltage:.1f}V" for d in self.drones)
                log.info("fleet %s", phases)

    async def run(self, *, poison: int = 0, invalid: int = 0) -> int:
        log.info("starting: %s", self.cfg.describe())
        await self.transport.start(self.cfg.drone_ids)
        if poison or invalid:
            await self.send_bad(poison, invalid)

        workers = [asyncio.create_task(self.reporter())]
        for drone in self.drones:
            workers += [asyncio.create_task(self.sensor_loop(drone, t)) for t in messages.BUILDERS]
            if self.cfg.camera_enabled:
                workers.append(asyncio.create_task(self.camera_loop(drone)))

        try:
            if self.cfg.duration_s:
                await asyncio.wait_for(self.stop.wait(), timeout=self.cfg.duration_s)
            else:
                await self.stop.wait()
        except TimeoutError:
            log.info("duration of %.0fs reached, stopping", self.cfg.duration_s)
        self.stop.set()
        for w in workers:
            w.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        if self.tasks:
            await asyncio.wait(self.tasks, timeout=15)
        await self.transport.close()
        if self.api:
            await self.api.close()
        self.stats.report(final=True)
        return 0 if sum(self.stats.sent.values()) else 1


def sample(cfg: Config) -> None:
    drone = Drone(cfg.drone_ids[0], 0, cfg.home, cfg.home_alt_msl_m, seed=cfg.seed, anomalies=False)
    drone.advance_to(60)
    s = drone.state()
    link = messages.MavlinkLink(drone.sysid, messages.MAV_COMP_ID_AUTOPILOT1)
    for build in messages.BUILDERS.values():
        print(json.dumps(build(drone.id, link, s), indent=2))
    print(
        json.dumps(
            messages.camera(drone.id, link, s, object_key=f"camera/{drone.id}-camera/example.jpg", size=123456, index=1), indent=2
        )
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="drone_emulator", description="Drone fleet telemetry emulator")
    p.add_argument("--env-file", help="KEY=VALUE file (environment variables take precedence)")
    p.add_argument("--duration", type=float, help="seconds to run, overrides DURATION_S (0 = until Ctrl+C)")
    p.add_argument("--poison", type=int, default=0, help="send N messages with a corrupted MAVLink frame (DLQ demo)")
    p.add_argument("--invalid", type=int, default=0, help="send N messages that break the contract (expect 400)")
    p.add_argument("--sample", action="store_true", help="print one message per sensor and exit")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", stream=sys.stdout)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    if args.env_file:
        load_env_file(args.env_file)
    if args.sample:
        os.environ.setdefault("API_URL", "https://example.invalid")
        os.environ.setdefault("API_KEY", "sample")
    try:
        cfg = Config.from_env()
    except ConfigError as exc:
        log.error("config: %s", exc)
        return 2
    if args.duration is not None:
        cfg.duration_s = args.duration
    if args.sample:
        sample(cfg)
        return 0

    async def _run() -> int:
        emu = Emulator(cfg)
        for sig in (signal.SIGINT, signal.SIGTERM):
            emu.loop.add_signal_handler(sig, emu.stop.set)
        return await emu.run(poison=args.poison, invalid=args.invalid)

    return asyncio.run(_run())


if __name__ == "__main__":
    sys.exit(main())
