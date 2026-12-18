"""Add missing WeRead notes without deleting existing Notion content."""
from collections import defaultdict, deque

from notion_helper import NotionHelper
from weread_gateway import get_reader
from utils import (
    get_callout, get_heading, get_number, get_number_from_result, get_quote,
    get_rich_text_from_result, get_table_of_contents,
)


def known_blocks(notion, database, page_id, key):
    rows = notion.query_all_by_book(database, {"property": "书籍", "relation": {"contains": page_id}})
    result = {}
    for row in rows:
        value = (get_number_from_result(row, key) if key == "chapterUid"
                 else get_rich_text_from_result(row, key))
        if value is None or value == "":
            continue
        block_id = get_rich_text_from_result(row, "blockId")
        result[str(value)] = block_id or result.get(str(value))
    return result


def position(item):
    start = (item.get("range") or "").partition("-")[0]
    return int(start) if start.isdecimal() else 0


def collect_notes(api, notion, page_id, book_id):
    chapters = api.get_chapter_info(book_id)
    highlights = api.get_bookmark_list(book_id)
    reviews = api.get_review_list(book_id)
    by_chapter = defaultdict(list)
    reserved = set()
    for entries, db, key in (
        (highlights, notion.bookmark_database_id, "bookmarkId"),
        (reviews, notion.review_database_id, "reviewId"),
    ):
        known = known_blocks(notion, db, page_id, key)
        reserved.update(known.values())
        processed = set()
        for entry in entries:
            if not entry.get(key):
                raise ValueError("Missing note identifier")
            uid = str(entry[key])
            if uid in processed:
                continue
            processed.add(uid)
            item = dict(entry, bookId=book_id)
            if key == "reviewId":
                item.pop("bookmarkId", None)
            if uid in known:
                item["blockId"] = known[uid]
            by_chapter[int(item.get("chapterUid") or 0)].append(item)
    known = known_blocks(notion, notion.chapter_database_id, page_id, "chapterUid")
    reserved.update(known.values())
    notes = []
    for uid in sorted(by_chapter):
        if uid in chapters:
            chapter = dict(chapters[uid])
            if str(uid) in known:
                chapter["blockId"] = known[str(uid)]
            notes.append(chapter)
        notes.extend(sorted(by_chapter[uid], key=position))
    return notes, reserved


def content_to_block(content):
    if "bookmarkId" in content or "reviewId" in content:
        field = "markText" if "bookmarkId" in content else "content"
        return get_callout(content.get(field) or "", content.get("style"),
                           content.get("colorStyle"), content.get("reviewId"))
    return get_heading(content.get("level"), content.get("title") or "")


def signature(block):
    kind = block["type"]
    data = block[kind]
    parts = data.get("rich_text", [])
    text = "".join(p.get("plain_text", p.get("text", {}).get("content", "")) for p in parts)
    return kind, (data.get("icon") or {}).get("emoji"), text


def append_missing(notion, page_id, notes, reserved):
    if not any("blockId" not in note for note in notes):
        return 0
    children = notion.get_block_children(page_id)
    anchor = next((b["id"] for b in children if b["type"] == "table_of_contents"), None)
    if not anchor:
        result = notion.append_blocks(block_id=page_id, children=[get_table_of_contents()])
        anchor = result["results"][0]["id"]
    ids = {b["id"] for b in children}
    # A run can stop after adding a block but before creating its index row.
    # Reuse an unindexed, matching block once. Never edit or remove the block.
    unindexed = defaultdict(deque)
    for block in children:
        if block["id"] not in reserved and block["type"] in ("callout", "heading_1", "heading_2", "heading_3"):
            unindexed[signature(block)].append(block)
    count = 0
    for note in notes:
        if "blockId" in note:
            if note["blockId"] in ids:
                anchor = note["blockId"]
            continue
        block = content_to_block(note)
        matches = unindexed[signature(block)]
        if matches:
            result = matches.popleft()
        else:
            response = notion.append_blocks_after(block_id=page_id, children=[block], after=anchor)
            result = response["results"][0]
        anchor = result["id"]
        note["blockId"] = anchor
        if note.get("abstract") and not result.get("has_children"):
            notion.append_blocks(block_id=anchor, children=[get_quote(note["abstract"])])
        if "bookmarkId" in note:
            notion.insert_bookmark(page_id, note)
        elif "reviewId" in note:
            notion.insert_review(page_id, note)
        else:
            notion.insert_chapter(page_id, note)
        count += 1
    return count


def sync_notes(api, notion):
    books = notion.get_all_book()
    added = 0
    missing = 0
    for book in api.get_notebooklist():
        book_id = str(book["bookId"])
        if book_id not in books:
            missing += 1
            continue
        existing = books[book_id]
        sort = book.get("sort")
        if sort is not None and sort == existing["Sort"]:
            continue
        page_id = existing["pageId"]
        notes, reserved = collect_notes(api, notion, page_id, book_id)
        added += append_missing(notion, page_id, notes, reserved)
        if sort is not None:
            notion.update_book_page(page_id=page_id, properties={"Sort": get_number(sort)})
    print(f"SYNC added note and chapter rows: {added}, books missing from shelf: {missing}")
    if missing:
        raise RuntimeError("Books still missing from Notion")


if __name__ == "__main__":
    sync_notes(get_reader(), NotionHelper())
