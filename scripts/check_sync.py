"""Read-only diagnostics. Only status codes and predefined labels go to public logs."""
import os
import sys
import logging

from notion_client import Client
from notion_client.errors import HTTPResponseError

from notion_helper import NotionHelper
from weread_api import WeReadApi, WeReadError


def report_error(label, exc):
    if isinstance(exc, WeReadError):
        print(f"CHECK {label}: {exc}")
    else:
        status = getattr(exc, "status", None)
        print(f"CHECK {label}: {type(exc).__name__} HTTP {status if isinstance(status, int) else '-'}")


def check_notion():
    if not (os.getenv("NOTION_TOKEN") and os.getenv("NOTION_PAGE")):
        print("CHECK Notion: set NOTION_TOKEN and NOTION_PAGE")
        return False
    client = Client(auth=os.environ["NOTION_TOKEN"], log_level=logging.ERROR)
    client.users.me()
    print("CHECK Notion integration authenticated")
    page_id = NotionHelper.extract_page_id(os.environ["NOTION_PAGE"])
    try:
        page = client.pages.retrieve(page_id=page_id)
    except HTTPResponseError as exc:
        if exc.status != 404:
            raise
        try:
            client.databases.retrieve(database_id=page_id)
        except HTTPResponseError as db_error:
            if db_error.status != 404:
                raise
            print("CHECK Notion root not accessible: confirm NOTION_PAGE and page connections")
        else:
            print("CHECK NOTION_PAGE refers to a database instead of its enclosing page")
        return False
    if page.get("archived") is True or page.get("in_trash") is True:
        print("CHECK Notion root is archived")
        return False
    print("CHECK Notion root accessible")
    notion = NotionHelper(read_only=True)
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
    api = WeReadApi()
    for label, read in (("shelf", api.get_bookshelf), ("notes", api.get_notebooklist),
                        ("history", api.get_api_data)):
        read()
        print(f"CHECK WeRead {label} readable")
    return True


def main():
    passed = True
    for check in (check_notion, check_weread):
        try:
            if not check():
                passed = False
        except Exception as exc:
            report_error(check.__name__, exc)
            passed = False
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
