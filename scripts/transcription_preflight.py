"""Read-only subtitle / Whisper preflight. Run with the project's locked uv environment."""

from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from urllib.parse import urlsplit, urlunsplit


def whisper_config(path: Path | None = None) -> tuple[dict, dict]:
    """Use VideoCaptioner's own defaults and environment precedence; never emit values."""
    try:
        from videocaptioner.cli.config import CONFIG_FILE, build_config

        selected = path or CONFIG_FILE
        if path is not None and not selected.is_file():
            return {}, {"status": "config_missing"}
        if selected.exists():
            with selected.open("rb") as handle:
                tomllib.load(handle)
        captured = io.StringIO()
        with redirect_stderr(captured), redirect_stdout(captured):
            config = build_config(config_path=selected)
        fields = config.get("whisper_api", {})
        if not isinstance(fields, dict):
            return {}, {"status": "config_invalid"}
        for name in ("api_key", "api_base", "model"):
            if not isinstance(fields.get(name, ""), str):
                return {}, {"status": "config_invalid"}
        return fields, {
            "status": "loaded",
            "file_exists": selected.is_file(),
            "environment_overrides": any(
                name in os.environ
                for name in ("VIDEOCAPTIONER_WHISPER_API_KEY", "VIDEOCAPTIONER_WHISPER_API_BASE")
            ),
            "warnings": bool(captured.getvalue()),
        }
    except ImportError:
        return {}, {"status": "videocaptioner_missing"}
    except (OSError, ValueError, TypeError):
        return {}, {"status": "config_invalid"}


def probe_api(fields: dict, *, offline: bool, timeout: float) -> dict:
    result = {
        "configured": False,
        "ready": False,
        "transcription_tested": False,
        "audio_uploaded": False,
    }
    key = fields.get("api_key", "").strip()
    base = fields.get("api_base", "").strip()
    model = fields.get("model", "").strip()
    if not key or not base or not model:
        return result | {"status": "configuration_missing"}
    try:
        parsed = urlsplit(base)
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            return result | {"status": "configuration_invalid"}
        # Same root-path normalization as VideoCaptioner; preserve custom API prefixes.
        endpoint = urlunsplit((parsed.scheme, parsed.netloc,
                               (parsed.path.rstrip("/") or "/v1") + "/models", "", ""))
    except ValueError:
        return result | {"status": "configuration_invalid"}
    result["configured"] = True
    if offline:
        return result | {"status": "not_probed_offline"}
    try:
        import httpx

        # Do not follow redirects with the configured credential; never print raw exceptions.
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            with client.stream("GET", endpoint, headers={"Authorization": f"Bearer {key}"}) as response:
                code = response.status_code
                if code in (401, 403):
                    return result | {"status": "authentication_failed", "http_status": code}
                if code in (404, 405):
                    return result | {"status": "models_endpoint_unsupported", "http_status": code}
                if not 200 <= code < 300:
                    return result | {"status": "http_error", "http_status": code}
                body = bytearray()
                for chunk in response.iter_bytes():
                    body.extend(chunk)
                    if len(body) > 1024 * 1024:
                        return result | {"status": "invalid_response"}
        payload = json.loads(body)
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            return result | {"status": "invalid_response"}
        listed = any(isinstance(row, dict) and row.get("id") == model for row in rows)
        # /models checks reachability/auth/model discovery, NOT the transcription operation.
        return result | {
            "status": "model_listed" if listed else "model_not_listed",
            "model_listed": listed,
            "ready": listed,
            "readiness_scope": "metadata_only",
        }
    except ImportError:
        return result | {"status": "http_client_missing"}
    except Exception as exc:
        # Exception messages and response bodies can contain internal URLs or credentials.
        import httpx

        status = "timeout" if isinstance(exc, httpx.TimeoutException) else "request_failed"
        return result | {"status": status}


def hub_cache() -> Path:
    for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(name):
            return Path(os.environ[name]).expanduser()
    home = os.environ.get("HF_HOME")
    if home:
        return Path(home).expanduser() / "hub"
    cache = Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache")))
    return cache.expanduser() / "huggingface" / "hub"


def model_assets(path: Path) -> dict:
    result = {"path": str(path.absolute()), "complete": False}
    try:
        required = ("model.bin", "config.json", "tokenizer.json")
        missing = [name for name in required
                   if not (path / name).is_file() or (path / name).stat().st_size == 0]
        if not any((path / name).is_file() and (path / name).stat().st_size > 0
                   for name in ("vocabulary.txt", "vocabulary.json")):
            missing.append("vocabulary.txt or vocabulary.json")
        if missing:
            return result | {"status": "incomplete", "missing": missing}
        for name in ("config.json", "tokenizer.json"):
            with (path / name).open(encoding="utf-8") as handle:
                if not isinstance(json.load(handle), dict):
                    return result | {"status": "invalid_metadata"}
        return result | {"status": "complete", "complete": True}
    except (OSError, ValueError):
        return result | {"status": "unreadable_or_invalid"}


def load_local_model(path: Path, *, timeout: float = 20) -> dict:
    env = os.environ | {"HF_HUB_OFFLINE": "1", "HF_HUB_DISABLE_TELEMETRY": "1", "PYTHONUTF8": "1"}
    try:
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--check-local-model", str(path)],
            env=env, capture_output=True, text=True, encoding="utf-8", timeout=timeout,
        )
        if completed.returncode:
            return {"status": "model_load_failed", "ready": False}
        result = json.loads(completed.stdout)
        if result.get("status") in ("runtime_missing", "model_load_failed", "loaded"):
            return result
    except subprocess.TimeoutExpired:
        return {"status": "model_load_timeout", "ready": False}
    except (OSError, ValueError, AttributeError):
        pass
    return {"status": "model_load_failed", "ready": False}


def local_whisper(directories: list[Path], *, cache: Path | None = None) -> dict:
    paths = [path.expanduser() for path in directories]
    cache_unreadable = False
    try:
        paths.extend(sorted((cache or hub_cache()).glob("models--*whisper*/snapshots/*")))
    except OSError:
        cache_unreadable = True
    models = [model_assets(path) for path in dict.fromkeys(paths)]
    result = {"status": "no_complete_model", "ready": False, "models": models,
              "network_used": False, "cache_unreadable": cache_unreadable}
    for model in models:
        if not model["complete"]:
            continue
        loaded = load_local_model(Path(model["path"]))
        model["load_status"] = loaded["status"]
        if loaded.get("ready"):
            return result | {"status": "loaded", "ready": True,
                             "selected_model": model["path"], "device": "cpu"}
        result["status"] = loaded["status"]
        if loaded["status"] == "runtime_missing":
            break
    return result


def inspect_video(video: Path, transcript: Path | None = None) -> dict:
    result = {"video": str(video.absolute()), "status": "ok", "has_audio": False,
              "subtitles": {"status": "none"}}
    if not video.is_file():
        return result | {"status": "video_missing"}
    try:
        import av
        from analysis_video import subtitles

        with av.open(str(video)) as container:
            result["has_audio"] = bool(container.streams.audio)
            tracks = []
            for stream in container.streams.subtitles:
                try:
                    is_text = bool(stream.codec_context.codec.text_sub)
                except Exception:
                    is_text = False
                tracks.append({"index": stream.index, "text": is_text})
        selected = transcript if transcript is not None else subtitles.find_sidecar(video)
        if selected is not None:
            parsed, _ = subtitles.result_from_file(selected, kind="explicit" if transcript else "sidecar")
            if parsed is not None:
                result["subtitles"] = {
                    "status": "available", "kind": "explicit" if transcript else "sidecar",
                    "path": str(selected.absolute()), "n_cues": len(parsed["segments"]),
                }
                return result
            result["subtitles"] = {"status": "unreadable", "path": str(selected.absolute())}
            if transcript is not None:
                return result | {"status": "explicit_transcript_invalid"}
        # Confirm a nonempty decoded text cue; do not mistake an empty or bitmap track for dialogue.
        # Forced/default/language flags do not change project subtitle selection order.
        for track in tracks:
            if not track["text"]:
                continue
            with av.open(str(video)) as container:
                stream = next(stream for stream in container.streams.subtitles if stream.index == track["index"])
                for packet in container.demux(stream):
                    if not packet.size or packet.pts is None:
                        continue
                    try:
                        rects = packet.decode()
                    except Exception:
                        continue
                    for rect in rects:
                        text = getattr(rect, "dialogue", "")
                        if isinstance(text, bytes):
                            text = text.decode("utf-8", "replace")
                        if text and subtitles.clean_text(text):
                            result["subtitles"] = {"status": "available", "kind": "embedded",
                                                   "track": track["index"]}
                            return result
        return result
    except ImportError:
        return result | {"status": "video_dependencies_missing"}
    except Exception:
        return result | {"status": "video_or_subtitles_unreadable"}


def recommend(video: dict | None, api: dict, local: dict) -> dict:
    if video is not None:
        if video["status"] != "ok":
            return {"route": "fix_input", "ready": False, "reason": video["status"]}
        if video["subtitles"]["status"] == "available":
            return {"route": "reuse_subtitles", "ready": True,
                    "reason": "已有可读取的字幕，不需要转录"}
        if not video["has_audio"]:
            return {"route": "visual_only", "ready": True, "reason": "没有字幕或音轨，仅分析画面"}
    if api.get("ready"):
        return {"route": "whisper_api", "ready": True,
                "reason": "服务可连通且列出了配置模型；尚未实际测试转录", "transcription_tested": False}
    if local.get("ready"):
        return {"route": "local_whisper", "ready": True, "reason": "本地模型已离线加载，无需上传音频"}
    if local.get("status") == "runtime_missing":
        return {"route": "prepare_local_runtime", "ready": False,
                "reason": "已有完整缓存模型，但当前 Python 环境缺少 faster-whisper"}
    if api.get("configured"):
        return {"route": "check_whisper_api", "ready": False,
                "reason": "已有服务配置，但本次检查尚不能确认可用"}
    return {"route": "visual_only" if video else "configure_transcription", "ready": False,
            "reason": "未找到已确认可用的转录路线；可继续画面分析或配置转录环境"}


def check_model_worker(path: Path) -> dict:
    try:
        # Loading stays offline and uses CPU, so a cached CUDA-only environment is not assumed.
        if importlib.util.find_spec("faster_whisper") is None:
            return {"status": "runtime_missing", "ready": False}
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            from faster_whisper import WhisperModel

            WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=1,
                         local_files_only=True)
        return {"status": "loaded", "ready": True}
    except Exception:
        return {"status": "model_load_failed", "ready": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读检查字幕、Whisper 服务与本地缓存模型；不上传音频、不安装依赖。")
    parser.add_argument("videos", nargs="*", type=Path, help="可同时检查多个本地视频；省略时只检查转录环境")
    parser.add_argument("--transcript", type=Path, help="显式字幕文件（只能与一个视频一起使用）")
    parser.add_argument("--config", type=Path, help="VideoCaptioner 的 TOML 配置；默认沿用其配置和环境变量")
    parser.add_argument("--model-dir", action="append", type=Path, default=[], help="额外的 CTranslate2 Whisper 模型目录，可重复")
    parser.add_argument("--offline", action="store_true", help="跳过服务网络请求；本地模型始终只从磁盘加载")
    parser.add_argument("--timeout", type=float, default=3, help="服务请求超时秒数（默认 3）；本地模型加载限时 20 秒")
    parser.add_argument("--format", choices=("json", "text"), default="json")
    parser.add_argument("--check-local-model", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.check_local_model:
        print(json.dumps(check_model_worker(args.check_local_model)))
        return 0
    if not math.isfinite(args.timeout) or args.timeout <= 0 or args.timeout > 60:
        parser.error("--timeout 必须大于 0 且不超过 60 秒")
    if args.transcript is not None and len(args.videos) != 1:
        parser.error("--transcript 需要且只接受一个视频")
    fields, config = whisper_config(args.config)
    api = probe_api(fields, offline=args.offline, timeout=args.timeout)
    local = local_whisper(args.model_dir)
    videos = [inspect_video(video, args.transcript) for video in args.videos]
    for video in videos:
        video["recommendation"] = recommend(video, api, local)
    output = {"schema_version": 1, "read_only": True, "config": config,
              "whisper_api": api, "local_whisper": local, "videos": videos}
    if not videos:
        output["recommendation"] = recommend(None, api, local)
    if args.format == "json":
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        print(f"Whisper 服务：{api['status']}（仅检查元数据，不上传音频）")
        print(f"本地 Whisper：{local['status']}；发现 {len(local['models'])} 个模型目录")
        for item in videos or [output]:
            route = item["recommendation"]
            if "video" in item:
                print(item["video"])
            print(f"  建议：{route['route']} — {route['reason']}")
    # Unavailable transcription is a diagnostic result, not a failed check; bad inputs are errors.
    return 2 if any(video["status"] != "ok" for video in videos) or config["status"] not in ("loaded",) else 0


if __name__ == "__main__":
    raise SystemExit(main())
