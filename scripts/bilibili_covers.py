"""按课题生成 B 站候选封面概览或指定 BV 的高清拼图。"""

import argparse
import hashlib
import io
import json
import math
from pathlib import Path
import re
import time
import uuid

import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps


def save_jpeg(image, path):
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        image.save(temp, format="JPEG", quality=95, subsampling=0)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def load_cover(row, directory, offline):
    bvid = row["bvid"]
    path = directory / f"{bvid}.jpg"
    try:
        with Image.open(path) as cached:
            return cached.convert("RGB")
    except OSError as error:
        if offline:
            raise ValueError(f"{bvid} 缺少可用封面缓存：{path}") from error

    url = row.get("cover") or ""
    if not re.fullmatch(r"https://i[0-9]+[.]hdslb[.]com/\S+", url):
        raise ValueError(f"{bvid} 缺少有效的 B 站封面地址")
    time.sleep(0.25)
    response = httpx.get(url, timeout=15).raise_for_status()
    with Image.open(io.BytesIO(response.content)) as source:
        cover = source.convert("RGB")
    save_jpeg(cover, path)
    return cover


def render(rows, directory, hd, offline):
    width, height = (768, 432) if hd else (384, 216)
    columns = min(3 if hd else 6, math.ceil(math.sqrt(len(rows) * 0.65)))
    lines = math.ceil(len(rows) / columns)
    size = (columns * (width + 16), lines * (height + 56) + 16)
    sheet = Image.new("RGB", size, "#10151e")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=31 if hd else 28)
    for index, row in enumerate(rows):
        cover = load_cover(row, directory, offline)
        tile = ImageOps.pad(cover, (width, height), Image.Resampling.LANCZOS, color="#080a0f")
        left = 8 + index % columns * (width + 16)
        top = 16 + index // columns * (height + 56)
        sheet.paste(tile, (left, top))
        bottom = top + height
        draw.rectangle((left, bottom, left + width - 1, bottom + 41), fill="#202c3c")
        draw.text((left + width // 2, bottom + 21), row["bvid"], font=font, anchor="mm", fill="#f3f7fc")
    return sheet


def generate(root, bvids=(), offline=False):
    data = json.loads((root / "candidates.json").read_bytes())
    candidates = {row["bvid"]: row for row in data["candidates"]}
    selected = list(dict.fromkeys(bvids or candidates))
    if not selected:
        raise ValueError("课题没有候选视频")
    for bvid in selected:
        if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid) or bvid not in candidates:
            raise ValueError(f"课题中没有该 BV 号：{bvid}")

    cache = root / "cache"
    directory = cache / "covers"
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256("".join(selected).encode()).hexdigest()[:12]
    prefix = "covers-hd" if bvids else "covers-overview"
    page_size = 12 if bvids else 60
    outputs = []
    for start in range(0, len(selected), page_size):
        rows = [candidates[key] for key in selected[start:start + page_size]]
        sheet = render(rows, directory, bool(bvids), offline)
        path = cache / f"{prefix}-{digest}-{len(outputs) + 1:02}.jpg"
        save_jpeg(sheet, path)
        outputs.append(path)
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="包含 candidates.json 的课题目录")
    parser.add_argument("bvids", nargs="*", help="按顺序指定 BV 号，省略则生成全量概览")
    parser.add_argument("--offline", action="store_true", help="仅使用课题封面缓存")
    args = parser.parse_args()
    try:
        for path in generate(args.root, args.bvids, args.offline):
            print(path)
    except (OSError, ValueError, KeyError, httpx.HTTPError) as error:
        parser.exit(1, f"封面拼图失败：{error}\n")


if __name__ == "__main__":
    main()
