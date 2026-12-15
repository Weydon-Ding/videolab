import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import search_bilibili as search


class SearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.first = {"title": "光效", "url": "https://www.bilibili.com/video/BV1d6Tc6JE56/?p=1"}
        self.second = {"title": "光效", "bvid": "BV1n1bR6wE48"}

    def test_candidate_summary(self):
        item = dict(self.second, duration="4:19", pubdate_ts=1704038400, plays=42,
                    favorites=0, author="作者", sources=[{"keyword": term} for term in ("UE", "UE", "特效")])
        self.assertEqual(search.format_candidate(item),
                         "BV1n1bR6wE48 | 04:19 | 2024-01-01 | 播放42 | 收藏0 | 作者 | 命中2词\n光效")
        self.assertIn(" | 01:05 | ", search.format_candidate(dict(item, duration="1:5")))
        self.assertIn("播放- | 收藏-", search.format_candidate(dict(self.second, sources=[])))

    def test_sources_and_missing_ids(self):
        cache = self.root / "cache"
        cache.mkdir()
        for term in ("粒子", "特效"):
            search.save(cache / f"{term}.json", {"ok": True, "data": [self.first, {"title": term, "url": ""}]})
        result = search.collect(self.root, ["粒子", "特效", "粒子"], offline=True)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["goal"], 40)
        self.assertNotIn("skipped_no_bvid", result)
        self.assertNotIn("unidentified", result)
        video, = result["candidates"]
        self.assertEqual(video["bvid"], "BV1d6Tc6JE56")
        self.assertNotIn("number", video)
        self.assertNotIn("numbers", result)
        self.assertEqual([source["keyword"] for source in video["sources"]], ["粒子", "特效"])

    @patch.object(search.time, "sleep")
    @patch.object(search, "search")
    def test_fill_unique_and_reuse_surplus(self, fetch, sleep):
        third = {"title": "粒子", "bvid": "BV1K1CgzvEAf"}
        fetch.side_effect = [
            {"ok": True, "data": [{}, self.first]},
            {"ok": True, "data": [self.first]},
            {"ok": True, "data": [self.second, third]},
        ]
        output = search.collect(self.root, ["UE", "Unity"], limit=1)
        self.assertEqual([call.args for call in fetch.call_args_list], [("UE", 1), ("Unity", 1), ("UE", 2)])
        self.assertEqual(output["total"], 2)
        self.assertEqual(len(output["candidates"][0]["sources"]), 2)
        self.assertEqual(search.collect(self.root, ["UE", "Unity"], limit=1), output)
        expanded = search.collect(self.root, ["UE"], page=2, limit=1)
        self.assertEqual(expanded["total"], 3)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    @patch.object(search.time, "sleep")
    @patch.object(search, "search")
    def test_stop_at_empty_or_repeated_page(self, fetch, sleep):
        fetch.side_effect = [{"ok": True, "data": data} for data in ([self.first], [], [self.first])]
        output = search.collect(self.root, ["UE", "Unity"])
        self.assertEqual(output["total"], 1)
        self.assertEqual(fetch.call_count, 3)

    @patch.object(search, "search")
    def test_add_page_and_refresh(self, fetch):
        fetch.return_value = {"ok": True, "data": [self.first]}
        search.collect(self.root, ["UE"], limit=1)
        search.collect(self.root, ["UE"], limit=1)
        fetch.assert_called_once_with("UE", 1)
        fetch.return_value = {"ok": True, "data": [self.second, self.first]}
        output = search.collect(self.root, ["UE"], page=2, limit=1)
        videos = {row["bvid"]: row for row in output["candidates"]}
        self.assertEqual(set(videos), {"BV1d6Tc6JE56", "BV1n1bR6wE48"})
        self.assertEqual(videos["BV1d6Tc6JE56"]["sources"][1]["page"], 2)
        fetch.return_value = {"ok": True, "data": []}
        output = search.collect(self.root, ["UE"], refresh=True, limit=1)
        videos = {row["bvid"]: row for row in output["candidates"]}
        self.assertEqual(videos["BV1d6Tc6JE56"]["sources"], [{"keyword": "UE", "page": 2, "rank": 2}])

    @patch.object(search, "search")
    def test_failed_response_does_not_overwrite_or_continue(self, fetch):
        fetch.return_value = {"ok": True, "data": [self.first]}
        previous = search.collect(self.root, ["UE"], limit=1)
        fetch.return_value = {"ok": False, "data": []}
        with self.assertRaises(ValueError):
            search.collect(self.root, ["UE", "Unity"], refresh=True)
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(search.collect(self.root, ["UE"], offline=True, limit=1), previous)
        with self.assertRaises(ValueError):
            search.collect(self.root, ["Unity"], offline=True)
