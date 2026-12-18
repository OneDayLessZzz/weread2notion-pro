"""Read-only diagnostics. Only status codes and predefined labels go to public logs."""
import os
import sys
import logging

from notion_client import Client
from notion_client.errors import HTTPResponseError

from notion_helper import NotionHelper
from weread_api import WeReadError
from weread_gateway import Gateway, get_reader
from read_time import read_times


def report_error(label, exc):
    if isinstance(exc, WeReadError):
        print(f"CHECK {label}: {exc}")
    else:
        status = getattr(exc, "status", None)
        print(f"CHECK {label}: {type(exc).__name__} HTTP {status if isinstance(status, int) else '-'}")


def find_bookshelf(client):
    """Report only whether an accessible, matching WeRead template exists."""
    title = os.getenv("BOOK_DATABASE_NAME") or "书架"
    # Check schema only. A renamed shelf may not occur in title search.
    params = {"filter": {"property": "object", "value": "database"}}
    visible = candidate = False
    matches = []
    while True:
        page = client.search(**params)
        for db in page["results"]:
            visible = True
            props = set(db.get("properties", {}))
            if "BookId" in props or "".join(t.get("plain_text", "") for t in db.get("title", [])) == title:
                candidate = True
            if {"BookId", "Sort", "读书笔记", "划线", "日", "阅读时长"} <= props:
                matches.append(db)
        if not page.get("has_more"):
            break
        params["start_cursor"] = page["next_cursor"]
    if not matches:
        if not visible:
            print("CHECK No databases visible to this connection")
        elif candidate:
            print("CHECK Possible bookshelf found, but required fields or relations are missing")
        else:
            print("CHECK No matching bookshelf schema found")
    elif len(matches) > 1:
        print("CHECK Multiple matching bookshelves. Set NOTION_PAGE to the intended parent.")
    else:
        print("CHECK Matching bookshelf found. Check the parent page URL.")
        if "".join(t.get("plain_text", "") for t in matches[0].get("title", [])) != title:
            print("CHECK Matching bookshelf has a different title")
        parent = matches[0].get("parent", {}).get("page_id")
        if parent:
            client.pages.retrieve(page_id=parent)
            print("CHECK Matching bookshelf parent accessible")


def check_alias(value):
    # Some bots have a suffix or a space. Do not record the returned name.
    label = "".join(c for c in value.casefold() if c.isalnum())
    latin, chinese = "weread" in label, "微信读书" in label
    if latin != chinese:
        print("CHECK English project alias present" if latin else "CHECK Chinese project alias present")
    elif not label:
        print("CHECK Connection name unavailable")
    else:
        print("CHECK Neither project alias uniquely identified")


def check_notion():
    if not (os.getenv("NOTION_TOKEN") and os.getenv("NOTION_PAGE")):
        print("CHECK Notion: set NOTION_TOKEN and NOTION_PAGE")
        return False
    client = Client(auth=os.environ["NOTION_TOKEN"], log_level=logging.ERROR)
    user = client.users.me()
    print("CHECK Notion integration authenticated")
    # Report only fixed, generic project alias categories. Never log API values.
    alias = (user.get("name") or "").strip().casefold() if isinstance(user.get("name"), str) else ""
    if alias == "weread":
        print("CHECK Project connection matches English alias")
    elif alias == "微信读书":
        print("CHECK Project connection matches Chinese alias")
    else:
        check_alias(alias)
    page_id = NotionHelper.extract_page_id(os.environ["NOTION_PAGE"])
    try:
        page = client.pages.retrieve(page_id=page_id)
    except HTTPResponseError as exc:
        if exc.status != 404:
            raise
        if not alias:
            check_alias(str(exc))
        try:
            client.databases.retrieve(database_id=page_id)
        except HTTPResponseError as db_error:
            if db_error.status != 404:
                raise
            print("CHECK Notion root not accessible: confirm NOTION_PAGE and page connections")
            find_bookshelf(client)
        else:
            print("CHECK NOTION_PAGE refers to a database instead of its enclosing page")
        return False
    if page.get("archived") is True or page.get("in_trash") is True:
        print("CHECK Notion root is archived")
        return False
    print("CHECK Notion root accessible")
    notion = NotionHelper(read_only=True)
    if len(notion.heatmaps) == 1:
        print("CHECK One WeRead heatmap located")
    elif not notion.heatmaps:
        print("CHECK No recognized WeRead heatmap on this page")
    else:
        print("CHECK Multiple WeRead heatmaps on this page")
    for label, db in (("books", notion.book_database_id), ("days", notion.day_database_id),
                      ("highlights", notion.bookmark_database_id), ("reviews", notion.review_database_id),
                      ("chapters", notion.chapter_database_id), ("reading records", notion.read_database_id)):
        if not db:
            print(f"CHECK Notion {label}: database not found")
            return False
        try:
            notion.query(database_id=db, page_size=1)
        except HTTPResponseError as exc:
            report_error(f"Notion {label}", exc)
            return False
        print(f"CHECK Notion {label} readable")
    return True


def check_weread():
    api = get_reader()
    print("CHECK WeRead official API" if isinstance(api, Gateway) else "CHECK WeRead cookie login")
    api.get_bookshelf()
    print("CHECK WeRead shelf readable")
    notebooks = api.get_notebooklist()
    print("CHECK WeRead notebooks readable")
    read_times(api)
    print("CHECK WeRead history readable")
    if notebooks:
        book_id = str(notebooks[-1]["bookId"])
        api.get_bookinfo(book_id)
        api.get_read_info(book_id)
        api.get_chapter_info(book_id)
        api.get_bookmark_list(book_id)
        api.get_review_list(book_id)
        print("CHECK WeRead book, chapters, highlights and reviews readable")
    return True


def check_coverage():
    from read_time import day_title, day_from_timestamp
    from utils import get_property_value
    api = get_reader()
    notion = NotionHelper(read_only=True)
    notion.client._interval = 0.85
    shelf = api.get_bookshelf()
    notebooks = api.get_notebooklist()
    target = {str(book["bookId"]) for book in shelf["books"] + notebooks if book.get("bookId")}
    books = notion.get_all_book()
    missing = len(target - set(books))
    pending = sum(1 for n in notebooks if str(n["bookId"]) not in books
                  or n.get("sort") != books[str(n["bookId"])].get("Sort"))
    print(f"CHECK Shelf missing: {missing}, notebooks pending: {pending}")
    times = read_times(api)
    days = {}
    for row in notion.query_all(notion.day_database_id):
        props = row["properties"]
        name = get_property_value(props.get("标题"))
        if name:
            days.setdefault(name, props.get("时长", {}).get("number"))
    unmatched = sum(1 for ts, seconds in times.items()
                    if days.get(day_title(day_from_timestamp(ts))) != seconds)
    print(f"CHECK Reading days pending: {unmatched}")
    # A notebook checkpoint only advances once all its rows have been written.
    # Compare note IDs in the first unfinished book, or the latest book when done.
    backlog = [n for n in notebooks if str(n["bookId"]) in books
               and n.get("sort") != books[str(n["bookId"])].get("Sort")]
    if backlog:
        volume = sum((n.get("noteCount") or 0) + (n.get("reviewCount") or 0) for n in backlog)
        print(f"CHECK Source highlights and reviews across pending notebooks: {volume}")
    if notebooks and not missing:
        from weread import collect_notes
        sample = backlog[0] if backlog else notebooks[-1]
        key = str(sample["bookId"])
        notes, _ = collect_notes(api, notion, books[key]["pageId"], key)
        outstanding = sum("blockId" not in note for note in notes)
        print(f"CHECK Rows unmatched in sampled notebook: {outstanding}")
    return True


def main():
    passed = True
    for check in (check_notion, check_coverage):
        try:
            if not check():
                passed = False
        except Exception as exc:
            report_error(check.__name__, exc)
            passed = False
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
