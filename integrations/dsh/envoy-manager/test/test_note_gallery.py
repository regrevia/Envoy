"""Tests for Douyin image-post (note) URL parsing and page-HTML extraction.

Run with: python -m unittest test/test_note_gallery.py
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "douyin"))
import digest  # noqa: E402


NOTE_HTML = """<html><head><title>测试标题 - 抖音</title>
<meta name="description" content="第一行标题 #tag - 某个作者于20261206发布在抖音，已经收获了1个喜欢" />
</head><body>
<div data-e2e="note-detail">
  <div class="abc dySwiperSlide"><img src="https://p3.douyinpic.com/a~tplv-dy-aweme-images:q75.webp?biz_tag=aweme_images&amp;x=1"></div>
  <div class="abc dySwiperSlide"><img src="https://p3.douyinpic.com/a~tplv-dy-aweme-images:q75.webp?biz_tag=aweme_images&amp;x=1"></div>
  <div class="abc dySwiperSlide"><img src="https://p3.douyinpic.com/b~tplv-dy-water-v2:q75.webp?biz_tag=aweme_images"></div>
  <div class="abc dySwiperSlide"><img src="https://p3.douyinpic.com/c~tplv-dy-aweme-images:q75.webp?biz_tag=aweme_images"></div>
</div>
</body></html>"""


class NoteUrlTest(unittest.TestCase):
    def test_parse_url_kinds(self):
        self.assertEqual(
            digest.parse_douyin_url("https://www.douyin.com/note/7716037063917680744"),
            ("note", "7716037063917680744"),
        )
        self.assertEqual(
            digest.parse_douyin_url("https://www.douyin.com/video/7716037063917680744"),
            ("video", "7716037063917680744"),
        )
        self.assertEqual(
            digest.parse_douyin_url("https://www.douyin.com/user/abc?modal_id=456"),
            ("video", "456"),
        )
        self.assertEqual(digest.parse_douyin_url("https://v.douyin.com/abc/"), (None, None))


class NoteHtmlTest(unittest.TestCase):
    def test_parse_gallery_dedup_and_count(self):
        info = digest.parse_note_page(NOTE_HTML)
        self.assertEqual(info["title"], "测试标题")
        self.assertEqual(info["author"], "某个作者")
        self.assertEqual(info["desc"], "第一行标题 #tag")
        # the duplicate clean URL is collapsed; the watermarked image is dropped
        # from downloads but its slide still counts (one empty-identity slide)
        self.assertEqual(len(info["images"]), 2)
        self.assertEqual(info["total_count"], 3)
        self.assertTrue(all("tplv-dy-water-v2" not in u for u in info["images"]))
        self.assertTrue(all("tplv-dy-aweme-images" in u for u in info["images"]))

    def test_unrelated_targets_are_excluded(self):
        for url in ("https://example.org/note/12", "https://www.douyin.com/note/12more",
                    "https://www.douyin.com/?next=/note/12"):
            self.assertEqual(digest.parse_douyin_url(url), (None, None))
        self.assertEqual(digest.parse_note_page(NOTE_HTML.replace("p3.douyinpic.com", "example.org"))["images"], [])
        self.assertEqual(digest.parse_note_page(NOTE_HTML.replace("dySwiperSlide", "other"))["images"], [])

    def test_parse_empty_page(self):
        info = digest.parse_note_page("")
        self.assertEqual(info["images"], [])
        self.assertIsNone(info["total_count"])


if __name__ == "__main__":
    unittest.main()
