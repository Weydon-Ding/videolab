from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / ".claude/skills/bilibili-download/scripts/read_info.py"
spec = importlib.util.spec_from_file_location("bilibili_info", SCRIPT)
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)


class InfoTests(unittest.TestCase):
    def test_same_article_comments_are_not_counted_twice_across_parts_and_playlist(self):
        comments = [{"id": i, "text": f"comment {i}"} for i in range(119)]
        first = {"id": "BVexample_p1", "comment_count": 200, "comments": comments}
        second = {"id": "BVexample_p2", "comment_count": 200, "comments": comments}
        result = reader.summarize([{"entries": [first, None, second]}, first])
        self.assertEqual(len(result["videos"]), 2)
        self.assertEqual(result["articles"], [{"id": "BVexample", "comment_count_reported": 200,
                                             "comments_field_present": True, "comments_fetched_unique": 119}])
        self.assertEqual(result["comments"]["available_unique"], 119)
        self.assertEqual(result["comments"]["shown"], 20)

    def test_same_comment_id_in_different_articles_is_not_deduplicated(self):
        result = reader.summarize([{"id": name, "comments": [{"id": 1, "text": name}]}
                                   for name in ("BVfirst", "BVsecond")])
        self.assertEqual(result["comments"]["available_unique"], 2)
        self.assertEqual([row["comments_fetched_unique"] for row in result["articles"]], [1, 1])

    def test_pagination_preserves_parent_and_does_not_invent_like_count(self):
        info = {"id": "BVexample", "comments": [
            {"id": 1, "text": "parent", "parent": "root"},
            {"id": 2, "text": "reply", "parent": 1, "author": "reader"},
            {"id": 3, "text": "last"},
        ]}
        result = reader.summarize([info], offset=1, limit=1)["comments"]
        self.assertEqual(result["items"][0]["parent"], 1)
        self.assertEqual(result["items"][0]["text"], "reply")
        self.assertNotIn("like_count", result["items"][0])
        self.assertTrue(result["has_more"])
        self.assertEqual(reader.summarize([info], offset=10)["comments"]["items"], [])

    def test_unrequested_and_empty_comments_are_distinct_from_platform_count(self):
        for extra, present in (({}, False), ({"comments": []}, True)):
            with self.subTest(extra=extra):
                article = reader.summarize([{"id": "BVexample", "comment_count": 119, **extra}])["articles"][0]
                self.assertEqual(article["comment_count_reported"], 119)
                self.assertEqual(article["comments_fetched_unique"], 0)
                self.assertIs(article["comments_field_present"], present)

    def test_summary_omits_headers_cookies_download_urls_and_truncates_description(self):
        info = {"id": "BVexample", "description": "正文" * 100, "http_headers": {"Cookie": "SECRET"},
                "url": "https://example.invalid/SECRET", "formats": [{"url": "SECRET"}],
                "comments": [{"id": 1, "text": "visible", "http_headers": {"token": "SECRET"}}]}
        result = reader.summarize([info], description_limit=10)
        self.assertNotIn("SECRET", json.dumps(result))
        self.assertEqual(len(result["videos"][0]["description"]), 10)
        self.assertTrue(result["videos"][0]["description_truncated"])

    def test_cli_reads_powershell_utf16_without_changing_input(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "info.json"
            path.write_text(json.dumps({"id": "BVexample", "title": "中文标题"}, ensure_ascii=False), encoding="utf-16")
            before = path.read_bytes()
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(reader.main([str(path)]), 0)
            self.assertEqual(json.loads(output.getvalue())["videos"][0]["title"], "中文标题")
            self.assertEqual(path.read_bytes(), before)

    def test_bad_json_and_invalid_pagination_return_structured_error(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "info.json"
            for content, options in (("{", []), ("{}", ["--comments-offset", "-1"]),
                                     ("{}", ["--comments-limit", "201"])):
                path.write_text(content, encoding="utf-8")
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(reader.main([str(path), *options]), 2)
                self.assertFalse(json.loads(output.getvalue())["ok"])

    @unittest.skipUnless(shutil.which("yt-dlp"), "yt-dlp executable required")
    def test_documented_download_options_are_accepted_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "info.json"
            path.write_text(json.dumps({"id": "offline", "title": "fixture", "extractor_key": "Generic",
                                        "webpage_url": "https://example.invalid/fixture", "ext": "mp4",
                                        "url": "https://example.invalid/fixture.mp4",
                                        "vcodec": "h264", "acodec": "aac"}), encoding="utf-8")
            result = subprocess.run([
                "yt-dlp", "--ignore-config", "--simulate", "--load-info-json", str(path),
                "--no-overwrites", "--no-post-overwrites", "--no-write-comments",
                "--no-write-playlist-metafiles", "-f", "bv*+ba/b", "--merge-output-format", "mp4",
                "--remux-video", "mp4", "--write-info-json", "--embed-metadata", "--embed-chapters",
                "--embed-thumbnail", "--embed-subs", "--sub-langs", "all,-danmaku",
                "-P", str(Path(folder) / "input"), "-o", "%(title).150B [%(id)s].%(ext)s",
            ], capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((Path(folder) / "input").exists())


if __name__ == "__main__":
    unittest.main()
