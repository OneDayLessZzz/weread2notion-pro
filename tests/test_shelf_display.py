"""Offline checks, no credentials required."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from book import reading_activity


class ReadingActivityTest(unittest.TestCase):
    def test_shanghai_midnight_and_empty_days(self):
        # 2024-01-01 at 15:59, 16:00 and 16:01 UTC cross midnight in Shanghai.
        rows = [{"readDate": t, "readTime": s} for t, s in (
            (1704124740, 23), (1704124800, 31), (1704124860, 40), (1704211200, 0)
        )]
        self.assertEqual(reading_activity({"readDetail": {"data": rows}}, {}), (1704124860, 2))

    def test_partial_history_does_not_reduce_earlier_total_or_date(self):
        previous = {"lastReading": 1704211200, "readingDays": 18}
        partial = {"readDetail": {"data": [{"readDate": "1704124800", "readTime": 45}]}}
        self.assertEqual(reading_activity(partial, previous), (1704211200, 18))

    def test_explicit_total_and_actual_reading_time_take_precedence(self):
        info = {"totalReadDay": 6, "readUpdateTime": 1704211212, "lastReadingDate": 1704211200}
        self.assertEqual(reading_activity(info, {}), (1704211212, 6))

    def test_notebook_cursor_is_not_a_reading_time(self):
        self.assertEqual(reading_activity({"Sort": 1704211200}, {}), (None, None))

    def test_dashboard_has_no_personal_filters(self):
        raw = (ROOT / "dashboard" / "shelf.json").read_text(encoding="utf-8")
        self.assertNotIn("://", raw)
        self.assertNotRegex(raw, r"[0-9a-f]{32}|[0-9a-f]{8}-[0-9a-f]{4}-")
        dashboard = json.loads(raw)
        by_name = {view["name"]: view for view in dashboard["shelf"]}
        self.assertEqual(by_name["书架"]["sorts"][0]["property"], "最后阅读时间")
        self.assertEqual(by_name["常读"]["sorts"][0]["property"], "阅读天数")
        for name in ["按书查划线", "跨书找词"]:
            self.assertEqual(set(by_name[name]["quick_filters"]), {"书籍", "Name"})
            self.assertNotIn("filter", by_name[name])
        self.assertTrue(all(v["type"] == "list" for v in dashboard["summaries"]))
