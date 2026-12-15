import unittest
import xml.etree.ElementTree as ET

from scripts.bilibili_nfo import render, uppers


class NfoTests(unittest.TestCase):
    def test_movie_and_tvshow(self):
        fields = dict(bvid="BV1nWcSeeEkV", title="A & B", description="教程 ]]> & <示例>",
                      fav_time=1704038400, pubdate_ts=1672502400, tags=["光效", "A&B"],
                      staff=[dict(mid=123, name="甲", title="制作", face="abc"), dict(mid=2, name="乙")])
        for kind in ("movie", "tvshow"):
            document = render(kind, fields)
            self.assertTrue(document.startswith('<?xml version="1.0" encoding="utf-8" standalone="yes"?>'))
            self.assertIn("<plot><![CDATA[原始视频：", document)
            root = ET.fromstring(document)
            self.assertEqual(root.tag, kind)
            self.assertEqual([node.tag for node in root],
                             ["plot", "outline", "title", "actor", "actor", "year", "genre", "genre",
                              "uniqueid", "premiered"])
            self.assertTrue(root.findtext("plot").endswith("<br/><br/>教程 ]]> & <示例>"))
            self.assertEqual(root.findtext("actor/role"), "甲「制作」")
            self.assertEqual(root.findtext("actor/thumb"), "abc")
            self.assertEqual(root.findtext("year"), "2024")
            self.assertEqual(root.find("uniqueid").get("type"), "bilibili")
            self.assertEqual([tag.text for tag in root.findall("genre")], fields["tags"])
        person = ET.fromstring(render("person", dict(fields, mid="123")))
        self.assertEqual(person.findtext("dateadded"), "2023-01-01 00:00:00")

    def test_missing_optional_metadata(self):
        root = ET.fromstring(render("movie", dict(bvid="BV1nWcSeeEkV", title="演示", category="游戏")))
        self.assertIsNone(root.find("genre"))
        self.assertIsNone(root.find("actor"))
        self.assertEqual(root.findtext("premiered"), "")

    def test_invalid_mid(self):
        with self.assertRaises(ValueError):
            list(uppers(dict(mid="../123")))
