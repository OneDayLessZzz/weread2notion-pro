"""Read-only diagnostics. Only status codes and predefined labels go to public logs."""
import os
import sys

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
    notion = NotionHelper(read_only=True)
    for label, db in (("books", notion.book_database_id), ("days", notion.day_database_id),
                      ("highlights", notion.bookmark_database_id), ("reviews", notion.review_database_id),
                      ("chapters", notion.chapter_database_id), ("reading records", notion.read_database_id)):
        if not db:
            print(f"CHECK Notion {label}: database not found")
            return False
        notion.query(database_id=db, page_size=1)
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
