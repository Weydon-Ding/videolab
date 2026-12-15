import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import analyze_video as pipeline


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required for temporary media fixtures")
class PipelineTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / "lecture.mp4"
        self.analysis = self.root / "lecture.analysis"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x64:rate=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000", "-t", "1",
                        "-c:v", "mpeg4", "-c:a", "aac", str(self.video)], check=True, capture_output=True)
        self.events = []
        self.split_reused = []
        self.real_av = pipeline.run_av
        self.srt = "1\n00:00:00,000 --> 00:00:00,900\nTest original phrase\n"

    def args(self, *extra):
        args = pipeline.parser().parse_args([str(self.video), "--offline", *extra])
        args.frame_options = []
        return args

    def fake_transcribe(self, video, target, route, args):
        self.events.append("transcribe")
        target.write_text(self.srt, encoding="utf-8")

    def traced_av(self, stage, *args, **kwargs):
        self.events.append(stage)
        result = self.real_av(stage, *args, **kwargs)
        if stage == "split":
            self.split_reused.append(result["skipped"])
        return result

    def execute(self, args=None, transcribe=None):
        with patch.object(pipeline, "select_asr", return_value={"route": "local_whisper", "model_path": "test"}), patch.object(
            pipeline, "transcribe", side_effect=transcribe or self.fake_transcribe
        ), patch.object(pipeline, "run_av", side_effect=self.traced_av):
            return pipeline.run_pipeline(args or self.args())

    def test_split_then_transcribe_then_one_real_frames_pass_and_retry_reuses_results(self):
        before = pipeline.signature(self.video)
        result = self.execute()
        self.assertEqual(result["analysis"], str(self.analysis))
        self.assertEqual({path.name for path in self.root.iterdir()},
                         {"lecture.mp4", "lecture.analysis", "lecture.srt", "lecture.md"})
        self.assertEqual(self.events, ["split", "transcribe", "subtitles", "status", "frames"])
        self.assertEqual(result["frames"]["executions"], 1)
        self.assertFalse(result["artifacts"]["markdown_reused"])
        self.assertTrue(Path(result["artifacts"]["markdown"]).is_file())
        frame_data = json.loads((self.analysis / "frames.json").read_text(encoding="utf-8"))
        self.assertTrue(any(row["status"] == "accepted" for row in frame_data["records"]))
        context = Path(result["artifacts"]["context"])
        self.assertIn("Test original phrase", context.read_text(encoding="utf-8"))
        self.assertEqual(before, pipeline.signature(self.video))
        context_before = pipeline.signature(context, digest=True)
        self.events.clear()
        repeated = self.execute()
        self.assertEqual(self.events, ["split", "subtitles", "status"])
        self.assertEqual(repeated["frames"]["executions"], 0)
        self.assertTrue(repeated["artifacts"]["markdown_reused"])
        self.assertEqual(context_before, pipeline.signature(context, digest=True))

    def test_failed_transcription_never_runs_frames_and_split_survives_retry(self):
        def fail(*args):
            self.events.append("transcribe")
            raise pipeline.PipelineError("transcription_failed", "test failure")

        with self.assertRaises(pipeline.PipelineError):
            self.execute(transcribe=fail)
        self.assertEqual(self.events, ["split", "transcribe"])
        self.assertFalse((self.analysis / "context.md").exists())
        self.events.clear()
        self.execute()
        self.assertEqual(self.split_reused, [False, True])
        self.assertEqual(self.events.count("frames"), 1)

    def test_corrected_generated_subtitle_realigns_once_without_transcription(self):
        self.execute()
        self.assertIn("Test original phrase.", (self.root / "lecture.md").read_text(encoding="utf-8"))
        target = self.root / "lecture.srt"
        target.write_text(self.srt.replace("original", "corrected"), encoding="utf-8")
        self.events.clear()
        self.execute()
        self.assertNotIn("transcribe", self.events)
        self.assertEqual(self.events.count("frames"), 1)
        self.assertIn("Test corrected phrase", (self.analysis / "context.md").read_text(encoding="utf-8"))
        self.assertIn("Test corrected phrase.", (self.root / "lecture.md").read_text(encoding="utf-8"))

    def test_existing_subtitles_never_require_asr_environment(self):
        self.video.with_suffix(".srt").write_text(self.srt, encoding="utf-8")
        with patch.object(pipeline, "select_asr", side_effect=AssertionError("ASR must not be checked")):
            result = pipeline.run_pipeline(self.args())
        self.assertFalse(result["transcription"]["performed"])
        self.assertEqual(result["frames"]["executions"], 1)

    def test_embedded_subtitles_skip_asr_align_once_and_reuse_report_and_caches(self):
        subtitle = self.root / "fixture.srt"
        subtitle.write_text(self.srt, encoding="utf-8")
        embedded = self.root / "embedded.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.video), "-i", str(subtitle),
                        "-map", "0:v:0", "-map", "0:a:0", "-map", "1:0",
                        "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
                        "-metadata:s:s:0", "language=eng", str(embedded)],
                       check=True, capture_output=True)
        subtitle.unlink()  # The only subtitle available to the pipeline is inside the MP4.
        self.video = embedded
        observed = pipeline.preflight.inspect_video(self.video)
        self.assertEqual(observed["status"], "ok")
        self.assertTrue(observed["has_audio"])
        self.assertEqual(observed["subtitles"],
                         {"status": "available", "kind": "embedded", "track": 2})

        def snapshot(folder):
            return {path.relative_to(folder).as_posix():
                    (hashlib.sha256(path.read_bytes()).hexdigest(),
                     path.stat().st_size, path.stat().st_mtime_ns)
                    for path in sorted(folder.rglob("*")) if path.is_file()}

        source_before = snapshot(self.root)
        with patch.object(pipeline, "select_asr", side_effect=AssertionError("ASR must not be checked")) as select_asr, patch.object(
            pipeline, "transcribe", side_effect=AssertionError("ASR must not run")
        ) as transcribe, patch.object(pipeline, "run_av", side_effect=self.traced_av):
            first = pipeline.run_pipeline(self.args())
            self.assertEqual(self.events, ["split", "subtitles", "status", "frames"])
            self.assertEqual(first["frames"], {"executions": 1, "reused": False})
            self.assertFalse(first["transcription"]["performed"])
            self.assertEqual(first["transcription"]["route"], "reuse_subtitles")
            selected = first["transcription"]["subtitle_source"]
            self.assertEqual(selected["kind"], "embedded")
            self.assertEqual(selected["track"], 2)
            extracted = Path(selected["path"])
            self.assertEqual(selected["sha256"], hashlib.sha256(extracted.read_bytes()).hexdigest())
            self.assertIn("Test original phrase", extracted.read_text(encoding="utf-8"))
            analysis = embedded.with_suffix(".analysis")
            for name in ("context.md", "report.html"):
                self.assertIn("Test original phrase", (analysis / name).read_text(encoding="utf-8"))
            records = json.loads((analysis / "frames.json").read_text(encoding="utf-8"))["records"]
            self.assertTrue(any(row["status"] == "accepted" for row in records))
            for row in records:
                self.assertGreater((analysis / row["image"]).stat().st_size, 0)
            before = snapshot(analysis)
            for name in ("cache/video.mkv", "cache/detect_signals.npz", "cache/detect_adaptive.json"):
                self.assertIn(name, before)
                self.assertGreater(before[name][1], 0)
            self.assertEqual([path.name for path in self.root.glob("*.md")], ["embedded.md"])
            self.assertIn("Test original phrase.", (self.root / "embedded.md").read_text(encoding="utf-8"))

            self.events.clear()
            second = pipeline.run_pipeline(self.args())
            self.assertEqual(self.events, ["split", "subtitles", "status"])
            self.assertEqual(second["frames"], {"executions": 0, "reused": True})
            self.assertEqual(second["transcription"], first["transcription"])
            self.assertEqual(self.split_reused, [False, True])
            self.assertEqual(snapshot(analysis), before)
            self.assertEqual([path.name for path in self.root.glob("*.md")], ["embedded.md"])
            select_asr.assert_not_called()
            transcribe.assert_not_called()
        source_after = snapshot(self.root)
        for name, fingerprint in source_before.items():
            self.assertEqual(source_after[name], fingerprint)

    def test_existing_unowned_output_is_not_overwritten(self):
        target = self.root / "lecture.srt"
        target.write_text("keep this file", encoding="utf-8")
        with self.assertRaises(pipeline.PipelineError) as raised:
            self.execute()
        self.assertEqual(raised.exception.kind, "output_exists")
        self.assertEqual(target.read_text(encoding="utf-8"), "keep this file")
        self.assertNotIn("frames", self.events)
        self.assertNotIn("transcribe", self.events)

    def test_occupied_directory_uses_extension(self):
        self.analysis.mkdir()
        self.assertEqual(pipeline.analysis_directory(self.video), self.root / "lecture.mp4.analysis")

    def test_same_size_source_change_refuses_to_reuse_cached_transcript(self):
        self.execute()
        stat = self.video.stat()
        os.utime(self.video, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
        self.events.clear()
        with self.assertRaises(pipeline.PipelineError) as raised:
            self.execute()
        self.assertEqual(raised.exception.kind, "source_changed")
        self.assertEqual(self.events, [])

    def test_empty_successful_transcription_is_remembered_as_no_speech(self):
        def no_speech(video, target, route, args):
            self.events.append("transcribe")
            target.write_text("", encoding="utf-8")

        result = self.execute(transcribe=no_speech)
        self.assertEqual(result["frames"]["executions"], 1)
        self.events.clear()
        repeated = self.execute()
        self.assertNotIn("transcribe", self.events)
        self.assertEqual(repeated["frames"]["executions"], 0)

    def test_missing_asr_does_not_generate_a_visual_only_report(self):
        with patch.object(pipeline, "select_asr", side_effect=pipeline.PipelineError("asr_unavailable", "test")):
            with self.assertRaises(pipeline.PipelineError):
                pipeline.run_pipeline(self.args())
        self.assertFalse((self.analysis / "context.md").exists())


class TranscribeTests(unittest.TestCase):
    def test_api_command_uses_auto_language_and_does_not_expose_error_response(self):
        args = SimpleNamespace(config=None)
        failed = SimpleNamespace(returncode=1, stdout="secret-test-response", stderr="secret-test-endpoint")
        with patch.object(pipeline.subprocess, "run", return_value=failed) as run:
            with self.assertRaises(pipeline.PipelineError) as raised:
                pipeline.transcribe(Path("video.mp4"), Path("output.srt"), {"route": "whisper_api"}, args)
        command = run.call_args.args[0]
        self.assertEqual(command[command.index("--language") + 1], "auto")
        self.assertNotIn("secret-test", str(raised.exception))

    def test_local_transcription_writes_parseable_srt_and_uses_auto_language(self):
        model = Mock()
        model.transcribe.return_value = (iter([SimpleNamespace(start=0.1, end=0.9, text="hello")]), None)
        constructor = Mock(return_value=model)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"faster_whisper": SimpleNamespace(WhisperModel=constructor)}):
            target = Path(tmp) / "output.srt"
            pipeline.transcribe(Path("video.mp4"), target,
                                {"route": "local_whisper", "model_path": "test"}, SimpleNamespace())
            self.assertEqual(pipeline.subtitle_info(target)["n_cues"], 1)
            self.assertIsNone(model.transcribe.call_args.kwargs["language"])
            self.assertTrue(constructor.call_args.kwargs["local_files_only"])


if __name__ == "__main__":
    unittest.main()
