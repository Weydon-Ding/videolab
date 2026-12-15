from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

from PIL import Image

from scripts import download_bilibili as downloader


BVID = "BV1d6Tc6JE56"


def response(**fields):
    video = dict(bvid=BVID, title="测试/演示", parts="1", requires_payment="false", pay_preview="false",
                 mid="123", author="作者 (mid: 123)", face="https://example.org/a.jpg", pubdate_ts="1704038400",
                 payment_type="", reply="15", duration_sec="1", thumbnail="http://i0.hdslb.com/test.jpg")
    video.update(fields)
    return {"ok": True, "data": [dict(field=key, value=value) for key, value in video.items()]}


class DownloadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "测试_演示"
        self.count = 1
        self.cli = Mock(side_effect=self.invoke)
        self.fixture = self.root / "fixture.mp4"
        self.fixture.write_bytes(b"fixture")
        cover = patch.object(downloader, "load_cover", side_effect=self.cover)
        cover.start()
        self.addCleanup(cover.stop)

    def cover(self, row, directory, offline):
        self.assertEqual(row["cover"], "https://i0.hdslb.com/test.jpg")
        Image.new("RGB", (16, 9)).save(directory / f"{BVID}.jpg")

    def invoke(self, command, bvid, *options):
        self.assertEqual(bvid, BVID)
        if command == "video":
            if options:
                return response(parts=str(self.count), series_title="测试/演示", title="A & B", page=options[1],
                                cid=f"100{options[1]}")
            return response(parts=str(self.count))
        if command == "comments":
            return dict(ok=True, data=[{"text": "hello"}])
        self.assertEqual(command, "download")
        self.assertEqual(options[::2], ("--page", "--output"))
        shutil.copyfile(self.fixture, Path(options[3]) / f"{BVID}_p{options[1]}_demo.mp4")
        return dict(ok=True, data=[dict(bvid=BVID, status="success")])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_single_and_reuse(self):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=size=64x64:rate=2",
                        "-t", "1", "-c:v", "mpeg4", str(self.fixture)], check=True)
        first = downloader.download(self.root, BVID, cli=self.cli)
        self.assertEqual(first["files"][0]["streams"], ["video"])
        self.assertEqual(first["comments"]["returned"], 1)
        self.assertEqual(first["comments"]["total"], "15")
        person = self.root / "upper_face/1/123/person.nfo"
        self.assertEqual(ET.parse(person).findtext("dateadded"), "2024-01-01 00:00:00")
        self.assertEqual(ET.parse(person).findtext("sorttitle"), "123")
        movie = ET.parse(self.folder / f"{BVID}.nfo")
        self.assertEqual(movie.findtext("actor/role"), "作者")
        self.assertEqual(movie.findtext("premiered"), "2024-01-01")
        person.write_bytes(b"existing")
        self.assertEqual({path.name for path in self.folder.iterdir()},
                         {f"{BVID}.mp4", f"{BVID}.nfo", f"{BVID}-poster.jpg", "cache"})
        self.cli.reset_mock()
        second = downloader.download(self.root, BVID, cli=self.cli)
        self.assertTrue(second["files"][0]["reused"])
        self.assertEqual(person.read_bytes(), b"existing")
        self.cli.assert_called_once_with("video", BVID)

    @patch.object(downloader, "probe", return_value={})
    def test_selected_then_all(self, probe):
        self.count = 2
        downloader.download(self.root, f"https://www.bilibili.com/video/{BVID}/?p=2", cli=self.cli)
        season = self.folder / "Season 1"
        self.assertEqual([path.name for path in season.glob("*.mp4")], [f"{BVID} - S01E02.mp4"])
        self.assertTrue((self.folder / "tvshow.nfo").is_file())
        self.assertTrue((season / f"{BVID} - S01E02-thumb.jpg").is_file())
        episode = ET.parse(season / f"{BVID} - S01E02.nfo")
        self.assertEqual([child.tag for child in episode.getroot()],
                         ["plot", "outline", "title", "season", "episode"])
        self.assertEqual(episode.findtext("plot"), "")
        self.assertEqual(episode.findtext("episode"), "2")
        self.assertEqual(episode.findtext("title"), "A & B")
        result = downloader.download(self.root, BVID, cli=self.cli)
        self.assertEqual([entry["reused"] for entry in result["files"]], [False, True])
        self.assertEqual(sum(call.args[0] == "comments" for call in self.cli.call_args_list), 1)

    def test_invalid_detail_or_page_stops_before_download(self):
        for reply in (response(requires_payment="true"), response(pay_preview=None), response(parts="0"),
                      response(bvid="BV1K1CgzvEAf"), {"ok": False}):
            cli = Mock(return_value=reply)
            with self.assertRaises(ValueError):
                downloader.download(self.root, BVID, cli=cli)
            cli.assert_called_once_with("video", BVID)
        self.assertFalse(self.folder.exists())
        with self.assertRaises(ValueError):
            downloader.download(self.root, f"https://www.bilibili.com/video/{BVID}?p=2", 1, self.cli)
        self.cli.assert_not_called()

    def test_reject_conflicting_folder(self):
        self.folder.mkdir()
        existing = self.folder / "other.mp4"
        existing.write_bytes(b"untouched")
        with self.assertRaises(ValueError):
            downloader.download(self.root, BVID, cli=self.cli)
        self.assertEqual(existing.read_bytes(), b"untouched")
        self.cli.assert_called_once_with("video", BVID)

    @patch.object(downloader, "probe", side_effect=ValueError("invalid"))
    def test_reject_invalid_media(self, probe):
        with self.assertRaises(ValueError):
            downloader.download(self.root, BVID, cli=self.cli)
        self.assertFalse(list(self.folder.glob("*.mp4")))
        self.assertFalse(list(self.root.glob(".bili-*")))

    def test_failed_download_status(self):
        cli = Mock(side_effect=[response(), dict(ok=True, data=[dict(bvid=BVID, status="failed")])])
        with self.assertRaisesRegex(ValueError, "下载"):
            downloader.download(self.root, BVID, cli=cli)
        self.assertFalse(list(self.folder.glob("*.mp4")))
