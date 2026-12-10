"""准备与校验独立译文；翻译正文由 Agent 填写。仅使用标准库。"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def read_source(directory: Path) -> list[dict]:
    legacy = directory / "transcript.json"
    if legacy.is_file():
        data = json.loads(legacy.read_text(encoding="utf-8-sig"))
    else:
        result = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "analysis_video.cli", "subtitles", str(directory), "--segments"],
            capture_output=True, text=True, encoding="utf-8",
        )
        if result.returncode != 0:
            message = json.loads(result.stdout).get("error", {}).get("message") if result.stdout else result.stderr
            raise ValueError(message or "无法读取 analysis-video 的已选字幕")
        data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise ValueError("转录文件必须是 JSON 对象")
    segments = data.get("segments")
    if not isinstance(segments, list) or not segments:
        raise ValueError("没有可翻译的转录段落")
    for s in segments:
        if not isinstance(s, dict) or not isinstance(s.get("text"), str):
            raise ValueError("转录段落格式错误")
        for key in ("start", "end"):
            if type(s.get(key)) not in (int, float) or not math.isfinite(s[key]):
                raise ValueError("转录时间戳无效")
        if not 0 <= s["start"] <= s["end"]:
            raise ValueError("转录时间范围无效")
    return segments


def source_digest(segments: list[dict]) -> str:
    source = [[float(s["start"]), float(s["end"]), s["text"]] for s in segments]
    body = json.dumps(source, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def target_path(directory: Path, language: str) -> Path:
    if not re.fullmatch(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*", language):
        raise ValueError("语言代码无效，例如 zh-CN")
    target = directory / "translations" / f"{language}.json"
    if not target.resolve().is_relative_to(directory.resolve()):
        raise ValueError("译文路径超出分析目录")
    return target


def prepare(directory: Path, language: str = "zh-CN", force: bool = False) -> dict:
    source = read_source(directory)
    target = target_path(directory, language)
    if target.exists() and not force:
        raise ValueError("译文文件已存在；先 validate，需要重新生成草稿时显式使用 --force")
    document = {"schema": "video-translation@1", "language": language,
                "source_sha256": source_digest(source), "segments": [
                    {"id": i, "start": s["start"], "end": s["end"],
                     "source": s["text"], "text": ""} for i, s in enumerate(source)]}
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".translation-", dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        staged.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if force:
            os.replace(staged, target)
        else:
            os.link(staged, target)
    return {"path": str(target.resolve()), "segments": len(source), "translated": 0}


def validate(directory: Path, language: str = "zh-CN", require_complete: bool = False) -> dict:
    source = read_source(directory)
    target = target_path(directory, language)
    data = json.loads(target.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("schema") != "video-translation@1" or data.get("language") != language:
        raise ValueError("译文格式或语言不匹配")
    if data.get("source_sha256") != source_digest(source):
        raise ValueError("原始转录已变化，不能沿用旧译文；重新准备并核对")
    if not isinstance(data.get("segments"), list):
        raise ValueError("译文缺少 segments")
    seen, translated = set(), set()
    for row in data["segments"]:
        if not isinstance(row, dict):
            raise ValueError("译文段落格式错误")
        i = row.get("id")
        if type(i) is not int or not 0 <= i < len(source) or i in seen:
            raise ValueError("译文段落编号重复或越界")
        seen.add(i)
        s = source[i]
        if (any(type(row.get(key)) not in (int, float) for key in ("start", "end"))
                or row.get("source") != s["text"] or row.get("start") != s["start"] or row.get("end") != s["end"]):
            raise ValueError("不能修改原文或时间戳")
        if not isinstance(row.get("text"), str):
            raise ValueError("译文必须是字符串")
        if row["text"].strip():
            translated.add(i)
    missing = sorted(set(range(len(source))) - translated)
    if require_complete and missing:
        raise ValueError(f"仍有 {len(missing)} 段未翻译：{missing[:20]}")
    return {"path": str(target.resolve()), "segments": len(source), "translated": len(translated),
            "complete": not missing, "missing_ids": missing}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for command in ("prepare", "validate"):
        child = sub.add_parser(command)
        child.add_argument("directory", type=Path, help="analysis-video 分析目录")
        child.add_argument("--language", default="zh-CN", help="目标语言，默认 zh-CN")
        if command == "prepare":
            child.add_argument("--force", action="store_true", help="覆盖现有译文并重新生成空草稿")
        else:
            child.add_argument("--require-complete", action="store_true", help="未译完也视为错误")
    args = parser.parse_args(argv)
    try:
        directory = args.directory.resolve(strict=True)
        result = (prepare(directory, args.language, args.force) if args.command == "prepare"
                  else validate(directory, args.language, args.require_complete))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
