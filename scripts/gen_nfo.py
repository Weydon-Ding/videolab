"""Generate Kodi/Jellyfin style NFO files for local videos.

Usage:
  uv run --locked python scripts/gen_nfo.py <video-or-directory> [--recursive] [--force]

Field sources are fully programmatic: filename, file mtime, ffprobe and a
sha256 content hash. Empty placeholder elements are kept (not omitted) to
match the style of scraper-generated NFOs. No tool names, analysis paths or
generator versions are written into the output.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
import subprocess
import sys

VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".ts", ".wmv", ".flv"}

NFO_TEMPLATE = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<movie>
  <title>{title}</title>
  <sorttitle>{sorttitle}</sorttitle>
  <outline />
  <plot />
  <tagline />
  <ratings>
    <rating name="local" max="10" default="true">
      <value />
      <votes />
    </rating>
  </ratings>
  <rating />
  <userrating />
  <top250 />
  <premiered>{premiered}</premiered>
  <year>{year}</year>
  <dateadded>{dateadded}</dateadded>
  <runtime>{runtime}</runtime>
  <mpaa />
  <genre />
  <country />
  <studio />
  <director />
  <credits />
  <status />
  <trailer />
  <uniqueid type="local" default="true">{uid}</uniqueid>
  <id>{uid}</id>
  <fileinfo>
    <streamdetails>
      <video>
        <codec>{vcodec}</codec>
        <aspect>{aspect}</aspect>
        <width>{width}</width>
        <height>{height}</height>
        <durationinseconds>{duration_s:.0f}</durationinseconds>
      </video>
      <audio>
        <codec>{acodec}</codec>
        <channels>{achannels}</channels>
      </audio>
      <subtitle>
        <codec />
      </subtitle>
    </streamdetails>
  </fileinfo>
  <watched>false</watched>
  <playcount />
  <lastplayed />
</movie>
"""


def ffprobe(video: str) -> dict | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error",
             "-show_entries", "stream=codec_name,codec_type,width,height,channels",
             "-show_entries", "format=duration",
             "-of", "json", video],
            capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            return None
        return json.loads(out.stdout)
    except (OSError, ValueError, json.JSONDecodeError, subprocess.TimeoutExpired):
        return None


def sha16(video: str) -> str:
    h = hashlib.sha256()
    with open(video, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def generate(video: str, force: bool) -> str:
    """Generate NFO for one video. Returns a status line."""
    base, _ = os.path.splitext(video)
    nfo_path = base + ".nfo"
    if os.path.exists(nfo_path) and not force:
        return f"skip    {video} (nfo exists)"

    probe = ffprobe(video)
    if not probe:
        return f"FAIL    {video} (ffprobe failed or timed out)"
    vstream = next((s for s in probe["streams"] if s["codec_type"] == "video"), None)
    if vstream is None:
        return f"FAIL    {video} (no video stream)"
    astream = next((s for s in probe["streams"] if s["codec_type"] == "audio"), None)
    try:
        duration_s = float(probe["format"]["duration"])
    except (KeyError, ValueError):
        duration_s = 0.0

    st = os.stat(video)
    mtime = datetime.datetime.fromtimestamp(st.st_mtime)
    title = os.path.splitext(os.path.basename(video))[0]

    text = NFO_TEMPLATE.format(
        title=title,
        sorttitle=title.lower(),
        premiered=mtime.strftime("%Y-%m-%d"),
        year=mtime.strftime("%Y"),
        dateadded=mtime.strftime("%Y-%m-%d %H:%M:%S"),
        runtime=max(1, round(duration_s / 60)) if duration_s else 1,
        uid=sha16(video),
        vcodec=vstream.get("codec_name", ""),
        aspect=f"{vstream['width']}:{vstream['height']}",
        width=vstream.get("width", ""),
        height=vstream.get("height", ""),
        duration_s=duration_s,
        acodec=astream.get("codec_name", "") if astream else "",
        achannels=astream.get("channels", "") if astream else "",
    )
    # open() with explicit utf-8 avoids GBK default on Windows.
    with io.open(nfo_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return f"write   {nfo_path}"


def collect(root: str, recursive: bool) -> list[str]:
    if os.path.isfile(root):
        return [root]
    videos = []
    if recursive:
        for dirpath, _dirs, files in os.walk(root):
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                    videos.append(os.path.join(dirpath, name))
    else:
        for name in sorted(os.listdir(root)):
            p = os.path.join(root, name)
            if os.path.isfile(p) and os.path.splitext(name)[1].lower() in VIDEO_EXTS:
                videos.append(p)
    return videos


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Generate NFO files for videos")
    ap.add_argument("target", help="video file or directory")
    ap.add_argument("--recursive", action="store_true",
                    help="walk directory recursively")
    ap.add_argument("--force", action="store_true",
                    help="overwrite existing .nfo files")
    args = ap.parse_args(argv)

    if not os.path.exists(args.target):
        print(f"not found: {args.target}", file=sys.stderr)
        return 2

    videos = collect(args.target, args.recursive)
    if not videos:
        print("no video files found", file=sys.stderr)
        return 2

    failed = 0
    for v in videos:
        try:
            line = generate(v, args.force)
        except OSError as exc:
            line = f"FAIL    {v} ({exc})"
            failed += 1
        print(line)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
