"""Build contact sheets from analysis-video keyframes.

Packs keyframes into grid sheets with timestamp labels, using thumbnails
when available and original frames otherwise.

Usage:
  python contact_sheet.py <video-or-read-dir> [-o OUT] [--cols N]
                          [--cell-w PX] [--max-edge PX] [--min-cell-w PX]
                          [--per-scene] [--quality N]

Output paths default to the analysis unit's `cache/sheets/` directory.
Token estimate (width*height/750) is printed for each sheet.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TS_RE = re.compile(r"_t(\d+(?:\.\d+)?)\.jpg$")
LABEL_H = 22
PAD = 6
DEFAULT_MAX_EDGE = 1568
DEFAULT_MIN_CELL_W = 280
BG = (18, 18, 18)
FG = (220, 220, 220)


def analysis_for(video: Path) -> Path:
    candidates = (video.with_suffix(".analysis"), video.with_name(video.name + ".analysis"))
    unverified = []
    for directory in dict.fromkeys(candidates):
        if not directory.is_dir():
            continue
        try:
            state = json.loads((directory / "state.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = None
        source = state.get("source") if isinstance(state, dict) else None
        recorded = source.get("path") if isinstance(source, dict) else None
        if isinstance(recorded, str) and recorded:
            if Path(recorded).resolve() == video.resolve():
                return directory
        else:
            unverified.append(directory)
    if len(unverified) == 1:
        return unverified[0]
    raise SystemExit(f"cannot select an analysis directory for {video}; pass the directory explicitly")


def frame_dirs(unit: Path) -> tuple[Path, Path, Path]:
    return unit / "cache/read", unit / "read", unit / "frames"


def find_units(target: str) -> list[Path]:
    path = Path(target)
    if path.name == "read" and not path.is_file():
        path = path.parent.parent if path.parent.name == "cache" else path.parent
    analysis = analysis_for(path) if path.is_file() else path
    if any(directory.is_dir() for directory in frame_dirs(analysis)):
        return [analysis]
    runs = analysis if analysis.name == "runs" else analysis / "runs"
    found = [unit for unit in sorted(runs.glob("*"))
             if any(directory.is_dir() for directory in frame_dirs(unit))]
    if not found:
        raise SystemExit(f"cannot locate analysis frames or thumbnails from: {target}")
    return found


def frames_of(unit: Path) -> list[tuple[float, Path]]:
    cached, legacy, originals = frame_dirs(unit)
    inventory = (originals,) if originals.is_dir() else (cached, legacy)
    names = {path.name for directory in inventory
             for path in directory.glob("scene_*.jpg") if path.is_file()}
    out = []
    for name in sorted(names):
        match = TS_RE.search(name)
        if not match:
            continue
        original = originals / name
        modified = original.stat().st_mtime_ns if original.is_file() else 0
        frame = next((path for path in (cached / name, legacy / name)
                      if path.is_file() and path.stat().st_mtime_ns >= modified), original)
        out.append((float(match.group(1)), frame))
    out.sort(key=lambda item: item[0])
    return out


def load_font(size: int = 14):
    for name in ("consola.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


@dataclass(frozen=True)
class Grid:
    cols: int
    rows: int
    cell_h: int
    width: int
    height: int

    @property
    def long_edge(self) -> int:
        return max(self.width, self.height)


def choose_grid(count: int, cell_w: int, cell_h: int, max_edge: int,
                cols: int | None = None) -> Grid:
    best_score = None
    for columns in range(1, count + 1) if cols is None else (min(cols, count),):
        rows = (count + columns - 1) // columns
        grid = Grid(columns, rows, cell_h,
                    columns * (cell_w + PAD) + PAD,
                    rows * (cell_h + LABEL_H + PAD) + PAD)
        score = (max(max_edge, grid.long_edge), columns * rows - count, grid.long_edge)
        if best_score is None or score < best_score:
            best, best_score = grid, score
    return best


def scaled_height(image: Image.Image, cell_w: int) -> int:
    return max(1, cell_w * image.height // image.width)


def plan_pages(frames: list[tuple[float, Path]], heights: dict[Path, int], cell_w: int,
               max_edge: int, min_cell_w: int, cols: int | None):
    pages = []
    start = 0
    while start < len(frames):
        cell_h = 0
        best = None
        for end in range(start, len(frames)):
            cell_h = max(cell_h, heights[frames[end][1]])
            grid = choose_grid(end - start + 1, cell_w, cell_h, max_edge, cols)
            if cell_w * max_edge < min_cell_w * grid.long_edge:
                break
            best = grid
        else:
            end = len(frames)
        if best is None:
            raise ValueError(f"{frames[start][1].name}: even one frame is below --min-cell-w; "
                             "increase --max-edge or lower --min-cell-w")
        pages.append((frames[start:end], best))
        start = end
    return pages


def make_sheet(frames: list[tuple[float, Path]], out_path: Path, grid: Grid,
               cell_w: int, quality: int) -> dict:
    sheet = Image.new("RGB", (grid.width, grid.height), BG)
    draw = ImageDraw.Draw(sheet)
    font = load_font()

    for index, (time, path) in enumerate(frames):
        row, column = divmod(index, grid.cols)
        left = PAD + column * (cell_w + PAD)
        top = PAD + row * (grid.cell_h + LABEL_H + PAD)
        with Image.open(path) as image:
            resized = image.convert("RGB").resize((cell_w, scaled_height(image, cell_w)), Image.LANCZOS)
        sheet.paste(resized, (left, top))
        draw.text((left + 4, top + grid.cell_h + 3), f"{time:.2f}s", fill=FG, font=font)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=quality)
    return {"path": str(out_path), "frames": len(frames),
            "size": f"{grid.width}x{grid.height}", "tokens_est": grid.width * grid.height // 750}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Pack keyframes into contact sheets")
    ap.add_argument("target", help="video file, analysis dir, runs dir or read dir")
    ap.add_argument("-o", "--output", help="output image path; multiple pages get numbered suffixes")
    ap.add_argument("--cols", type=int, help="固定列数；默认根据缩放和留白自动选择")
    ap.add_argument("--cell-w", type=int, default=380)
    ap.add_argument("--max-edge", type=int, default=DEFAULT_MAX_EDGE,
                    help=f"估算读图缩放时的长边预算，默认 {DEFAULT_MAX_EDGE}px")
    ap.add_argument("--min-cell-w", type=int, default=None,
                    help=f"估算缩放后的最小格宽，默认 {DEFAULT_MIN_CELL_W}px 或格宽（取较小值）")
    ap.add_argument("--per-scene", action="store_true",
                    help="group pages by screen (requires frames.json)")
    ap.add_argument("--quality", type=int, default=88)
    args = ap.parse_args(argv)
    if args.cols is not None and args.cols < 1:
        ap.error("--cols must be positive")
    if args.cell_w < 1 or args.max_edge < 1:
        ap.error("--cell-w and --max-edge must be positive")
    min_cell_w = args.min_cell_w if args.min_cell_w is not None else min(DEFAULT_MIN_CELL_W, args.cell_w)
    if not 1 <= min_cell_w <= args.cell_w:
        ap.error("--min-cell-w must be positive and no greater than --cell-w")

    units = find_units(args.target)
    outputs = []
    for unit in units:
        frames = frames_of(unit)
        if not frames:
            print(f"no scene_*.jpg in {unit}", file=sys.stderr)
            continue

        sheets: list[tuple[str, list[tuple[float, Path]]]] = []
        if args.per_scene:
            meta = unit / "frames.json"
            if meta.is_file():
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
                print("frames.json not found; laying out the whole video together",
                      file=sys.stderr)
        if not sheets:
            sheets = [("all", frames)]

        heights = {}
        for _, path in frames:
            with Image.open(path) as image:
                heights[path] = scaled_height(image, args.cell_w)
        for name, group in sheets:
            try:
                pages = plan_pages(group, heights, args.cell_w, args.max_edge, min_cell_w, args.cols)
            except ValueError as exc:
                ap.error(str(exc))
            for index, (page, grid) in enumerate(pages, start=1):
                suffix = f"_{index:03d}" if len(pages) > 1 else ""
                outputs.append((unit / "cache/sheets" / f"contact_{name}{suffix}.jpg", page, grid))

    results = []
    for index, (out_path, page, grid) in enumerate(outputs, start=1):
        if args.output:
            target = Path(args.output)
            out_path = (target if len(outputs) == 1 else
                        target.with_name(f"{target.stem}_{index:03d}{target.suffix}"))
        result = make_sheet(page, out_path, grid, args.cell_w, args.quality)
        results.append(result)
        effective_w = args.cell_w * min(args.max_edge, grid.long_edge) // grid.long_edge
        print(f"{result['path']}  frames={result['frames']} size={result['size']} "
              f"grid={grid.cols}x{grid.rows} cell~{effective_w}px tokens~{result['tokens_est']}")

    total = sum(r["tokens_est"] for r in results)
    n_frames = sum(r["frames"] for r in results)
    print(f"-- {len(results)} sheet(s), {n_frames} frames, "
          f"total tokens ~{total}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
