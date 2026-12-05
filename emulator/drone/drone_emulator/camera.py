from __future__ import annotations

import io
import random
from datetime import UTC, datetime

from PIL import Image, ImageDraw, ImageFilter

from .flight import State

W, H = 960, 640
FIELD_COLORS = [(92, 120, 56), (120, 140, 70), (150, 135, 80), (80, 105, 50), (170, 160, 100), (105, 95, 60)]


def snapshot(drone_id: str, state: State, index: int) -> bytes:
    rng = random.Random(f"{round(state.lat, 4)}:{round(state.lon, 4)}")
    img = Image.new("RGB", (W, H), (90, 115, 60))
    draw = ImageDraw.Draw(img)

    scale = max(0.4, min(2.5, 60 / max(state.alt_rel, 5)))
    step = int(160 * scale)
    for gx in range(-step, W + step, step):
        for gy in range(-step, H + step, step):
            jitter = rng.randint(-step // 5, step // 5)
            draw.rectangle([gx + jitter, gy, gx + step, gy + step + jitter], fill=rng.choice(FIELD_COLORS))
    for _ in range(6):
        x = rng.randint(0, W)
        draw.line([(x, 0), (x + rng.randint(-200, 200), H)], fill=(70, 90, 45), width=max(1, int(4 * scale)))
    y = rng.randint(H // 4, 3 * H // 4)
    draw.line([(0, y), (W, y + rng.randint(-120, 120))], fill=(150, 150, 145), width=max(3, int(14 * scale)))
    img = img.filter(ImageFilter.GaussianBlur(1.2))

    noise = Image.effect_noise((W, H), 18).convert("RGB")
    img = Image.blend(img, noise, 0.08)

    draw = ImageDraw.Draw(img)
    cx, cy = W // 2, H // 2
    draw.line([(cx - 30, cy), (cx + 30, cy)], fill=(255, 165, 0), width=2)
    draw.line([(cx, cy - 30), (cx, cy + 30)], fill=(255, 165, 0), width=2)
    draw.rectangle([0, 0, W, 34], fill=(0, 0, 0))
    ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    hud = (
        f"{drone_id.upper()}  IMG {index:04d}  {ts}  {state.lat:.6f}, {state.lon:.6f}  "
        f"ALT {state.alt_rel:5.1f} m  HDG {state.heading:03.0f}"
    )
    draw.text((12, 10), hud, fill=(255, 215, 0))

    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    return buf.getvalue()
