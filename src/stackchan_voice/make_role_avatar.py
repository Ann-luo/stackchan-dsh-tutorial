#!/usr/bin/env python3
"""Build a 24-frame (16-face) layered avatar pack from a folder of source images.

Draws a small battery icon + percentage in the top-right corner (over the
black background away from the head) so the gateway battery-refresh loop can
regenerate the pack with the latest device level.

Output: 160x120 RGB565 little-endian, 14 frames:
faces 16 (slots 0..5 built-in + 10 extra slots extra1..extra10, fallback base.png)
+ eyes 3 (open/half/closed)
+ mouths 5 (line/half/open/e/u)
Total 24 frames = 921,600 bytes.

Copy this file once per role, adjust SRC and DEFAULT_OUT, and point
``avatar_roles.json`` at each copy. The CLI contract required by the gateway is:
``--battery N --out PATH [--charging]``.
"""
import argparse
from pathlib import Path
from PIL import Image, ImageDraw

W, H = 160, 120
ROOT = Path(__file__).resolve().parent
SRC = ROOT / "avatar-role-a" / "sources"
DEFAULT_OUT = ROOT / "avatar-role-a" / "stackchan-role-a-layered.rgb565"

INK = (232, 248, 255)
GOLD = (255, 216, 96)
FONT3x5 = {
    "0": ["111", "101", "101", "101", "111"],
    "1": ["010", "010", "010", "010", "010"],
    "2": ["111", "001", "111", "100", "111"],
    "3": ["111", "001", "111", "001", "111"],
    "4": ["101", "101", "111", "001", "001"],
    "5": ["111", "100", "111", "001", "111"],
    "6": ["111", "100", "111", "101", "111"],
    "7": ["111", "001", "001", "001", "001"],
    "8": ["111", "101", "111", "101", "111"],
    "9": ["111", "101", "111", "001", "111"],
    "%": ["101", "001", "010", "100", "101"],
}


def draw_battery(d: ImageDraw.ImageDraw, level: int, charging: bool) -> None:
    """Draw icon + percentage in the top-right corner (1x pixels)."""
    level = max(0, min(100, int(level)))
    text = f"{level}%"
    text_w = len(text) * 4 - 1          # 3px glyph + 1px gap
    total_w = 16 + 2 + text_w
    x0 = W - total_w - 3
    y0 = 4
    # battery body
    d.rounded_rectangle((x0, y0, x0 + 13, y0 + 8), radius=2, outline=INK, width=1)
    # nub
    d.rectangle((x0 + 14, y0 + 2, x0 + 15 + (1 if charging else 0), y0 + 6), fill=INK)
    # fill
    fill_w = max(0, min(11, round(11 * level / 100.0)))
    if fill_w > 0:
        d.rectangle((x0 + 2, y0 + 2, x0 + 1 + fill_w, y0 + 6), fill=GOLD)
    if charging:
        bolt = [
            (x0 + 7, y0 + 1), (x0 + 5, y0 + 4), (x0 + 7, y0 + 4),
            (x0 + 5, y0 + 8), (x0 + 9, y0 + 3), (x0 + 7, y0 + 3),
        ]
        d.polygon(bolt, fill=INK)
    # percentage text
    tx = x0 + 16 + 2
    ty = y0 + 2
    for ch in text:
        glyph = FONT3x5.get(ch)
        if not glyph:
            tx += 4
            continue
        for row, bits in enumerate(glyph):
            for col, bit in enumerate(bits):
                if bit == "1":
                    d.rectangle((tx + col, ty + row, tx + col, ty + row), fill=INK)
        tx += 4


def to160(src: Path) -> Image.Image:
    im = Image.open(src).convert("RGB")
    w, h = im.size
    target = 4 / 3
    if w / h > target:
        nw = int(h * target)
        x = (w - nw) // 2
        im = im.crop((x, 0, x + nw, h))
    elif w / h < target:
        nh = int(w / target)
        y = (h - nh) // 2
        im = im.crop((0, y, w, y + nh))
    return im.resize((W, H), Image.LANCZOS)


def pack(im: Image.Image) -> bytes:
    out = bytearray()
    for r, g, b in im.get_flattened_data():
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out += bytes((v & 0xFF, (v >> 8) & 0xFF))
    return bytes(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--battery", type=int, default=100)
    ap.add_argument("--charging", action="store_true")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    # 24-frame order: faces 16 (6 built-in + 10 extra slots) + eyes 3 + mouths 5
    # Extra slots 6..15 use extra1.png..extra10.png when present, otherwise
    # fall back to base.png so the slot still renders while art is undecided.
    layout = [
        ("base.png",), ("happy.png",), ("thinking.png",), ("sad.png",),
        ("surprised.png",), ("shy.png",),
    ]
    for slot in range(6, 16):
        extra = SRC / f"extra{slot - 5}.png"
        layout.append((extra.name if extra.exists() else "base.png",))
    layout += [
        ("base.png",), ("eyes_half.png",), ("eyes_closed.png",),
        ("base.png",), ("mouth_half.png",), ("mouth_open.png",),
        ("mouth_e.png",), ("mouth_u.png",),
    ]
    raw = bytearray()
    for (name,) in layout:
        im = to160(SRC / name)
        draw_battery(ImageDraw.Draw(im), args.battery, args.charging)
        raw += pack(im)
    assert len(raw) == 24 * W * H * 2, len(raw)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(raw)
    print(f"wrote {args.out} {len(raw)} bytes battery={args.battery}% charging={args.charging}")


if __name__ == "__main__":
    main()
