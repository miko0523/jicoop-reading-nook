"""每章上架日 / 讲于日：书架上只出现有证据的日期，不发明历史。"""

import sys
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))

import chapter_dates as publication  # noqa: E402


class ChapterDateTests(unittest.TestCase):
    def setUp(self):
        self._tz = publication.TIMEZONE
        publication.TIMEZONE = ZoneInfo("Asia/Shanghai")  # UTC+8，用来验跨日换算

    def tearDown(self):
        publication.TIMEZONE = self._tz

    def test_shelf_metadata_normalizes_evidence_and_preserves_unknown_slots(self):
        meta = {
            "title": "Fixture",
            "source": "writing_nook",
            "chapters": ["old", "evening", "current"],
            "chapter_told_dates": ["2026-07-19", None, "2026-12-02"],
            "chapter_publications": [
                None,
                {"published_at": "2026-10-21T17:02:00Z", "publish_key": "fixture-20261021"},
                {"published_at": "2026-12-03T14:08:29Z", "publish_key": "fixture-20261203"},
            ],
        }
        result = publication.shelf_metadata(meta, "fixture-book")
        self.assertEqual(result["slug"], "fixture-book")
        self.assertEqual(result["chapter_dates"], [None, "2026-10-22", "2026-12-03"])
        self.assertEqual(result["chapter_told_dates"], ["2026-07-19", None, "2026-12-02"])
        self.assertNotIn("slug", meta)

    def test_timezone_is_configurable(self):
        meta = {"chapters": ["one"],
                "chapter_publications": [{"published_at": "2026-10-21T17:02:00Z", "publish_key": "fixture-20261021"}]}
        publication.TIMEZONE = ZoneInfo("UTC")
        self.assertEqual(publication.chapter_dates(meta), ["2026-10-21"])
        publication.TIMEZONE = ZoneInfo("Asia/Shanghai")
        self.assertEqual(publication.chapter_dates(meta), ["2026-10-22"])
        self.assertIsNone(publication.parse_timezone(""))
        self.assertEqual(publication.parse_timezone("UTC"), ZoneInfo("UTC"))
        with self.assertRaises(ValueError):
            publication.parse_timezone("Nowhere/Nope")

    def test_every_writing_book_records_future_publications(self):
        meta = {
            "source": "writing_nook",
            "chapters": ["old"],
            "chapter_told_dates": ["2026-07-19"],
        }
        index = publication.prepare(
            meta,
            "another-book",
            "another-book-20261203",
            published_at="2026-12-03T15:00:00Z",
        )
        self.assertEqual(index, 1)
        meta["chapters"].append("new")
        self.assertEqual(publication.chapter_dates(meta), [None, "2026-12-03"])
        # 讲于日不由服务端猜：新章一律 null
        self.assertEqual(publication.chapter_told_dates(meta), ["2026-07-19", None])

    def test_imported_books_keep_unknown_dates(self):
        meta = {"source": "imported", "chapters": ["one"]}
        self.assertEqual(publication.prepare(meta, "imported", "imported-20261203"), 1)
        self.assertNotIn("chapter_publications", meta)
        self.assertEqual(publication.chapter_dates(meta), [None])
        self.assertEqual(publication.shelf_metadata(meta, "imported")["chapter_told_dates"], [None])

    def test_one_bad_book_degrades_to_null_dates_without_breaking_the_shelf(self):
        meta = {
            "source": "writing_nook",
            "chapters": ["one", "two"],
            "chapter_publications": [{"published_at": "broken"}],
        }
        result = publication.shelf_metadata(meta, "broken-book")
        self.assertEqual(result["chapter_dates"], [None, None])

    def test_unknown_evidence_kinds_are_rejected(self):
        meta = {"chapters": ["one"], "chapter_publications": [{"kind": "something-else", "at": "2026-10-21"}]}
        self.assertEqual(publication.shelf_metadata(meta, "odd")["chapter_dates"], [None])

    def test_bad_told_dates_degrade_without_hiding_valid_publication_dates(self):
        meta = {
            "source": "writing_nook",
            "chapters": ["one", "two"],
            "chapter_publications": [
                {"published_at": "2026-12-01T01:00:00Z", "publish_key": "fixture-20261201"},
                None,
            ],
            "chapter_told_dates": ["2026-02-29", None],
        }
        result = publication.shelf_metadata(meta, "bad-told-book")
        self.assertEqual(result["chapter_dates"], ["2026-12-01", None])
        self.assertEqual(result["chapter_told_dates"], [None, None])

    def test_insert_keeps_dates_with_their_original_chapter(self):
        meta = {
            "source": "writing_nook",
            "chapters": ["one", "two"],
            "chapter_told_dates": ["2026-07-19", "2026-07-23"],
            "chapter_publications": [
                None, {"published_at": "2026-07-23T01:00:00Z", "publish_key": "fixture-20260723"}],
        }
        shifted = publication.insert_meta(meta, 1)
        self.assertEqual(shifted["chapter_told_dates"], ["2026-07-19", None, "2026-07-23"])
        self.assertEqual(shifted["chapter_publications"][:2], [None, None])


if __name__ == "__main__":
    unittest.main()
