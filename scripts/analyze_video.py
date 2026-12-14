"""Run preflight -> split -> optional ASR -> subtitles -> one frames pass."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

import transcription_preflight as preflight


ROOT = Path(__file__).resolve().parents[1]
AV_ENTRY = "from analysis_video.cli import main; raise SystemExit(main())"


class PipelineError(Exception):
    def __init__(self, kind: str, message: str, *, hint: str | None = None):
        super().__init__(message)
        self.kind, self.hint = kind, hint


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def signature(path: Path, *, digest: bool = False) -> dict:
    stat = path.stat()
    result = {"path": str(path.resolve()), "size": stat.st_size,
              "mtime_utc": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat()}
    if digest:
        result["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def atomic_json(path: Path, data: dict) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def task_lock(task: Path):
    # OS locks are released after a crash, unlike a PID file that can block retries forever.
    with (task / ".pipeline.lock").open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise PipelineError("task_busy", "这个视频任务正在运行，请等待该进程结束") from None
        try:
            yield
        finally:
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def task_directory(source: Path, workspace: Path) -> Path:
    normalized = os.path.normcase(str(source.resolve())).replace("\\", "/")
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", source.stem).rstrip(" .") or "video"
    return workspace.resolve() / f"{name}_{digest}"


def run_av(stage: str, video: Path, analysis: Path, options: list[str] | None = None) -> dict:
    log(f"[{stage}] analysis-video")
    result = subprocess.run(
        [sys.executable, "-c", AV_ENTRY, stage, str(video), "--out", str(analysis), *(options or [])],
        stdout=subprocess.PIPE, text=True, encoding="utf-8",
        env=os.environ | {"PYTHONUTF8": "1"},
    )
    try:
        data = json.loads(result.stdout)
    except ValueError:
        raise PipelineError("invalid_av_response", f"analysis-video 的 {stage} 阶段没有返回有效 JSON") from None
    if result.returncode or not isinstance(data, dict) or data.get("ok") is False:
        raise PipelineError("av_stage_failed", f"analysis-video 的 {stage} 阶段失败（退出码 {result.returncode}）")
    return data


def subtitle_info(path: Path, *, allow_empty: bool = False) -> dict:
    from analysis_video import subtitles

    result, _ = subtitles.result_from_file(path, kind="explicit")
    if result is None:
        if not (allow_empty and path.is_file() and not path.read_text(encoding="utf-8-sig").strip()):
            raise PipelineError("invalid_transcript", "字幕不存在或没有可解析的对白", hint="检查字幕，或用 --transcript 指定校对后的文件")
    return signature(path, digest=True) | {"n_cues": len(result["segments"]) if result else 0,
                                          "no_speech": result is None}


def cached_transcript(record: dict) -> Path | None:
    saved = record.get("selected_transcript") or record.get("transcription")
    if not isinstance(saved, dict) or not saved.get("path"):
        return None
    path = Path(saved["path"])
    if not path.is_file():
        return None
    # A user's edits to an owned subtitle are allowed; its new digest will invalidate alignment.
    subtitle_info(path, allow_empty=bool(saved.get("no_speech")))
    return path


def select_asr(args) -> dict:
    api = {}
    if args.asr != "local" and not args.offline:
        fields, config = preflight.whisper_config(args.config)
        if config["status"] != "loaded" and args.asr == "whisper-api":
            raise PipelineError("invalid_asr_config", "无法读取转录配置，请先运行 transcription_preflight.py")
        api = preflight.probe_api(fields, offline=False, timeout=3)
    if args.asr == "whisper-api":
        if args.offline or not api.get("configured"):
            raise PipelineError("asr_unavailable", "Whisper API 未配置或已指定 --offline")
        # Explicit selection permits attempting an API that does not implement GET /models.
        return {"route": "whisper_api"}
    if args.asr == "auto" and api.get("ready"):
        return {"route": "whisper_api"}
    local = preflight.local_whisper(args.model_dir)
    if local.get("ready"):
        return {"route": "local_whisper", "model_path": local["selected_model"]}
    hint = ("当前环境缺少 faster-whisper；可用 uv run --locked --with faster-whisper python "
            "scripts/analyze_video.py <视频> --offline 重试") if local["status"] == "runtime_missing" else (
                "先运行 scripts/transcription_preflight.py 检查配置和缓存模型；只看画面可显式加 --visual-only")
    raise PipelineError("asr_unavailable", "没有已确认可用的转录路线；不会提前运行无字幕 frames", hint=hint)


def stamp(seconds: float) -> str:
    milliseconds = max(0, round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3600000)
    minutes, milliseconds = divmod(milliseconds, 60000)
    seconds, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"


def transcribe(video: Path, target: Path, route: dict, args) -> None:
    log(f"[transcribe] {route['route']}；自动识别语言")
    if route["route"] == "whisper_api":
        command = [sys.executable, "-m", "videocaptioner.cli.main", "transcribe", str(video),
                   "--asr", "whisper-api", "--language", "auto", "-o", str(target)]
        if args.config:
            command += ["--config", str(args.config)]
        # CLI exceptions may contain service addresses. Do not persist or echo raw ASR output.
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                env=os.environ | {"PYTHONUTF8": "1"})
        if result.returncode:
            raise PipelineError("transcription_failed", f"Whisper API 转录失败（退出码 {result.returncode}），尚未运行 frames",
                                hint="检查服务配置后重试；已完成的 split 会复用")
        return
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(route["model_path"], device="cpu", compute_type="int8",
                             cpu_threads=4, local_files_only=True)
        segments, _ = model.transcribe(str(video), language=None, vad_filter=True, beam_size=5)
        with target.open("x", encoding="utf-8") as handle:
            for index, segment in enumerate(segments, 1):
                handle.write(f"{index}\n{stamp(segment.start)} --> {stamp(segment.end)}\n{segment.text.strip()}\n\n")
                handle.flush()
    except Exception:
        raise PipelineError("transcription_failed", "本地 Whisper 转录失败，尚未运行 frames",
                            hint="检查本地模型与运行环境后重试；已完成的 split 会复用") from None


def render_markdown(subtitle: Path, target: Path) -> dict:
    """Render the selected subtitle with VC's deterministic Markdown formatter."""
    temp = target.with_name(f".{target.stem}.{uuid.uuid4().hex}.md")
    command = [sys.executable, "-m", "videocaptioner.cli.main", "subtitle", str(subtitle),
               "--format", "md", "--no-optimize", "--no-split", "--no-translate",
               "--quiet", "-o", str(temp)]
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                                env=os.environ | {"PYTHONUTF8": "1"})
        if result.returncode or not temp.is_file():
            raise PipelineError("markdown_failed",
                                f"VideoCaptioner Markdown 转换失败（退出码 {result.returncode}）",
                                hint="检查字幕格式或单独运行 videocaptioner subtitle 重试")
        os.replace(temp, target)
        return signature(target, digest=True)
    finally:
        temp.unlink(missing_ok=True)


def markdown_info(path: Path, source: dict) -> dict:
    return {"path": str(path), "source": source,
            "output": signature(path, digest=True)}


def write_segments_srt(segments: list[dict], target: Path) -> None:
    with target.open("w", encoding="utf-8") as handle:
        for index, segment in enumerate(segments, 1):
            handle.write(f"{index}\n{stamp(float(segment['start']))} --> {stamp(float(segment['end']))}\n")
            handle.write(str(segment.get("text", "")))
            handle.write("\n\n")


def check_unchanged(source: Path, video: Path, source_fp: dict, input_fp: dict) -> None:
    if signature(source) != source_fp or signature(video) != input_fp:
        raise PipelineError("source_changed", "源文件或实际输入在处理期间发生变化，已停止，旧成果保留",
                            hint="确认输入后，用新的 --task-dir 重新运行")


def frame_files(analysis: Path) -> dict | None:
    paths = [analysis / name for name in ("metadata.json", "frames.json", "context.md", "report.html")]
    if not all(path.is_file() for path in paths):
        return None
    try:
        frames = json.loads((analysis / "frames.json").read_text(encoding="utf-8"))
        if any(not (analysis / row["image"]).is_file() or (analysis / row["image"]).stat().st_size == 0
               for row in frames["records"]):
            return None
        return {path.name: signature(path, digest=True) for path in paths}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def run_pipeline(args) -> dict:
    video = args.video.expanduser().resolve(strict=True)
    source = (args.source or video).expanduser().resolve(strict=True)
    if not video.is_file() or not source.is_file():
        raise PipelineError("invalid_input", "请指定本地视频文件")
    if str(video).startswith(("\\\\", "//")):
        raise PipelineError("network_input", "请先按项目约定缓存网络视频和外挂字幕，再传本地实际输入",
                            hint="已缓存的输入可配合 --source 指定真实源视频，任务哈希和来源记录仍按源视频计算")
    source_fp, input_fp = signature(source), signature(video)
    if source_fp["size"] != input_fp["size"]:
        raise PipelineError("cache_incomplete", "实际输入与真实源视频大小不一致，请先核对缓存")
    task = args.task_dir.expanduser().resolve() if args.task_dir else task_directory(source, args.workspace)
    analysis = task / "analysis"
    # Let AV validate forwarded options before any transcription or file generation.
    from analysis_video.cli import build_parser

    forbidden = ("--out", "--help", "-h", "--video")
    if any(option.split("=", 1)[0] in forbidden for option in args.frame_options):
        raise PipelineError("invalid_frame_options", "额外参数只能指定 frames 检测设置，不能改变输入或输出位置")
    frame_args = build_parser().parse_args(["frames", str(video), "--out", str(analysis), *args.frame_options])
    mask = getattr(frame_args, "mask", None)
    frame_dependencies = {"mask": signature(Path(mask), digest=True)} if mask else {}
    task.mkdir(parents=True, exist_ok=True)
    with task_lock(task):
        record_path = task / "source.json"
        record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.is_file() else {}
        if not isinstance(record, dict):
            raise PipelineError("invalid_source_record", "source.json 不是有效的来源记录，未覆盖旧成果")
        if record:
            previous = (record.get("source_path"), record.get("source_size"), record.get("source_mtime_utc"))
            if previous != (str(source), source_fp["size"], source_fp["mtime_utc"]):
                raise PipelineError("source_changed", "任务目录中的来源记录与当前源文件不同；未覆盖旧成果",
                                    hint="请用新的 --task-dir；哈希相同也不能复用已变化的源文件")
            if record.get("input_fingerprint", input_fp) != input_fp:
                raise PipelineError("input_changed", "实际输入缓存已变化，请核对后使用新的任务目录")
        for folder in ("analysis", "input", "output"):
            (task / folder).mkdir(exist_ok=True)
        from analysis_video.subtitles import FORMATS

        prefixes = (source.name + ".", source.stem + ".")
        sidecars = [path for path in sorted(source.parent.iterdir())
                    if path.is_file() and path.suffix.lower() in FORMATS and path.name.startswith(prefixes)]
        record.update(source_path=str(source), source_size=source_fp["size"],
                      source_mtime_utc=source_fp["mtime_utc"], actual_input_path=str(video),
                      input_fingerprint=input_fp, subtitles=[signature(path) for path in sidecars])
        atomic_json(record_path, record)
        transcript = args.transcript.expanduser().resolve() if args.transcript else None
        if not args.visual_only and transcript is None:
            # Existing source subtitles take precedence over an older generated transcript.
            observed = preflight.inspect_video(video)
            if observed["status"] == "ok" and observed["subtitles"]["status"] != "available":
                transcript = cached_transcript(record)
        info = preflight.inspect_video(video, transcript)
        saved = record.get("selected_transcript") or record.get("transcription") or {}
        if (transcript and not args.transcript and saved.get("no_speech")
                and info["status"] == "explicit_transcript_invalid"):
            info = preflight.inspect_video(video)
            info["subtitles"] = {"status": "available", "kind": "explicit", "n_cues": 0}
        if info["status"] != "ok":
            raise PipelineError("invalid_input", f"视频或字幕预检失败：{info['status']}")
        needs_asr = not args.visual_only and info["subtitles"]["status"] != "available" and info["has_audio"]
        route = select_asr(args) if needs_asr else {
            "route": "visual_only" if args.visual_only or info["subtitles"]["status"] != "available" else "reuse_subtitles"}
        run_av("split", video, analysis)
        check_unchanged(source, video, source_fp, input_fp)
        if needs_asr:
            target = task / "output" / (source.stem + ".srt")
            if target.exists():
                raise PipelineError("output_exists", "已有未登记的同名字幕，未覆盖",
                                    hint="确认内容后用 --transcript 指定该文件，或使用新的任务目录")
            temp = task / "output" / f".transcript-{uuid.uuid4().hex}.srt"
            transcribe(video, temp, route, args)
            generated = subtitle_info(temp, allow_empty=True)
            check_unchanged(source, video, source_fp, input_fp)
            # Hard-link publication is atomic and refuses to overwrite a file created meanwhile.
            os.link(temp, target)
            temp.unlink()
            transcript = target
            record["transcription"] = subtitle_info(target, allow_empty=generated["no_speech"]) | {
                "backend": route["route"], "language": "auto", "proofreading": "automatic_not_proofread"}
            atomic_json(record_path, record)
        check_unchanged(source, video, source_fp, input_fp)
        no_speech = bool(transcript and not args.visual_only and subtitle_info(transcript, allow_empty=True)["no_speech"])
        subtitle_options = ["--no-subtitles"] if args.visual_only else (
            ["--transcript", str(transcript)] if transcript and not no_speech else [])
        selected = run_av("subtitles", video, analysis, subtitle_options)
        subtitle_source = selected["subtitle_source"]
        expect_subtitles = bool(transcript and not no_speech) or info["subtitles"]["status"] == "available"
        if not args.visual_only and expect_subtitles and subtitle_source["kind"] == "none" and not no_speech:
            raise PipelineError("subtitle_selection_changed", "AV 未能采用预检选中的字幕，已停止，尚未运行 frames")
        markdown = None
        markdown_reused = False
        if not args.visual_only and expect_subtitles and not no_speech:
            markdown_source = subtitle_source.get("path") or (str(transcript) if transcript else None)
            if not markdown_source or not Path(markdown_source).is_file():
                raise PipelineError("markdown_source_missing", "已选字幕没有可供 VideoCaptioner 转换的文件")
            markdown_source_path = Path(markdown_source)
            markdown_target = task / "output" / (source.stem + ".md")
            source_fingerprint = signature(markdown_source_path, digest=True)
            saved_markdown = record.get("markdown")
            needs_markdown = True
            if markdown_target.exists():
                current_output = signature(markdown_target, digest=True)
                if not isinstance(saved_markdown, dict):
                    raise PipelineError("output_exists", "已有未登记或已被修改的同名 Markdown，未覆盖",
                                        hint="确认内容后移走该文件，或使用新的任务目录")
                if saved_markdown.get("output") != current_output:
                    raise PipelineError("output_exists", "已有已修改的同名 Markdown，未覆盖",
                                        hint="确认内容后移走该文件，或使用新的任务目录")
                if saved_markdown.get("source") == source_fingerprint:
                    markdown = saved_markdown
                    markdown_reused = True
                    needs_markdown = False
            if needs_markdown:
                conversion_source = markdown_source_path
                temporary_source = None
                if subtitle_source.get("format") in ("ass", "ssa"):
                    # AV has already removed ASS drawing spans and selected the real dialogue.
                    # Feed those cleaned cues to VC as SRT so drawing coordinates cannot leak into Markdown.
                    temporary_source = analysis / "cache" / f".markdown-source-{uuid.uuid4().hex}.srt"
                    temporary_source.parent.mkdir(parents=True, exist_ok=True)
                    write_segments_srt(selected.get("segments", []), temporary_source)
                    conversion_source = temporary_source
                try:
                    render_markdown(conversion_source, markdown_target)
                finally:
                    if temporary_source is not None:
                        temporary_source.unlink(missing_ok=True)
                markdown = markdown_info(markdown_target, source_fingerprint)
            record["markdown"] = markdown
            atomic_json(record_path, record)
        request = {"input": input_fp, "subtitle_source": subtitle_source,
                   "frame_options": args.frame_options, "frame_dependencies": frame_dependencies}
        # Use the stable source identity, not advisory notes / cue counts from AV's stage response.
        request["subtitle_source"] = {key: subtitle_source.get(key) for key in ("kind", "path", "track", "sha256")}
        previous = record.get("pipeline_frames", {})
        files = frame_files(analysis)
        status = run_av("status", video, analysis)
        reusable = (previous.get("request") == request and files is not None
                    and previous.get("files") == files and status["stages"].get("frames", {}).get("done"))
        if reusable:
            log("[frames] 输入和产物未变化，复用已完成的图文对齐")
            next_step = status["next"]
        else:
            completed = run_av("frames", video, analysis, args.frame_options)
            check_unchanged(source, video, source_fp, input_fp)
            files = frame_files(analysis)
            if files is None:
                raise PipelineError("incomplete_artifacts", "frames 结束但图文材料或报告不完整，未记录完成状态")
            record["pipeline_frames"] = {"request": request, "files": files}
            atomic_json(record_path, record)
            next_step = completed["next"]
        if subtitle_source.get("path"):
            record["selected_transcript"] = signature(Path(subtitle_source["path"]), digest=True)
        elif transcript and not args.visual_only:
            record["selected_transcript"] = subtitle_info(transcript, allow_empty=True)
        if "selected_transcript" in record:
            atomic_json(record_path, record)
        return {"ok": True, "task": str(task), "analysis": str(analysis),
                "transcription": {"performed": needs_asr, "route": route["route"],
                                  "subtitle_source": request["subtitle_source"]},
                "frames": {"reused": bool(reusable), "executions": 0 if reusable else 1},
                "artifacts": {"context": str(analysis / "context.md"),
                               "report": str(analysis / "report.html"),
                               **({"markdown": markdown["path"], "markdown_reused": markdown_reused}
                                  if markdown else {})},
                "next": next_step}


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="预检、分离、必要时转录，最后一次性生成带对白的画面材料。额外 frames 参数放在 -- 后。")
    result.add_argument("video", type=Path)
    result.add_argument("--source", type=Path, help="已缓存视频的真实来源；默认就是输入视频，来源必须可读")
    result.add_argument("--workspace", type=Path, default=ROOT / "workspace")
    result.add_argument("--task-dir", type=Path, help="显式复用或新建一个视频任务目录")
    result.add_argument("--transcript", type=Path, help="优先使用此字幕，不启动转录")
    result.add_argument("--asr", choices=("auto", "whisper-api", "local"), default="auto")
    result.add_argument("--config", type=Path, help="VideoCaptioner 配置文件")
    result.add_argument("--model-dir", type=Path, action="append", default=[])
    result.add_argument("--offline", action="store_true", help="禁用 Whisper 服务请求，只使用已有字幕或本地模型")
    result.add_argument("--visual-only", action="store_true", help="显式只处理画面，不读取字幕或转录")
    return result


def main(argv: list[str] | None = None) -> int:
    tokens = list(sys.argv[1:] if argv is None else argv)
    boundary = tokens.index("--") if "--" in tokens else len(tokens)
    args = parser().parse_args(tokens[:boundary])
    args.frame_options = tokens[boundary + 1:] if boundary < len(tokens) else []
    if args.visual_only and args.transcript:
        parser().error("--visual-only 不能与 --transcript 同时使用")
    try:
        output = run_pipeline(args)
        code = 0
    except PipelineError as exc:
        output = {"ok": False, "error": {"kind": exc.kind, "message": str(exc)}}
        if exc.hint:
            output["error"]["hint"] = exc.hint
        code = 2
    except (OSError, ValueError):
        output = {"ok": False, "error": {"kind": "input_or_workspace_error",
                  "message": "输入、来源记录或工作区不可读写；未自动覆盖旧成果"}}
        code = 2
    except KeyboardInterrupt:
        output = {"ok": False, "error": {"kind": "interrupted", "message": "已中断；再次运行可从已完成的阶段续作"}}
        code = 130
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
