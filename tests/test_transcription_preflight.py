from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/transcription_preflight.py"
spec = importlib.util.spec_from_file_location("preflight", SCRIPT)
preflight = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preflight)


@contextmanager
def service(status=200, payload=None):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", requests
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


class ServiceTests(unittest.TestCase):
    def test_configuration_uses_videocaptioner_environment_precedence(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"
            config.write_text('[whisper_api]\napi_key="file-key"\nmodel="file-model"\n', encoding="utf-8")
            with patch.dict("os.environ", {"VIDEOCAPTIONER_WHISPER_API_KEY": "environment-key"}, clear=True):
                fields, report = preflight.whisper_config(config)
            self.assertEqual(fields["api_key"], "environment-key")
            self.assertEqual(fields["model"], "file-model")
            self.assertNotIn("environment-key", json.dumps(report))

    def test_missing_configuration_does_not_make_a_request(self):
        with patch("httpx.Client") as client:
            report = preflight.probe_api({}, offline=False, timeout=1)
        client.assert_not_called()
        self.assertEqual(report["status"], "configuration_missing")

    def test_metadata_probe_does_not_upload_audio_or_claim_transcription_tested(self):
        with service(payload={"data": [{"id": "test-whisper"}]}) as (base, requests):
            fields = {"api_base": base, "api_key": "secret-test-key", "model": "test-whisper"}
            report = preflight.probe_api(fields, offline=False, timeout=1)
        self.assertEqual(requests, [("GET", "/v1/models", "Bearer secret-test-key")])
        self.assertTrue(report["ready"])
        self.assertFalse(report["transcription_tested"])
        self.assertNotIn(base, json.dumps(report))
        self.assertNotIn(fields["api_key"], json.dumps(report))

    def test_offline_does_not_make_a_request(self):
        with patch("httpx.Client") as client:
            report = preflight.probe_api(
                {"api_base": "https://example.invalid", "api_key": "test", "model": "test"},
                offline=True, timeout=1,
            )
        client.assert_not_called()
        self.assertEqual(report["status"], "not_probed_offline")

    def test_unsupported_models_endpoint_is_not_reported_as_bad_credentials(self):
        for status, expected in [(401, "authentication_failed"), (404, "models_endpoint_unsupported")]:
            with self.subTest(status=status), service(status=status, payload={}) as (base, _):
                result = preflight.probe_api({"api_base": base, "api_key": "test", "model": "test"},
                                             offline=False, timeout=1)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["ready"])

    def test_unlisted_model_and_wrong_payload_do_not_pass(self):
        for payload, expected in [({"data": []}, "model_not_listed"), ({"message": "ok"}, "invalid_response")]:
            with self.subTest(payload=payload), service(payload=payload) as (base, _):
                result = preflight.probe_api({"api_base": base, "api_key": "test", "model": "test"},
                                             offline=False, timeout=1)
                self.assertEqual(result["status"], expected)
                self.assertFalse(result["ready"])


class ModelTests(unittest.TestCase):
    def test_cache_directory_alone_is_not_a_complete_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(preflight.model_assets(root)["complete"])
            (root / "model.bin").write_bytes(b"")
            (root / "config.json").write_text("{}")
            (root / "tokenizer.json").write_text("{}")
            (root / "vocabulary.txt").write_text("test")
            self.assertIn("model.bin", preflight.model_assets(root)["missing"])

    def test_complete_files_still_require_a_working_runtime_and_model_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("model.bin", "vocabulary.txt"):
                (root / name).write_bytes(b"not-a-valid-model")
            for name in ("config.json", "tokenizer.json"):
                (root / name).write_text("{}")
            self.assertTrue(preflight.model_assets(root)["complete"])
            result = preflight.load_local_model(root)
            self.assertFalse(result["ready"])
            self.assertIn(result["status"], ("runtime_missing", "model_load_failed"))


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required for temporary media fixtures")
class VideoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.video = self.root / "lecture.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=32x32:rate=1",
                        "-t", "1", "-c:v", "mpeg4", str(self.video)], check=True, capture_output=True)
        self.subtitle = "1\n00:00:00,000 --> 00:00:00,900\nTest dialogue\n"

    def test_first_sidecar_is_used_without_language_ranking_or_source_changes(self):
        for language in ("zh", "en"):
            (self.root / f"lecture.{language}.srt").write_text(self.subtitle)
        before = (self.video.stat().st_size, self.video.stat().st_mtime_ns)
        result = preflight.inspect_video(self.video)
        self.assertEqual(result["subtitles"]["path"], str(self.root / "lecture.en.srt"))
        self.assertEqual(result["subtitles"]["n_cues"], 1)
        self.assertEqual(before, (self.video.stat().st_size, self.video.stat().st_mtime_ns))

    def test_embedded_text_is_decoded_without_creating_analysis_files(self):
        source = self.root / "subtitle.srt"
        source.write_text(self.subtitle)
        target = self.root / "embedded.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.video), "-i", str(source),
                        "-c:v", "copy", "-c:s", "mov_text", str(target)], check=True, capture_output=True)
        before = set(self.root.iterdir())
        result = preflight.inspect_video(target)
        self.assertEqual(result["subtitles"]["kind"], "embedded")
        self.assertEqual(before, set(self.root.iterdir()))

    def test_bad_first_sidecar_does_not_select_second_and_explicit_failure_never_falls_back(self):
        (self.root / "lecture.a.srt").write_text("not subtitles")
        (self.root / "lecture.b.srt").write_text(self.subtitle)
        result = preflight.inspect_video(self.video)
        self.assertEqual(result["subtitles"]["status"], "unreadable")
        explicit = preflight.inspect_video(self.video, self.root / "missing.srt")
        self.assertEqual(explicit["status"], "explicit_transcript_invalid")

    def test_silent_video_does_not_need_a_transcription_runtime(self):
        result = preflight.inspect_video(self.video)
        route = preflight.recommend(result, {}, {})
        self.assertEqual(route["route"], "visual_only")
        self.assertTrue(route["ready"])


class CliTests(unittest.TestCase):
    def test_missing_video_is_an_input_error_and_emits_parseable_json(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(output), patch.object(
            preflight, "local_whisper", return_value={"status": "no_complete_model", "ready": False, "models": []}
        ), patch.object(preflight, "whisper_config", return_value=({}, {"status": "loaded"})):
            code = preflight.main([str(Path(tmp) / "missing.mp4"), "--offline"])
        report = json.loads(output.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(report["videos"][0]["recommendation"]["route"], "fix_input")

    def test_subtitles_take_precedence_over_asr_and_missing_runtime_is_actionable(self):
        video = {"status": "ok", "has_audio": True, "subtitles": {"status": "available"}}
        self.assertEqual(preflight.recommend(video, {"ready": True}, {"ready": True})["route"], "reuse_subtitles")
        self.assertEqual(preflight.recommend(None, {}, {"status": "runtime_missing"})["route"], "prepare_local_runtime")


if __name__ == "__main__":
    unittest.main()
