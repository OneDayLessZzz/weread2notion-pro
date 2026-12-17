"""Read-only connectivity check. Never log cookies, URLs, book names or notes."""
import os
import sys

from notion_helper import NotionHelper
from weread_api import WeReadApi, WEREAD_NOTEBOOKS_URL, WEREAD_HISTORY_URL, WEREAD_URL


def check_notion():
    if not (os.getenv("NOTION_TOKEN") and os.getenv("NOTION_PAGE")):
        print("CHECK Notion configuration missing")
        return False
    notion = NotionHelper(read_only=True)
    for db in (notion.book_database_id, notion.day_database_id):
        notion.query(database_id=db, page_size=1)
    print("CHECK Notion bookshelf and days readable")
    return True


def check_weread():
    if not (os.getenv("WEREAD_COOKIE") or (os.getenv("CC_ID") and os.getenv("CC_PASSWORD"))):
        print("CHECK WeRead configuration missing")
        return False
    api = WeReadApi()
    api.session.get(WEREAD_URL, timeout=20)
    ok = True
    for label, url, key in [
        ("shelf", "https://i.weread.qq.com/shelf/sync?synckey=0&teenmode=0&album=1&onlyBookid=0", "books"),
        ("notes", WEREAD_NOTEBOOKS_URL, "books"),
        ("history", WEREAD_HISTORY_URL, "readTimes"),
    ]:
        response = api.session.get(url, timeout=30, allow_redirects=False)
        try:
            data = response.json()
        except ValueError:
            data = {}
        code = data.get("errcode") if isinstance(data, dict) else None
        valid = response.ok and isinstance(data, dict) and key in data and not code
        if valid:
            print(f"CHECK WeRead {label} readable")
        else:
            print(f"CHECK WeRead {label} HTTP {response.status_code}, code {code if isinstance(code,int) else 'unknown'}")
            ok = False
    return ok


if __name__ == "__main__":
    passed = True
    for check in (check_notion, check_weread):
        try:
            if not check():
                passed = False
        except Exception as exc:
            print(f"CHECK {check.__name__} {type(exc).__name__} HTTP {getattr(exc, 'status', '-')}")
            passed = False
    sys.exit(0 if passed else 1)
