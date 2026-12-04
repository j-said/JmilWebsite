from __future__ import annotations

import asyncio
import json
import logging
import ssl
import threading
from pathlib import Path

import httpx

from .config import Config

log = logging.getLogger("emulator.transport")


class SendError(Exception):
    pass


class ApiClient:
    def __init__(self, cfg: Config):
        self.base = cfg.api_url
        self.client = httpx.AsyncClient(
            headers={"x-api-key": cfg.api_key, "user-agent": "jmil-drone-emulator/1.0"},
            timeout=httpx.Timeout(10.0, connect=5.0),
            limits=httpx.Limits(max_connections=cfg.max_in_flight, max_keepalive_connections=cfg.max_in_flight),
        )

    async def post_telemetry(self, message: dict) -> dict:
        try:
            resp = await self.client.post(f"{self.base}/telemetry", json=message)
        except httpx.HTTPError as exc:
            raise SendError(f"{type(exc).__name__}: {exc}") from None
        if resp.status_code != 202:
            raise SendError(f"HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def presign_upload(self, sensor_id: str, content_type: str) -> dict:
        resp = await self.client.post(f"{self.base}/uploads", json={"sensor_id": sensor_id, "content_type": content_type})
        if resp.status_code != 201:
            raise SendError(f"presign HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json()

    async def upload(self, presigned: dict, data: bytes, filename: str) -> None:
        upload = presigned["upload"]
        async with httpx.AsyncClient(timeout=30.0) as s3:
            resp = await s3.post(
                upload["url"], data=upload["fields"], files={"file": (filename, data, upload["fields"]["Content-Type"])}
            )
        if resp.status_code not in (200, 201, 204):
            raise SendError(f"upload HTTP {resp.status_code}: {resp.text[:300]}")

    async def close(self) -> None:
        await self.client.aclose()


class HttpTransport:
    name = "http"

    def __init__(self, api: ApiClient):
        self.api = api

    async def start(self, drone_ids: list[str]) -> None:
        pass

    async def send(self, drone_id: str, message: dict) -> None:
        await self.api.post_telemetry(message)

    async def close(self) -> None:
        pass


class MqttTransport:
    name = "mqtt"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.clients = {}
        self.pending: dict[tuple[str, int], asyncio.Future] = {}
        self.lock = threading.RLock()
        self.loop: asyncio.AbstractEventLoop | None = None

    def _tls(self, drone_id: str) -> ssl.SSLContext:
        d = Path(self.cfg.mqtt_cert_dir)
        files = {"cert": d / f"{drone_id}.cert.pem", "key": d / f"{drone_id}.private.key", "ca": d / "AmazonRootCA1.pem"}
        missing = [str(p) for p in files.values() if not p.exists()]
        if missing:
            raise SendError(f"missing certificate files: {', '.join(missing)} (see scripts/emulator-env.sh)")
        ctx = ssl.create_default_context(cafile=str(files["ca"]))
        ctx.load_cert_chain(str(files["cert"]), str(files["key"]))
        return ctx

    async def start(self, drone_ids: list[str]) -> None:
        import paho.mqtt.client as mqtt

        self.loop = asyncio.get_running_loop()
        for drone_id in drone_ids:
            connected = self.loop.create_future()
            client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=drone_id, protocol=mqtt.MQTTv311)
            client.tls_set_context(self._tls(drone_id))
            client.max_inflight_messages_set(200)
            client.max_queued_messages_set(2000)

            def on_connect(c, userdata, flags, reason, props, drone_id=drone_id, fut=connected):
                if not fut.done():
                    self.loop.call_soon_threadsafe(fut.set_result, reason)
                log.info("%s: MQTT connected (%s)", drone_id, reason)

            def on_disconnect(c, userdata, flags, reason, props, drone_id=drone_id):
                log.warning("%s: MQTT disconnected (%s)", drone_id, reason)

            def on_publish(c, userdata, mid, reason, props, drone_id=drone_id):
                with self.lock:
                    fut = self.pending.pop((drone_id, mid), None)
                if fut:
                    self.loop.call_soon_threadsafe(_resolve, fut, reason)

            client.on_connect, client.on_disconnect, client.on_publish = on_connect, on_disconnect, on_publish
            client.connect_async(self.cfg.mqtt_endpoint, self.cfg.mqtt_port, keepalive=30)
            client.loop_start()
            reason = await asyncio.wait_for(connected, timeout=15)
            if reason.is_failure:
                raise SendError(f"{drone_id}: MQTT connect refused: {reason}")
            self.clients[drone_id] = client

    async def send(self, drone_id: str, message: dict) -> None:
        topic = f"{self.cfg.mqtt_topic_root}/{drone_id}/telemetry"
        fut = self.loop.create_future()
        with self.lock:
            info = self.clients[drone_id].publish(topic, json.dumps(message, separators=(",", ":")), qos=1)
            if info.rc != 0:
                raise SendError(f"publish rc={info.rc}")
            self.pending[(drone_id, info.mid)] = fut
        try:
            await asyncio.wait_for(fut, timeout=10)
        except TimeoutError:
            with self.lock:
                self.pending.pop((drone_id, info.mid), None)
            raise SendError("PUBACK timeout") from None

    async def close(self) -> None:
        for client in self.clients.values():
            client.disconnect()
            client.loop_stop()


def _resolve(fut: asyncio.Future, reason) -> None:
    if fut.done():
        return
    if getattr(reason, "is_failure", False):
        fut.set_exception(SendError(f"PUBACK {reason}"))
    else:
        fut.set_result(None)
