"""校验、导出并无重编码写入视频章节。"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


class ChapterError(ValueError):
    pass


def milliseconds(value, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise ChapterError(f"{label} 必须是秒数")
    if not math.isfinite(value) or value < 0:
        raise ChapterError(f"{label} 必须是非负有限数值")
    return round(value * 1000)


def load_chapters(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != 1:
        raise ChapterError("章节文件须包含 version: 1")
    duration = milliseconds(data.get("duration"), "duration")
    chapters = data.get("chapters")
    if not duration or not isinstance(chapters, list) or not chapters:
        raise ChapterError("时长和章节列表不能为空")
    previous_end = 0
    normalized = []
    for index, chapter in enumerate(chapters, 1):
        if not isinstance(chapter, dict):
            raise ChapterError(f"第 {index} 章须为对象")
        start = milliseconds(chapter.get("start"), f"第 {index} 章 start")
        end = milliseconds(chapter.get("end"), f"第 {index} 章 end")
        title = chapter.get("title")
        if not isinstance(title, str) or not title.strip() or any(ord(c) < 32 for c in title):
            raise ChapterError(f"第 {index} 章标题不能为空或包含控制字符")
        if start != previous_end or end <= start or end > duration:
            raise ChapterError(f"第 {index} 章时间无效：须连续、递增且不超出时长")
        normalized.append({"start": start / 1000, "end": end / 1000, "title": title.strip()})
        previous_end = end
    if previous_end != duration:
        raise ChapterError("最后一章须覆盖到视频结束")
    return {"version": 1, "duration": duration / 1000, "chapters": normalized}


def run_tool(name: str, args: list[str]) -> str:
    executable = shutil.which(name)
    if not executable:
        raise ChapterError(f"找不到 {name}，请安装并加入 PATH")
    result = subprocess.run([executable, *args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", check=False)
    if result.returncode:
        raise ChapterError(f"{name} 失败：{result.stderr[-3000:].strip()}")
    return result.stdout


def inspect_video(video: Path) -> dict:
    video = video.resolve(strict=True)
    data = json.loads(run_tool("ffprobe", ["-v", "error", "-show_format",
        "-show_streams", "-show_chapters", "-of", "json", str(video)]))
    try:
        duration = float(data["format"]["duration"])
    except (KeyError, ValueError, TypeError) as exc:
        raise ChapterError("无法读取视频时长") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise ChapterError("视频时长无效")
    return {"path": str(video), "duration": duration,
            "chapters": [{"start": float(c["start_time"]), "end": float(c["end_time"]),
                          "title": c.get("tags", {}).get("title", "")}
                         for c in data.get("chapters", [])],
            "streams": data.get("streams", [])}


def check_duration(data: dict, video: dict) -> None:
    if abs(data["duration"] - video["duration"]) > 0.05:
        raise ChapterError("章节文件时长与视频不一致，请检查视频及时间轴")


def ffmetadata(data: dict) -> str:
    lines = [";FFMETADATA1"]
    for chapter in data["chapters"]:
        title = chapter["title"]
        for char in ("\\", "=", ";", "#"):
            title = title.replace(char, "\\" + char)
        lines.extend(["[CHAPTER]", "TIMEBASE=1/1000",
                      f"START={round(chapter['start'] * 1000)}",
                      f"END={round(chapter['end'] * 1000)}", f"title={title}"])
    return "\n".join(lines) + "\n"


def timestamp(seconds: float) -> str:
    ms = round(seconds * 1000)
    hours, ms = divmod(ms, 3600000)
    minutes, ms = divmod(ms, 60000)
    secs, ms = divmod(ms, 1000)
    return f"{hours:02}:{minutes:02}:{secs:02}.{ms:03}"


def markdown(data: dict) -> str:
    lines = ["# 视频章节", ""]
    for chapter in data["chapters"]:
        title = chapter["title"]
        for char in ("\\", chr(96), "*", "_", "[", "]", "<", ">"):
            title = title.replace(char, "\\" + char)
        lines.append(f"- {timestamp(chapter['start'])}–{timestamp(chapter['end'])}　{title}")
    return "\n".join(lines) + "\n"


def check_target(target: Path, protected: list[Path], force: bool) -> None:
    for source in protected:
        if target.resolve() == source.resolve() or (target.exists() and os.path.samefile(target, source)):
            raise ChapterError("输出不能覆盖输入视频或章节文件")
    if target.exists() and not force:
        raise ChapterError("输出已存在；明确更新时使用 --force")


def publish(temporary: Path, target: Path, force: bool) -> None:
    if force:
        os.replace(temporary, target)
    else:
        os.link(temporary, target)
        temporary.unlink()


def export_chapters(source: Path, target: Path, format: str, force: bool = False) -> dict:
    data = load_chapters(source)
    check_target(target, [source], force)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = ffmetadata(data) if format == "ffmetadata" else markdown(data)
    with tempfile.TemporaryDirectory(prefix=".chapters-", dir=target.parent) as folder:
        temporary = Path(folder) / target.name
        temporary.write_text(text, encoding="utf-8")
        publish(temporary, target, force)
    return {"ok": True, "path": str(target.resolve()), "chapters": len(data["chapters"])}


def stream_types(info: dict) -> Counter:
    return Counter((s.get("codec_type"), s.get("codec_name")) for s in info["streams"]
                   if s.get("codec_type") in {"video", "audio", "subtitle", "attachment"})


def embed(video: Path, source: Path, target: Path | None = None, *,
          force: bool = False, replace_chapters: bool = False) -> dict:
    video, source = video.resolve(strict=True), source.resolve(strict=True)
    target = (target or video.with_name(video.stem + ".chaptered" + video.suffix)).resolve()
    if target.suffix.lower() not in {".mp4", ".mkv"}:
        raise ChapterError("输出仅支持 .mp4 或 .mkv")
    check_target(target, [video, source], force)
    data = load_chapters(source)
    original = inspect_video(video)
    check_duration(data, original)
    if original["chapters"] and not replace_chapters:
        raise ChapterError("视频已有章节；明确替换时使用 --replace-chapters")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".chapters-", dir=target.parent) as folder:
        temporary = Path(folder) / ("output" + target.suffix.lower())
        metadata = Path(folder) / "chapters.ffmetadata"
        metadata.write_text(ffmetadata(data), encoding="utf-8")
        mapping = ["-map", "0"]
        for stream in original["streams"]:
            if original["chapters"] and stream.get("codec_type") == "data" and stream.get("codec_tag_string") == "text":
                mapping.extend(["-map", f"-0:{stream['index']}"])
        run_tool("ffmpeg", ["-hide_banner", "-loglevel", "error", "-nostdin", "-n",
            "-i", str(video), "-f", "ffmetadata", "-i", str(metadata), *mapping,
            "-map_metadata", "0", "-map_chapters", "1", "-c", "copy", str(temporary)])
        result = inspect_video(temporary)
        actual, expected = result["chapters"], data["chapters"]
        if len(actual) != len(expected) or any(
            a["title"] != b["title"] or abs(a["start"] - b["start"]) > 0.05
            or abs(a["end"] - b["end"]) > 0.05 for a, b in zip(actual, expected)
        ):
            raise ChapterError("写入后章节核对失败，未发布输出")
        if stream_types(result) != stream_types(original):
            raise ChapterError("写入后媒体流数量或编码变化，未发布输出")
        check_duration(data, result)
        publish(temporary, target, force)
    return {"ok": True, "path": str(target), "chapters": len(expected),
            "verified": True, "stream_copy": True}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    inspect = commands.add_parser("inspect", help="读取视频时长和现有章节")
    inspect.add_argument("video", type=Path)
    validate = commands.add_parser("validate", help="校验章节时间轴")
    validate.add_argument("chapters", type=Path)
    validate.add_argument("--video", type=Path)
    export = commands.add_parser("export", help="导出章节目录或 FFmpeg 元数据")
    export.add_argument("chapters", type=Path)
    export.add_argument("--format", choices=["markdown", "ffmetadata"], required=True)
    export.add_argument("-o", "--output", type=Path, required=True)
    export.add_argument("--force", action="store_true")
    write = commands.add_parser("embed", help="无重编码写入新视频")
    write.add_argument("video", type=Path)
    write.add_argument("chapters", type=Path)
    write.add_argument("-o", "--output", type=Path)
    write.add_argument("--force", action="store_true")
    write.add_argument("--replace-chapters", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "inspect":
            result = {"ok": True, **inspect_video(args.video)}
        elif args.command == "validate":
            data = load_chapters(args.chapters)
            if args.video:
                check_duration(data, inspect_video(args.video))
            result = {"ok": True, "duration": data["duration"], "chapters": len(data["chapters"])}
        elif args.command == "export":
            result = export_chapters(args.chapters, args.output, args.format, args.force)
        else:
            result = embed(args.video, args.chapters, args.output, force=args.force,
                           replace_chapters=args.replace_chapters)
    except (ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
