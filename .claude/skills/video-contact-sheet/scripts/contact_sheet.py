"""Build contact sheets from analysis-video keyframes.

Reads the reading copies in `<video>.analysis/runs/<unit>/read/` and packs
them into grid sheets with timestamp labels. One sheet is far cheaper to
read than the individual frames and shows intra-scene change as a sequence.

Usage:
  python contact_sheet.py <video-or-read-dir> [-o OUT] [--cols N]
                          [--cell-w PX] [--per-scene] [--quality N]

Output paths default to a `sheets/` directory next to the read directory.
Token estimate (width*height/750) is printed for each sheet.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TS_RE = re.compile(r"_t(\d+(?:\.\d+)?)\.jpg$")
LABEL_H = 22
PAD = 6
BG = (18, 18, 18)
FG = (220, 220, 220)


def find_read_dirs(target: str) -> list[Path]:
    """Accept a video path, an analysis dir, a runs dir or a read dir."""
    p = Path(target)
    if p.is_dir() and p.name == "read":
        return [p]
    candidates = []
    if p.is_dir() and (p / "runs").is_dir():
        analysis = p
    elif p.is_file():
        analysis = p.with_name(p.name + ".analysis")
    elif p.is_dir() and list(p.glob("*/runs")):
        # runs dir itself
        return [r / "read" for r in sorted(p.glob("*/runs/*/read")) if r.is_dir()]
    else:
        analysis = p / (p.name + ".analysis") if False else None
    if analysis is None or not analysis.is_dir():
        # maybe target IS the runs dir
        if p.is_dir():
            found = sorted(p.glob("runs/*/read")) or sorted(p.glob("*/read"))
            if found:
                return [d for d in found if d.is_dir()]
        raise SystemExit(f"cannot locate analysis read/ directory from: {target}")
    found = sorted(analysis.glob("runs/*/read"))
    if not found:
        raise SystemExit(f"no runs/*/read under: {analysis}")
    return [d for d in found if d.is_dir()]


def frames_of(read_dir: Path) -> list[tuple[float, Path]]:
    out = []
    for f in sorted(read_dir.glob("scene_*.jpg")):
        m = TS_RE.search(f.name)
        if m:
            out.append((float(m.group(1)), f))
    out.sort(key=lambda x: x[0])
    return out


def load_font(size: int = 14):
    for name in ("consola.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def make_sheet(frames: list[tuple[float, Path]], out_path: Path,
               cols: int, cell_w: int, quality: int) -> dict:
    cells = []
    for t, path in frames:
        im = Image.open(path).convert("RGB")
        cell_h = int(cell_w * im.height / im.width)
        cells.append((t, im.resize((cell_w, cell_h), Image.LANCZOS)))

    cell_h = max(im.height for _, im in cells)
    # 画布按实际格数收缩：帧数不足一行时不用全宽画布，避免黑底浪费 token。
    used_cols = min(cols, len(cells))
    rows = (len(cells) + used_cols - 1) // used_cols
    W = used_cols * cell_w + (used_cols + 1) * PAD
    H = rows * (cell_h + LABEL_H) + (rows + 1) * PAD
    sheet = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(sheet)
    font = load_font()

    for i, (t, im) in enumerate(cells):
        r, c = divmod(i, used_cols)
        x = PAD + c * (cell_w + PAD)
        y = PAD + r * (cell_h + LABEL_H + PAD)
        sheet.paste(im, (x, y))
        draw.text((x + 4, y + cell_h + 3), f"{t:.2f}s", fill=FG, font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=quality)
    est = (W * H) // 750
    return {"path": str(out_path), "frames": len(cells),
            "size": f"{W}x{H}", "tokens_est": est}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Pack keyframes into contact sheets")
    ap.add_argument("target", help="video file, analysis dir, runs dir or read dir")
    ap.add_argument("-o", "--output", help="output image path (single-sheet mode)")
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--cell-w", type=int, default=380)
    ap.add_argument("--per-scene", action="store_true",
                    help="one sheet per screen (requires frames.json)")
    ap.add_argument("--quality", type=int, default=88)
    args = ap.parse_args(argv)

    read_dirs = find_read_dirs(args.target)
    results = []
    for rd in read_dirs:
        frames = frames_of(rd)
        if not frames:
            print(f"no scene_*.jpg in {rd}", file=sys.stderr)
            continue

        sheets: list[tuple[str, list[tuple[float, Path]]]] = []
        if args.per_scene:
            meta = rd.parent / "frames.json"
            if meta.is_file():
                import json
                fj = json.loads(meta.read_text(encoding="utf-8"))
                groups: dict[int, list[float]] = defaultdict(list)
                for rec in fj.get("records", []):
                    groups[rec.get("screen", 0)].append(rec["time"])
                for screen in sorted(groups):
                    ts = groups[screen]
                    picked = [(t, p) for t, p in frames
                              if any(abs(t - tt) < 0.05 for tt in ts)]
                    if picked:
                        sheets.append((f"screen{screen:03d}", picked))
            else:
                print("frames.json not found; falling back to one sheet",
                      file=sys.stderr)
        if not sheets:
            sheets = [("all", frames)]

        out_dir = rd.parent / "sheets" if not args.output else Path(args.output).parent
        for name, group in sheets:
            if args.output and len(read_dirs) == 1 and len(sheets) == 1:
                out_path = Path(args.output)
            else:
                out_path = out_dir / f"contact_{name}.jpg"
            r = make_sheet(group, out_path, args.cols, args.cell_w, args.quality)
            r["unit"] = rd.parent.name
            results.append(r)
            print(f"{r['path']}  frames={r['frames']} size={r['size']} "
                  f"tokens~{r['tokens_est']}")

    total = sum(r["tokens_est"] for r in results)
    n_frames = sum(r["frames"] for r in results)
    print(f"-- {len(results)} sheet(s), {n_frames} frames, "
          f"total tokens ~{total}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
