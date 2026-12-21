#!/usr/bin/env python3
"""Build/verify the 2.16 Q-version face assets packet.

Uses the 7 existing Q-version faces per role and maps them onto the 21
official XiaoZhi emotion names (3 roles x 7). The original font and wake
model are preserved; only emoji_collection changes.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

HERE = Path(__file__).resolve().parent
MAP_FILE = HERE / "qface-map.json"
ASSETS_DIR = HERE / "assets216"
BASE_DIR = ASSETS_DIR / "base"
EMOJI_DIR = ASSETS_DIR / "emojis"
INDEX_FILE = ASSETS_DIR / "index.json"
BIN_FILE = ASSETS_DIR / "assets.bin"
ORIGINAL_BIN = ASSETS_DIR / "original" / "assets.bin"
PREVIEW_FILE = ASSETS_DIR / "qface-preview.png"
MAX_BYTES = 8 * 1024 * 1024
MARK = (255, 0, 254)


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_map():
    return load_json(MAP_FILE)


def all_slots():
    mapping = load_map()
    slots = []
    for role in mapping["roles"]:
        for cat in mapping["categories"]:
            entry = role["slots"][cat]
            slots.append((role["role"], cat, entry["name"], Path(role["sourceDir"]) / entry["file"]))
    return slots


def make_face(src: Path, dst: Path, width: int, height: int) -> None:
    im = Image.open(src).convert("RGB")
    w, h = im.size
    seeds = [
        (0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
        (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2),
    ]
    for seed in seeds:
        if im.getpixel(seed) != MARK:
            ImageDraw.floodfill(im, seed, MARK, thresh=25)
    solid = Image.new("RGB", im.size, MARK)
    diff = ImageChops.difference(im, solid)
    r, g, b = diff.split()
    mx = ImageChops.lighter(ImageChops.lighter(r, g), b)
    alpha = mx.point(lambda v: 0 if v == 0 else 255)
    clean = Image.new("RGB", im.size, (0, 0, 0))
    clean.paste(im, (0, 0), alpha)
    clean.putalpha(alpha)
    clean = clean.resize((width, height), Image.LANCZOS)
    dst.parent.mkdir(parents=True, exist_ok=True)
    clean.save(dst, optimize=True)


def _sort_key(name: str):
    p = Path(name)
    return p.suffix.lower(), p.stem


def pack_assets(files: list[tuple[str, Path]], width: int, height: int) -> None:
    merged = bytearray()
    table = bytearray()
    infos = []
    for name, path in sorted(files, key=lambda item: _sort_key(item[0])):
        data = path.read_bytes()
        if len(name) > 32:
            raise ValueError(f"asset filename too long: {name}")
        img_w = img_h = 0
        if Path(name).suffix.lower() in {".png", ".gif"}:
            with Image.open(path) as img:
                img_w, img_h = img.size
        offset = len(merged)
        merged.extend(b"\x5a\x5a")
        merged.extend(data)
        infos.append((name, len(data), offset, img_w, img_h))
    for name, size, offset, img_w, img_h in infos:
        table.extend(name.encode("utf-8").ljust(32, b"\0")[:32])
        table.extend(struct.pack("<IIHH", size, offset, img_w, img_h))
    combined = bytes(table) + bytes(merged)
    checksum = sum(combined) & 0xFFFF
    header = struct.pack("<III", len(infos), checksum, len(combined))
    BIN_FILE.write_bytes(header + combined)
    if BIN_FILE.stat().st_size > MAX_BYTES:
        raise ValueError(f"assets.bin exceeds 8MB partition: {BIN_FILE.stat().st_size}")


def parse_assets(path: Path):
    data = path.read_bytes()
    if len(data) < 12:
        raise ValueError("assets.bin too short")
    total, checksum, length = struct.unpack_from("<III", data, 0)
    combined = data[12:12 + length]
    if len(combined) != length:
        raise ValueError("assets.bin truncated")
    if sum(combined) & 0xFFFF != checksum:
        raise ValueError("assets.bin checksum mismatch")
    table_size = total * 44
    if table_size > length:
        raise ValueError("bad mmap table")
    table = combined[:table_size]
    merged = combined[table_size:]
    files = {}
    for i in range(total):
        entry = table[i * 44:(i + 1) * 44]
        name = entry[:32].split(b"\0", 1)[0].decode("utf-8")
        size, offset, w, h = struct.unpack_from("<IIHH", entry, 32)
        blob = merged[offset + 2:offset + 2 + size]
        if len(blob) != size:
            raise ValueError(f"truncated asset: {name}")
        files[name] = {"data": blob, "w": w, "h": h}
    return total, checksum, length, files


def build() -> None:
    mapping = load_map()
    width, height = mapping["width"], mapping["height"]
    source_index = load_json(BASE_DIR / "source-index.json")
    categories = mapping["categories"]
    emoji_entries = []
    images = []
    used_names = set()
    for role in mapping["roles"]:
        for cat in categories:
            entry = role["slots"][cat]
            name = entry["name"]
            if name in used_names:
                raise ValueError(f"duplicate emotion slot name: {name}")
            used_names.add(name)
            src = Path(role["sourceDir"]) / entry["file"]
            if not src.is_file():
                raise FileNotFoundError(src)
            dst = EMOJI_DIR / f"{name}.png"
            make_face(src, dst, width, height)
            emoji_entries.append({"name": name, "file": f"{name}.png"})
            images.append((role["role"], cat, dst))
    new_index = dict(source_index)
    new_index["emoji_collection"] = emoji_entries
    INDEX_FILE.write_text(json.dumps(new_index, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")
    files = [("index.json", INDEX_FILE)]
    font_name = source_index["text_font"]
    files.append((font_name, BASE_DIR / font_name))
    sr_name = source_index["srmodels"]
    files.append((sr_name, BASE_DIR / sr_name))
    for entry in emoji_entries:
        files.append((entry["file"], EMOJI_DIR / entry["file"]))
    pack_assets(files, width, height)
    make_preview(mapping, images)
    print(f"built {BIN_FILE} ({BIN_FILE.stat().st_size} bytes, {len(emoji_entries)} emoji)")


def make_preview(mapping, images) -> None:
    cell_w, cell_h = mapping["width"] // 2, mapping["height"] // 2
    cols, rows = 7, 3
    canvas = Image.new("RGB", (cell_w * cols, cell_h * rows), (18, 18, 18))
    for idx, (_role, _cat, path) in enumerate(images):
        col = idx % cols
        row = idx // cols
        with Image.open(path) as img:
            tile = img.convert("RGBA").resize((cell_w, cell_h), Image.LANCZOS)
        canvas.paste(tile, (col * cell_w, row * cell_h), tile)
    try:
        PREVIEW_FILE.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(PREVIEW_FILE, optimize=True)
        print(f"preview {PREVIEW_FILE}")
    except OSError as exc:
        fallback = ASSETS_DIR / "qface-preview.png"
        canvas.save(fallback, optimize=True)
        print(f"preview {fallback} (downloads failed: {exc})")


def verify() -> int:
    mapping = load_map()
    expected = {}
    for role in mapping["roles"]:
        for cat in mapping["categories"]:
            entry = role["slots"][cat]
            expected[entry["name"]] = (role["role"], cat)
    if len(expected) != 21:
        print(f"FAIL expected 21 unique slots, got {len(expected)}")
        return 1
    total, checksum, length, files = parse_assets(BIN_FILE)
    index = json.loads(files["index.json"]["data"].decode("utf-8"))
    entries = index.get("emoji_collection", [])
    names = {item.get("name") for item in entries}
    if names != set(expected):
        print(f"FAIL emoji names mismatch: missing={sorted(set(expected)-names)} extra={sorted(names-set(expected))}")
        return 1
    for item in entries:
        info = files.get(item["file"])
        if not info:
            print(f"FAIL missing file {item['file']}")
            return 1
        if info["w"] != mapping["width"] or info["h"] != mapping["height"]:
            print(f"FAIL image size {item['file']}: {info['w']}x{info['h']}")
            return 1
        disk = (EMOJI_DIR / item["file"]).read_bytes()
        if disk != info["data"]:
            print(f"FAIL embedded image differs: {item['file']}")
            return 1
    for required in ("srmodels", "text_font"):
        if not index.get(required):
            print(f"FAIL missing {required}")
            return 1
    print(
        f"qface assets verify OK — 21 faces, {total} files, "
        f"checksum=0x{checksum:04x}, {len(files['index.json']['data'])} bytes index, "
        f"{BIN_FILE.stat().st_size} bytes bin"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    if args.verify:
        return verify()
    if args.build or not BIN_FILE.exists():
        build()
        return verify()
    return verify()


if __name__ == "__main__":
    sys.exit(main())
