import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

from scripts import bilibili_covers as covers


class CoverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cache = self.root / "cache" / "covers"
        self.cache.mkdir(parents=True)
        self.ids = [f"BV{index:010}" for index in range(13)]
        rows = [{"bvid": key, "cover": f"https://i0.hdslb.com/bfs/archive/{key}.jpg"} for key in self.ids]
        (self.root / "candidates.json").write_text(json.dumps({"candidates": rows}), encoding="utf-8")
        for key in self.ids:
            color = "red" if key == self.ids[0] else "blue"
            Image.new("RGB", (160, 90), color).save(self.cache / f"{key}.jpg")

    @patch.object(covers.httpx, "get")
    def test_overview_and_ordered_selection(self, fetch):
        overview, = covers.generate(self.root)
        first, second = self.ids[:2]
        hd, = covers.generate(self.root, [second, first, second], offline=True)
        fetch.assert_not_called()
        with Image.open(overview) as sheet:
            self.assertGreater(sheet.getpixel((100, 100))[0], 240)
        with Image.open(hd) as sheet:
            self.assertEqual(sheet.size, (1568, 504))
            self.assertGreater(sheet.getpixel((100, 100))[2], 240)
            self.assertGreater(sheet.getpixel((900, 100))[0], 240)

    def test_hd_pagination(self):
        pages = covers.generate(self.root, self.ids, offline=True)
        self.assertEqual(len(pages), 2)
        with Image.open(pages[1]) as last:
            self.assertEqual(last.size, (784, 504))

    @patch.object(covers.httpx, "get")
    def test_missing_cache_and_unknown_selection(self, fetch):
        key = self.ids[0]
        path = self.cache / f"{key}.jpg"
        content = path.read_bytes()
        path.unlink()
        with self.assertRaisesRegex(ValueError, key):
            covers.generate(self.root, offline=True)
        with self.assertRaisesRegex(ValueError, "BV9999999999"):
            covers.generate(self.root, [key, "BV9999999999"])
        fetch.assert_not_called()
        fetch.return_value.raise_for_status.return_value.content = content
        covers.generate(self.root, [key])
        covers.generate(self.root, [key], offline=True)
        fetch.assert_called_once_with(f"https://i0.hdslb.com/bfs/archive/{key}.jpg", timeout=15)


if __name__ == "__main__":
    unittest.main()
