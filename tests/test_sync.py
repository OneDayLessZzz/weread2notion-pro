import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pendulum
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import book
import check_sync
import read_time
import weread
from notion_helper import NotionHelper
from weread_api import WeReadApi, WeReadError, parse_cookies


def rich(text):
    return {"rich_text": [{"plain_text": text}]}


def note_row(uid, block):
    return {"properties": {"bookmarkId": rich(uid), "blockId": rich(block)}}


class SyncTests(unittest.TestCase):
    def test_cookie_is_scoped_preserves_equals(self):
        session = requests.Session()
        session.cookies = parse_cookies("Cookie: demo=abc==; value=xyz")
        def headers(host):
            return session.prepare_request(requests.Request("GET", "https://" + host)).headers
        self.assertIn("demo=abc==", headers("i.weread.qq.com")["Cookie"])
        self.assertNotIn("Cookie", headers("example.org"))

    def test_expired_auth_does_not_log_the_response(self):
        api = WeReadApi.__new__(WeReadApi)
        api.session = Mock()
        response = api.session.request.return_value
        response.status_code = 200
        response.json.return_value = {"errcode": -2012, "message": "private"}
        with self.assertRaisesRegex(WeReadError, "expired") as caught:
            api.get_notebooklist()
        self.assertNotIn("private", str(caught.exception))

    def test_incomplete_response_is_not_an_empty_library(self):
        api = WeReadApi.__new__(WeReadApi)
        api.request = Mock(return_value={})
        with self.assertRaises(WeReadError):
            api.get_bookmark_list("b")
        with self.assertRaises(WeReadError):
            api.get_api_data()

    def test_readonly_check_has_no_schema_writes(self):
        client = Mock()
        client.blocks.children.list.return_value = {"results": [
            {"type": "child_database", "child_database": {"title": "书架"}, "id": "shelf"}
        ], "has_more": False}
        client.databases.retrieve.return_value = {"properties": {
            key: {"relation": {"database_id": key}}
            for key in ("读书笔记", "划线", "日", "周", "月", "年", "分类", "作者", "章节", "阅读记录")
        }}
        with patch("notion_helper.Client", return_value=client), patch("check_sync.Client", return_value=client), patch.dict(os.environ, {
            "NOTION_PAGE": "a"*32, "NOTION_TOKEN": "dummy",
        }, clear=True), redirect_stdout(io.StringIO()):
            self.assertTrue(check_sync.check_notion())
        client.databases.update.assert_not_called()
        client.databases.create.assert_not_called()
        self.assertEqual(client.databases.query.call_count, 6)

    def test_partial_source_preserves_old_rows_and_blocks(self):
        api = Mock()
        api.get_chapter_info.return_value = {}
        api.get_bookmark_list.return_value = [{"bookmarkId": "b2"}, {"bookmarkId": "b2"}]
        api.get_review_list.return_value = []
        notion = Mock()
        notion.query_all_by_book.side_effect = [[note_row("b1", "old"), note_row("b2", "known")], [], []]
        notes, reserved = weread.collect_notes(api, notion, "page", "book")
        self.assertEqual(len(notes), 1)
        self.assertIn("old", reserved)
        self.assertEqual(weread.append_missing(notion, "page", notes, reserved), 0)
        notion.delete_block.assert_not_called()
        notion.append_blocks.assert_not_called()

    def test_unindexed_block_recovered_after_interruption(self):
        item = {"bookmarkId": "b3", "markText": "long text" * 400}
        notion = Mock()
        orphan = dict(weread.content_to_block(item), id="orphan")
        self.assertEqual(weread.signature(orphan)[-1], item["markText"])
        notion.get_block_children.return_value = [{"type": "table_of_contents", "id": "toc"}, orphan]
        self.assertEqual(weread.append_missing(notion, "page", [item], set()), 1)
        self.assertEqual(item["blockId"], "orphan")
        notion.append_blocks_after.assert_not_called()
        notion.insert_bookmark.assert_called_once()
        self.assertEqual(weread.append_missing(notion, "page", [item], set()), 0)

    def test_chapter_review_and_highlight_in_order(self):
        api = Mock()
        api.get_chapter_info.return_value = {1: {"chapterUid": 1, "title": "one"}}
        api.get_bookmark_list.return_value = [{"chapterUid": 1, "range": "9-12", "bookmarkId": "h"}]
        api.get_review_list.return_value = [{"chapterUid": 1, "reviewId": "r", "range": "4-8"}]
        notion = Mock()
        notion.query_all_by_book.return_value = []
        notes, reserved = weread.collect_notes(api, notion, "page", "book")
        self.assertEqual(notes[1]["reviewId"], "r")
        notion.get_block_children.return_value = [{"type": "table_of_contents", "id": "toc"}]
        notion.append_blocks_after.side_effect = [{"results": [{"id": k}]} for k in ["chapter", "r", "h"]]
        self.assertEqual(weread.append_missing(notion, "page", notes, reserved), 3)
        self.assertEqual([call.kwargs["after"] for call in notion.append_blocks_after.call_args_list],
                         ["toc", "chapter", "r"])
        notion.insert_chapter.assert_called_once()
        notion.insert_bookmark.assert_called_once()
        notion.insert_review.assert_called_once()

    def test_shanghai_day_matches_legacy_timestamp_and_preserves_other_fields(self):
        day = pendulum.datetime(2025, 8, 3, tz="Asia/Shanghai")
        notion = Mock()
        notion.query_all.return_value = [{"id": "old", "properties": {
            "标题": {"type": "title", "title": [{"plain_text": "2025年08月03日"}]},
            "时间戳": {"number": day.int_timestamp-28800}, "时长": {"number": 120},
        }}]
        with redirect_stdout(io.StringIO()):
            read_time.sync_times(notion, {day.int_timestamp: 120})
        notion.update_book_page.assert_called_once_with(
            page_id="old", properties={"时间戳": {"number": day.int_timestamp}})
        notion.create_page.assert_not_called()
        for date in (day, datetime(2025, 8, 3, 11)):
            NotionHelper.get_day_relation_id(notion, date)
            self.assertEqual(notion.get_relation_id.call_args.args[-1]["时间戳"]["number"], day.int_timestamp)

    def test_durations_save_only_minutes_for_configured_year(self):
        now = pendulum.datetime(2025, 1, 1, tz="Asia/Shanghai")
        times = {now.int_timestamp: 120, now.subtract(days=1).int_timestamp: 300}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "heatmap.json")
            read_time.save_heatmap_data(times, path, 2025)
            self.assertEqual(json.loads(path.read_text()), {"2025-01-01": 2})

    def test_chart_ready_even_if_notion_unavailable(self):
        with tempfile.TemporaryDirectory() as temp:
            path, output = Path(temp, "data.json"), Path(temp, "step-output")
            day = pendulum.datetime(2026, 2, 5, tz="Asia/Shanghai")
            with patch.dict(os.environ, {"YEAR": "2026", "GITHUB_OUTPUT": str(output),
                                         "HEATMAP_DATA": str(path)}), patch("read_time.get_reader") as api, \
                    patch("read_time.NotionHelper", side_effect=PermissionError):
                api.return_value.get_api_data.return_value = {"readTimes": {str(day.int_timestamp): 120}}
                with self.assertRaises(PermissionError):
                    read_time.sync_history()
                self.assertEqual(output.read_text(), "chart_ready=true\n")
                self.assertEqual(json.loads(path.read_text()), {"2026-02-05": 2})

    def test_missing_heatmap_year_does_not_block_notion(self):
        with tempfile.TemporaryDirectory() as temp:
            path, output = Path(temp, "data.json"), Path(temp, "step-output")
            day = pendulum.datetime(2026, 2, 5, tz="Asia/Shanghai")
            with patch.dict(os.environ, {"YEAR": "2025", "GITHUB_OUTPUT": str(output),
                                         "HEATMAP_DATA": str(path)}), patch("read_time.get_reader") as api, \
                    patch("read_time.NotionHelper") as helper, patch("read_time.sync_times") as sync:
                api.return_value.get_api_data.return_value = {"readTimes": {str(day.int_timestamp): 120}}
                with self.assertRaises(ValueError):
                    read_time.sync_history()
                sync.assert_called_once_with(helper.return_value, {day.int_timestamp: 120})
                self.assertFalse(output.exists())
                self.assertFalse(path.exists())

    def test_ambiguous_append_does_not_retry(self):
        notion = Mock()
        notion.client.blocks.children.append.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            NotionHelper.append_blocks_after(notion, "book", [], "after")
        notion.client.blocks.children.append.assert_called_once()

    def test_book_without_cover_or_author_and_private_title(self):
        api, notion = Mock(), Mock()
        api.get_bookinfo.return_value = {"title": "PRIVATE", "cover": None}
        api.get_read_info.return_value = {"readingTime": 360}
        with patch.multiple(book, create=True, notion_helper=notion, weread_api=api,
                            archive_dict={}, notion_books={}), redirect_stdout(io.StringIO()) as log:
            book.insert_book_to_notion(["abc"], 0, "abc")
        self.assertNotIn("PRIVATE", log.getvalue())
        props = notion.create_book_page.call_args.kwargs["properties"]
        self.assertEqual(props["BookId"]["rich_text"][0]["text"]["content"], "abc")
        self.assertEqual(props["阅读时长"]["number"], 360)

    def test_paginated_children(self):
        notion = Mock()
        notion.client.blocks.children.list.side_effect = [
            {"has_more": True, "next_cursor": "second", "results": [1]},
            {"has_more": False, "results": [2]},
        ]
        self.assertEqual(NotionHelper.get_block_children(notion, "id"), [1, 2])


if __name__ == "__main__":
    unittest.main()
