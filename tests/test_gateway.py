import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import pendulum

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import book
from read_time import read_times
from weread_gateway import Gateway, get_reader, GATEWAY, VERSION, ZONE
from weread_api import WeReadError


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.api = Gateway("dummy")
        self.addCleanup(self.api.session.close)

    def test_key_has_priority_and_no_cookie_or_redirect(self):
        with patch.dict(os.environ, {"WEREAD_API_KEY": " dummy "}, clear=True), \
                patch("weread_gateway.WeReadApi") as legacy:
            api = get_reader()
            self.addCleanup(api.session.close)
            legacy.assert_not_called()
            self.assertEqual(api.session.headers["Authorization"], "Bearer dummy")
            api.session.post = Mock()
            response = api.session.post.return_value
            response.status_code = 200
            response.json.return_value = {"updated": []}
            self.assertEqual(api.get_bookmark_list("42"), [])
            args, kwargs = api.session.post.call_args
            self.assertEqual(args, (GATEWAY,))
            self.assertIs(kwargs["allow_redirects"], False)
            self.assertEqual(kwargs["json"], {"api_name": "/book/bookmarklist",
                                               "skill_version": VERSION, "bookId": "42"})
            response.json.return_value = {"errcode": -2010, "errmsg": "secret"}
            with self.assertRaises(WeReadError) as caught:
                api.get_bookshelf()
            self.assertNotIn("secret", str(caught.exception))
            legacy.assert_not_called()
            os.environ["WEREAD_API_KEY"] = ""
            self.assertIs(get_reader(), legacy.return_value)

    def test_paged_notes_and_reviews(self):
        self.api.request = Mock(side_effect=[
            {"books": [{"bookId": "b", "sort": 2}], "hasMore": 1},
            {"books": [{"bookId": "b", "sort": 2}, {"bookId": "a", "sort": 1}]},
            {"reviews": [{"review": {"reviewId": "1"}}], "hasMore": 1, "synckey": 4},
            {"reviews": [{"review": {"reviewId": "1"}}, {"review": {"reviewId": "2", "chapterUid": 8}}]},
        ])
        self.assertEqual([n["bookId"] for n in self.api.get_notebooklist()], ["a", "b"])
        self.assertEqual(self.api.request.call_args.kwargs["lastSort"], 2)
        self.assertEqual([r["chapterUid"] for r in self.api.get_review_list("a")], [1000000, 8])
        self.assertEqual(self.api.request.call_args.kwargs, {"bookid": "a", "synckey": 4, "count": 100})

    def test_nonadvancing_cursor_stops(self):
        self.api.request = Mock(return_value={"books": [{"bookId": "a", "sort": 1}], "hasMore": 1})
        with self.assertRaises(WeReadError):
            self.api.get_notebooklist()
        self.api.request = Mock(return_value={"reviews": [], "hasMore": 1, "synckey": 0})
        with self.assertRaises(WeReadError):
            self.api.get_review_list("a")

    def test_history_never_treats_monthly_totals_as_days(self):
        today = pendulum.datetime(2026, 1, 6, tz=ZONE)
        prev = today.subtract(years=1)
        def key(date):
            return str(date.int_timestamp)
        self.api.request = Mock(side_effect=[
            {"readTimes": {key(prev.start_of("year")): 3600, key(today.start_of("year")): 240}},
            {"dailyReadTimes": {key(prev): 300}, "readTimes": {key(prev.start_of("year")): 3600}},
            {"readTimes": {key(today.start_of("year")): 240}},
            {"readTimes": {key(today): 180, key(today.subtract(days=1)): 60}},
        ])
        with patch("weread_gateway.pendulum.now", return_value=today), patch.dict(os.environ, {}, clear=True):
            self.assertEqual(read_times(self.api),
                             {prev.int_timestamp: 300, today.int_timestamp: 180,
                              today.subtract(days=1).int_timestamp: 60})
        self.assertEqual([c.kwargs["mode"] for c in self.api.request.call_args_list],
                         ["overall", "annually", "annually", "monthly"])

    def test_missing_history_is_not_zero(self):
        self.api.request = Mock(return_value={"totalReadTime": 7200})
        with self.assertRaises(WeReadError):
            list(self.api.daily_times(2025, pendulum.datetime(2025, 1, 6, tz=ZONE)))

    def test_gateway_shelf_incremental_without_progress_table(self):
        self.api.request = Mock(side_effect=[
            {"books": [{"bookId": "b", "readUpdateTime": 3, "finishReading": 1}]},
            {"readDetail": {"totalReadingTime": 300}},
        ])
        shelf = self.api.get_bookshelf()
        old = {"b": {"lastReading": 1, "status": "在读", "cover": "url", "category": "keep"}}
        self.assertEqual(book.pending_books(shelf, [], old, {}), ["b"])
        info = self.api.get_read_info("b")
        self.assertEqual((info["markedStatus"], info["readingTime"]), (4, 300))
        old["b"].update(lastReading=3, status="已读", myRating="good")
        self.assertEqual(book.pending_books(shelf, [], old, {}), [])
        self.assertEqual(book.pending_books(shelf, [{"bookId": 2}], old, {}), ["2"])

    def test_missing_progress_does_not_erase_existing_fields(self):
        api, notion = Mock(), Mock()
        api.get_bookinfo.return_value = {"title": "title"}
        api.get_read_info.return_value = {}
        old = {"b": {"pageId": "page", "myRating": "good", "Sort": 99,
                     "status": "已读", "readingTime": 800}}
        with patch.multiple(book, create=True, notion_helper=notion, weread_api=api,
                            archive_dict={}, notion_books=old), redirect_stdout(io.StringIO()):
            book.insert_book_to_notion(["b"], 0, "b")
        props = notion.update_page.call_args.kwargs["properties"]
        self.assertFalse({"阅读进度", "阅读状态", "阅读时长", "我的评分", "Sort"} & props.keys())


if __name__ == "__main__":
    unittest.main()
