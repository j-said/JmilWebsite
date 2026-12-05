from __future__ import annotations

import argparse
import base64
import json
import re
import threading
import time
import uuid
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pymavlink.dialects.v20 import common as mavlink2

REQUIRED = ("sensor_id", "sensor_type", "value", "unit", "location", "measured_at")
TYPES = ("altitude", "battery", "airspeed", "camera")
TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,6})?Z$")

counts: Counter = Counter()
lock = threading.Lock()


def validate(msg) -> list[str]:
    if not isinstance(msg, dict):
        return ["body must be a JSON object"]
    errors = [f"{f}: required" for f in REQUIRED if f not in msg]
    if errors:
        return errors
    if msg["sensor_type"] not in TYPES:
        errors.append(f"sensor_type: one of {TYPES}")
    if not isinstance(msg["value"], (int, float)) or isinstance(msg["value"], bool):
        errors.append("value: number")
    loc = msg["location"]
    if not isinstance(loc, dict) or not all(isinstance(loc.get(k), (int, float)) for k in ("lat", "lon")):
        errors.append("location: {lat, lon}")
    if not isinstance(msg["measured_at"], str) or not TS.match(msg["measured_at"]):
        errors.append("measured_at: ISO 8601 UTC")
    return errors


def decode_mavlink(text: str):
    mav = mavlink2.MAVLink(None)
    mav.robust_parsing = False
    return mav.decode(bytearray(base64.b64decode(text)))


class Handler(BaseHTTPRequestHandler):
    api_key = "dev"
    verbose = False

    def log_message(self, *args):
        pass

    def _json(self, status: int, body) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def do_POST(self):
        if self.path == "/upload":
            size = len(self._body())
            with lock:
                counts["upload"] += 1
            print(f"upload: {size} bytes")
            self.send_response(204)
            self.end_headers()
            return

        if self.headers.get("x-api-key") != self.api_key:
            return self._json(403, {"message": "Forbidden"})

        raw = self._body()
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            return self._json(400, {"error": "validation_failed", "detail": "Invalid JSON"})

        if self.path == "/uploads":
            key = f"camera/{msg.get('sensor_id')}/{uuid.uuid4().hex[:12]}.jpg"
            host = self.headers.get("Host")
            return self._json(
                201,
                {
                    "object_key": key,
                    "upload": {
                        "url": f"http://{host}/upload",
                        "fields": {"key": key, "Content-Type": msg.get("content_type", "image/jpeg")},
                    },
                },
            )

        if self.path != "/telemetry":
            return self._json(404, {"message": "Not Found"})

        errors = validate(msg)
        if errors:
            with lock:
                counts["400"] += 1
            return self._json(400, {"error": "validation_failed", "detail": errors})

        frame = None
        if "mavlink" in msg:
            try:
                frame = decode_mavlink(msg["mavlink"])
            except Exception as exc:
                with lock:
                    counts["bad_mavlink"] += 1
                print(f"accepted, but MAVLink is broken ({exc}): the processor would send it to the DLQ")
        with lock:
            counts[msg["sensor_type"]] += 1
        if self.verbose:
            print(json.dumps(msg), "->", frame)
        self._json(202, {"message_id": str(uuid.uuid4()), "status": "queued"})


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--api-key", default="dev")
    p.add_argument("--verbose", action="store_true")
    args = p.parse_args()
    Handler.api_key, Handler.verbose = args.api_key, args.verbose

    server = ThreadingHTTPServer(("0.0.0.0", args.port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"listening on :{args.port}")
    last = Counter()
    try:
        while True:
            time.sleep(5)
            with lock:
                snap = counts.copy()
            diff = {k: snap[k] - last[k] for k in snap}
            last = snap
            print("last 5 s:", dict(diff), "| total:", dict(snap))
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
