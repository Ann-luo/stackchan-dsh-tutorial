#!/usr/bin/env python3
"""Render a colored, expressive 14-frame StackChan avatar pack (160x120 RGB565).

Keeps the official black-screen white-feature layout, then adds color,
eyebrows/lashes/blush and expression-specific decorations.
"""
import argparse
import math
from pathlib import Path
from PIL import Image, ImageDraw

W, H = 160, 120
S = 4
OUT = Path(__file__).parent / "avatar-cute"
OUT.mkdir(exist_ok=True)

BG = (11, 18, 36)
INK = (232, 248, 255)       # eyes / mouth (pale ice white)
BROW = (140, 185, 220)
LASH = (185, 220, 245)
BLUSH = (214, 95, 130)
BLUSH_SOFT = (128, 62, 92)
GOLD = (255, 216, 96)
SKY = (120, 215, 255)

EYE_L = (45.0, 53.0)
EYE_R = (115.0, 53.0)
MOUTH = (80.0, 76.0)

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

BATTERY = {"level": 100, "charging": False}


def draw_battery(d, level, charging):
    """Tiny status readout at the top centre: battery + percent."""
    level = max(0, min(100, int(level)))
    text = f"{level}%"
    text_w = len(text) * 4 - 1
    total_w = 16 + 3 + text_w
    x0 = int(round(80 - total_w / 2))
    y0 = 4
    # battery body + nub
    d.rounded_rectangle(((x0) * S, y0 * S, (x0 + 13) * S, (y0 + 8) * S),
                        radius=1.5 * S, outline=INK, width=int(1.1 * S))
    d.rectangle(((x0 + 13) * S, (y0 + 2) * S, (x0 + 15 + charging) * S, (y0 + 6) * S), fill=INK)
    fill_w = max(0.0, min(11.0, 11.0 * level / 100.0))
    if fill_w > 0:
        d.rounded_rectangle(((x0 + 1.5) * S, (y0 + 1.5) * S,
                             (x0 + 1.5 + fill_w) * S, (y0 + 6.5) * S),
                            radius=0.8 * S, fill=(255, 214, 92))
    if charging:
        # small gold bolt inside the battery when plugged in
        bolt = [
            (x0 + 6.5, y0 + 0.5), (x0 + 4.0, y0 + 4.2), (x0 + 6.0, y0 + 4.2),
            (x0 + 4.5, y0 + 7.8), (x0 + 8.5, y0 + 3.8), (x0 + 6.5, y0 + 3.8),
        ]
        d.polygon([(x * S, y * S) for x, y in bolt], fill=GOLD)
    # digits
    tx = x0 + 16 + 3
    for ch in text:
        glyph = FONT3x5.get(ch)
        if glyph:
            for row, bits in enumerate(glyph):
                for col, bit in enumerate(bits):
                    if bit == "1":
                        d.rectangle(((tx + col) * S, (y0 + row) * S,
                                     (tx + col + 1) * S - 1, (y0 + row + 1) * S - 1), fill=INK)
        tx += 4


def line(d, pts, color, width=2.0):
    d.line([(x * S, y * S) for x, y in pts], fill=color, width=int(width * S), joint="curve")
    r = (width * S) / 2
    for x, y in pts:
        d.ellipse((x * S - r, y * S - r, x * S + r, y * S + r), fill=color)


def draw_eye(canvas, cx, cy, cover=0.0, rotation=0.0, size=1.0):
    r = 5.0 * size
    box = int((r * 2 + 10) * S)
    tile = Image.new("RGB", (box, box), BG)
    d = ImageDraw.Draw(tile)
    c = box / 2
    d.ellipse((c - r * S, c - r * S, c + r * S, c + r * S), fill=INK)
    if cover > 0:
        cut = cover * (2 * r) * S
        d.rectangle((0, c - r * S, box, c - r * S + cut), fill=BG)
    if rotation:
        tile = tile.rotate(-rotation, resample=Image.BICUBIC, center=(c, c), fillcolor=BG)
    canvas.paste(tile, (int(round(cx * S - c)), int(round(cy * S - c))))


def eye_states(kind, size=1.0):
    """Return (left, right) kwargs for draw_eye."""
    if kind == "open":
        return [dict(size=size), dict(size=size)]
    if kind == "half":
        return [dict(cover=0.5, size=size), dict(cover=0.5, size=size)]
    if kind == "closed":
        return [dict(cover=1.0, size=size), dict(cover=1.0, size=size)]
    if kind == "happy":
        return [dict(cover=0.30, rotation=18, size=size), dict(cover=0.30, rotation=-18, size=size)]
    if kind == "sad":
        return [dict(cover=0.34, rotation=-10, size=size), dict(cover=0.34, rotation=10, size=size)]
    if kind == "thinking":
        return [dict(cover=0.12, size=size), dict(cover=0.20, size=size)]
    if kind == "surprised":
        return [dict(size=size * 1.5), dict(size=size * 1.5)]
    if kind == "embarrassed":
        return [dict(cover=0.34, size=size * 0.9), dict(cover=0.34, size=size * 0.9)]
    if kind == "shy":
        return [dict(cover=0.45, size=size), dict(cover=0.45, size=size)]
    return [dict(size=size), dict(size=size)]


def star(d, x, y, r, color=GOLD):
    for ang in (0, 90):
        a = math.radians(ang)
        dx, dy = math.cos(a) * r, math.sin(a) * r
        line(d, [(x - dx, y - dy), (x + dx, y + dy)], color, 2.2)


def drop(d, x, y, r, color=SKY):
    d.ellipse(((x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S), fill=color)
    d.polygon([((x - r * 0.75) * S, (y - r * 0.6) * S),
               ((x) * S, (y - r * 2.3) * S),
               ((x + r * 0.75) * S, (y - r * 0.6) * S)], fill=color)


def frame(face="idle"):
    im = Image.new("RGB", (W * S, H * S), BG)
    d = ImageDraw.Draw(im)

    # cat ears (outer fur + pink inner), drawn first so features sit in front
    ear_outline = (38, 58, 90)
    ear_fill = (22, 36, 60)
    for pts_out, pts_in in [
        ([(24, 38), (31, 10), (52, 29)], [(30, 33), (33, 18), (45, 28)]),
        ([(136, 38), (129, 10), (108, 29)], [(130, 33), (127, 18), (115, 28)]),
    ]:
        d.polygon([(x * S, y * S) for x, y in pts_out], fill=ear_fill,
                  outline=ear_outline, width=int(2.2 * S))
        d.polygon([(x * S, y * S) for x, y in pts_in], fill=(122, 55, 84))

    size = 1.0
    lashes = True
    blush = BLUSH_SOFT
    brows = [((36.5, 40.0), (52.0, 39.0)), ((108.0, 39.0), (123.5, 40.0))]
    mouth = "line"

    if face == "idle":
        eyes = eye_states("open", size)
    elif face == "happy":
        eyes = eye_states("happy", size)
        brows = [((36.0, 38.5), (50.5, 36.5)), ((109.5, 36.5), (124.0, 38.5))]
        blush = BLUSH
        mouth = "smile"
    elif face == "thinking":
        eyes = eye_states("thinking", size)
        brows = [((37.0, 39.5), (52.0, 39.5)), ((108.0, 35.5), (123.0, 37.0))]
        mouth = "small"
    elif face == "sad":
        eyes = eye_states("sad", size)
        brows = [((36.0, 41.5), (52.0, 37.0)), ((108.0, 37.0), (124.0, 41.5))]
        mouth = "frown"
        blush = BLUSH_SOFT
    elif face == "surprised":
        eyes = eye_states("surprised", size)
        brows = [((35.5, 35.5), (50.5, 33.5)), ((109.5, 33.5), (124.5, 35.5))]
        mouth = "o"
    elif face == "embarrassed":
        eyes = eye_states("embarrassed", size)
        brows = [((36.5, 40.0), (51.0, 36.5)), ((109.0, 36.5), (123.5, 40.0))]
        mouth = "wavy"
        blush = BLUSH
    elif face == "eyes_open":
        eyes = eye_states("open", size)
    elif face == "eyes_half":
        eyes = eye_states("half", size)
    elif face == "eyes_closed":
        eyes = eye_states("closed", size)
        lashes = False
    elif face == "mouth_line":
        eyes = eye_states("open", size)
        mouth = "line"
    elif face == "mouth_half":
        eyes = eye_states("open", size)
        mouth = "half"
    elif face == "mouth_open":
        eyes = eye_states("open", size)
        mouth = "open"
    elif face == "mouth_e":
        eyes = eye_states("open", size)
        mouth = "e"
    elif face == "mouth_u":
        eyes = eye_states("open", size)
        mouth = "u"
    else:
        eyes = eye_states("open", size)

    # eyes
    draw_eye(im, *EYE_L, **eyes[0])
    draw_eye(im, *EYE_R, **eyes[1])

    # eyebrows
    for a, b in brows:
        line(d, [a, b], BROW, 2.0)

    # lashes at the outer corners
    if lashes:
        line(d, [(40.0, 49.0), (36.5, 46.5)], LASH, 1.6)
        line(d, [(120.0, 49.0), (123.5, 46.5)], LASH, 1.6)

    # blush ellipses (soft, colored)
    d.ellipse((33 * S, 62 * S, 53 * S, 70 * S), fill=blush)
    d.ellipse((107 * S, 62 * S, 127 * S, 70 * S), fill=blush)

    mx, my = MOUTH
    if mouth == "line":
        d.rounded_rectangle(((mx - 21) * S, (my - 1.5) * S, (mx + 21) * S, (my + 1.5) * S),
                            radius=1.4 * S, fill=INK)
    elif mouth == "smile":
        d.arc(((mx - 20) * S, (my - 12) * S, (mx + 20) * S, (my + 12) * S),
              start=20, end=160, fill=INK, width=int(3.2 * S))
    elif mouth == "frown":
        d.arc(((mx - 16) * S, (my - 2) * S, (mx + 16) * S, (my + 18) * S),
              start=200, end=340, fill=INK, width=int(3.2 * S))
    elif mouth == "small":
        d.rounded_rectangle(((mx - 8) * S, (my - 1.5) * S, (mx + 8) * S, (my + 1.5) * S),
                            radius=1.4 * S, fill=INK)
    elif mouth == "o":
        d.ellipse(((mx - 10) * S, (my - 4) * S, (mx + 10) * S, (my + 16) * S), fill=INK)
    elif mouth == "wavy":
        pts = []
        for i in range(0, 37):
            x = mx - 18 + i
            y = my + 2 + 2.4 * math.sin(i / 36 * math.pi * 4)
            pts.append((x, y))
        line(d, pts, INK, 2.6)
    elif mouth == "half":
        d.rounded_rectangle(((mx - 14) * S, (my - 4.5) * S, (mx + 14) * S, (my + 4.5) * S),
                            radius=4.5 * S, fill=INK)
    elif mouth == "open":
        d.rounded_rectangle(((mx - 14) * S, (my - 7) * S, (mx + 14) * S, (my + 10) * S),
                            radius=7 * S, fill=INK)
    elif mouth == "e":
        d.rounded_rectangle(((mx - 19) * S, (my - 5) * S, (mx + 19) * S, (my + 5) * S),
                            radius=5 * S, fill=INK)
    elif mouth == "u":
        d.rounded_rectangle(((mx - 8) * S, (my - 5) * S, (mx + 8) * S, (my + 9) * S),
                            radius=8 * S, fill=INK)

    # decorations
    if face == "happy":
        star(d, 15, 27, 5.0)
        star(d, 145, 24, 4.5)
        star(d, 147, 46, 3.2)
    elif face == "thinking":
        for x, y, r in [(17, 50, 2.0), (11, 45, 2.6), (6, 39, 3.2)]:
            d.ellipse(((x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S), fill=SKY)
    elif face == "sad":
        drop(d, 38, 66, 3.2)
    elif face == "surprised":
        for x, y, dx, dy in [(13, 27, 1.2, 1.2), (147, 25, 1.2, 1.2), (12, 46, 1.4, 0)]:
            line(d, [(x, y), (x + dx * 5, y + dy * 5)], GOLD, 2.2)
    elif face == "embarrassed":
        drop(d, 133, 42, 3.0)
        for bx in (31, 114):
            for k in range(2):
                x = bx + k * 5
                line(d, [(x, 67), (x + 3, 60)], BLUSH, 1.8)
    elif face == "idle":
        # tiny sleepy stars to add a bit of color without noise
        star(d, 146, 47, 3.0)

    draw_battery(d, BATTERY["level"], BATTERY["charging"])
    return im.resize((W, H), Image.LANCZOS)


def pack(im):
    im = im.convert("RGB")
    px = im.tobytes()
    out = bytearray(len(px) // 3 * 2)
    j = 0
    for i in range(0, len(px), 3):
        r, g, b = px[i], px[i + 1], px[i + 2]
        v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
        out[j] = v & 0xFF
        out[j + 1] = (v >> 8) & 0xFF
        j += 2
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--battery", type=int, default=100)
    ap.add_argument("--charging", action="store_true")
    ap.add_argument("--out", type=Path,
                    default=OUT / "stackchan-cute-layered.rgb565")
    args = ap.parse_args()
    BATTERY["level"] = args.battery
    BATTERY["charging"] = args.charging
    names = ["idle", "happy", "thinking", "sad", "surprised", "embarrassed",
             "eyes_open", "eyes_half", "eyes_closed",
             "mouth_line", "mouth_half", "mouth_open", "mouth_e", "mouth_u"]
    frames = [(n, frame(n)) for n in names]
    raw = bytearray()
    for name, im in frames:
        raw += pack(im)
        im.save(OUT / f"{name}.png")
    assert len(raw) == 14 * W * H * 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(raw)
    sheet = Image.new("RGB", (W * 7, H * 2), (255, 0, 255))
    for i, (_, im) in enumerate(frames):
        sheet.paste(im, ((i % 7) * W, (i // 7) * H))
    sheet.save(OUT / "contact-sheet.png")
    print("wrote", args.out, len(raw), "bytes")


if __name__ == "__main__":
    main()
