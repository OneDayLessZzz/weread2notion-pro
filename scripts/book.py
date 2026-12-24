import pendulum
import requests
from notion_helper import NotionHelper

from weread_gateway import get_reader
import utils
from config import book_properties_type_dict, tz
from retrying import retry

TAG_ICON_URL = "https://www.notion.so/icons/tag_gray.svg"
USER_ICON_URL = "https://www.notion.so/icons/user-circle-filled_gray.svg"
BOOK_ICON_URL = "https://www.notion.so/icons/book_gray.svg"

rating = {"poor": "⭐️", "fair": "⭐️⭐️⭐️", "good": "⭐️⭐️⭐️⭐️⭐️"}


@retry(stop_max_attempt_number=3, wait_fixed=5000)
def get_douban_url(isbn):
    params = {"query": isbn, "page": "1", "category": "book"}
    try:
        r = requests.get("https://neodb.social/api/catalog/search", params=params, timeout=8)
        r.raise_for_status()
        books = r.json().get("data")
    except (requests.RequestException, ValueError):
        return None
    if books is None or len(books) == 0:
        return None
    results = list(filter(lambda x: x.get("isbn") == isbn, books))
    if len(results) == 0:
        return None
    result = results[0]
    urls = list(
        filter(
            lambda x: x.get("url").startswith("https://book.douban.com"),
            result.get("external_resources", []),
        )
    )
    if len(urls) == 0:
        return None
    return urls[0].get("url")


def reading_activity(book, previous):
    """Keep reading dates distinct from the notebook sync cursor.

    When the API omits the lifetime day count, distinct positive days
    are a lower bound. A partial history must not reduce an existing count.
    """
    days = set()
    latest = max(book.get("lastReadingDate") or 0, book.get("readUpdateTime") or 0,
                 previous.get("lastReading") or 0)
    for row in (book.get("readDetail") or {}).get("data") or ():
        if not row.get("readDate") or float(row.get("readTime") or 0) <= 0:
            continue
        stamp = int(row["readDate"])
        latest = max(latest, stamp)
        days.add(pendulum.from_timestamp(stamp, tz=tz).date())
    count = book.get("totalReadDay")
    if count is None and days:
        count = max(len(days), previous.get("readingDays") or 0)
    return latest or None, count


def insert_book_to_notion(books, index, bookId):
    """插入Book到Notion"""
    book = {"bookId": bookId}
    if bookId in archive_dict:
        book["书架分类"] = archive_dict.get(bookId)
    if bookId in notion_books:
        book.update(notion_books.get(bookId))
    bookInfo = weread_api.get_bookinfo(bookId)
    if bookInfo != None:
        book.update(bookInfo)
    readInfo = weread_api.get_read_info(bookId)
    # 研究了下这个状态不知道什么情况有的虽然读了状态还是1 markedStatus = 1 想读 4 读完 其他为在读
    readInfo.update(readInfo.get("readDetail") or {})
    readInfo.update(readInfo.get("bookInfo") or {})
    book.update(readInfo)
    # The gateway can omit progress and duration. Preserve Notion values in that case.
    progress = book.get("readingProgress")
    duration = readInfo.get("readingTime")
    if book.get("markedStatus") == 4:
        book["阅读进度"] = 1
        book["阅读状态"] = "已读"
    else:
        if progress is not None:
            book["阅读进度"] = progress / 100
        if (duration or 0) >= 60 or (progress or 0) > 0:
            if book.get("status") != "已读":
                book["阅读状态"] = "在读"
        elif bookId not in notion_books:
            book["阅读状态"] = "想读"
    book["阅读时长"] = duration
    book.pop("Sort", None)  # Only advance the notes cursor after the notes have been saved.
    book["最后阅读时间"], book["阅读天数"] = reading_activity(book, notion_books.get(bookId, {}))
    book["评分"] = book.get("newRating")
    if book.get("newRatingDetail") and book.get("newRatingDetail").get("myRating"):
        book["我的评分"] = rating.get(book.get("newRatingDetail").get("myRating"))
    elif book.get("阅读状态") == "已读" and not book.get("myRating"):
        book["我的评分"] = "未评分"
    date = None
    if book.get("finishedDate"):
        date = book.get("finishedDate")
    elif book.get("lastReadingDate"):
        date = book.get("lastReadingDate")
    elif book.get("readingBookDate"):
        date = book.get("readingBookDate")
    book["时间"] = date
    book["开始阅读时间"] = book.get("beginReadingDate")
    cover = book.get("cover")
    if isinstance(cover, dict):
        cover = (cover.get("external") or {}).get("url")
    if not isinstance(cover, str) or not cover.startswith(("https://", "http://")):
        cover = BOOK_ICON_URL
    cover = cover.replace("/s_", "/t7_")
    if bookId not in notion_books:
        isbn = book.get("isbn")
        if isbn and isbn.strip():
            douban_url = get_douban_url(isbn)
            if douban_url:
                book["豆瓣链接"] = douban_url
        book["书名"] = book.get("title")
        book["BookId"] = str(bookId)
        book["ISBN"] = book.get("isbn")
        book["链接"] = utils.get_weread_url(bookId)
        book["简介"] = book.get("intro")
        book["作者"] = [
            notion_helper.get_relation_id(
                x, notion_helper.author_database_id, USER_ICON_URL
            )
            for x in (book.get("author") or "").split()
        ]
        if book.get("categories"):
            book["分类"] = [
                notion_helper.get_relation_id(
                    x.get("title"), notion_helper.category_database_id, TAG_ICON_URL
                )
                for x in book.get("categories")
            ]
    properties = utils.get_properties(book, book_properties_type_dict)
    if book.get("时间"):
        notion_helper.get_date_relation(
            properties,
            pendulum.from_timestamp(book.get("时间"), tz="Asia/Shanghai"),
        )

    print(f"SYNC book {index+1}/{len(books)}")
    parent = {"database_id": notion_helper.book_database_id, "type": "database_id"}
    result = None
    if bookId in notion_books:
        result = notion_helper.update_page(
            page_id=notion_books.get(bookId).get("pageId"),
            properties=properties,
            cover=utils.get_icon(cover),
        )
    else:
        result = notion_helper.create_book_page(
            parent=parent,
            properties=properties,
            icon=utils.get_icon(cover),
        )
    page_id = result.get("id")
    if book.get("readDetail") and book.get("readDetail").get("data"):
        data = book.get("readDetail").get("data")
        data = {int(item["readDate"]): item["readTime"] for item in data}
        insert_read_data(page_id, data)


def insert_read_data(page_id, readTimes):
    readTimes = dict(sorted(readTimes.items()))
    filter = {"property": "书架", "relation": {"contains": page_id}}
    results = notion_helper.query_all_by_book(notion_helper.read_database_id, filter)
    for result in results:
        timestamp = result.get("properties").get("时间戳").get("number")
        duration = result.get("properties").get("时长").get("number")
        id = result.get("id")
        if timestamp in readTimes:
            value = readTimes.pop(timestamp)
            if value != duration:
                insert_to_notion(
                    page_id=id,
                    timestamp=timestamp,
                    duration=value,
                    book_database_id=page_id,
                )
    for key, value in readTimes.items():
        insert_to_notion(None, int(key), value, page_id)


def insert_to_notion(page_id, timestamp, duration, book_database_id):
    parent = {"database_id": notion_helper.read_database_id, "type": "database_id"}
    properties = {
        "标题": utils.get_title(
            pendulum.from_timestamp(timestamp, tz=tz).to_date_string()
        ),
        "日期": utils.get_date(
            start=pendulum.from_timestamp(timestamp, tz=tz).format(
                "YYYY-MM-DD HH:mm:ss"
            )
        ),
        "时长": utils.get_number(duration),
        "时间戳": utils.get_number(timestamp),
        "书架": utils.get_relation([book_database_id]),
    }
    if page_id != None:
        notion_helper.update_book_page(page_id=page_id, properties=properties)
    else:
        notion_helper.create_page(
            parent=parent,
            icon=utils.get_icon("https://www.notion.so/icons/target_red.svg"),
            properties=properties,
        )


def pending_books(shelf, notebooks, existing, archives):
    entries = {str(b["bookId"]): b for b in shelf["books"] if b.get("bookId")}
    progress = {str(b["bookId"]): b for b in shelf.get("bookProgress") or []}
    identifiers = set(entries) | {str(n["bookId"]) for n in notebooks if n.get("bookId")}
    pending = []
    for key in sorted(identifiers):
        old = existing.get(key)
        entry = entries.get(key, {})
        if (not old or not old.get("cover")
                or (entry.get("readUpdateTime") or 0) > (old.get("lastReading") or 0)
                or (entry.get("finishReading") == 1 and old.get("status") != "已读")
                or (key in progress and progress[key].get("readingTime") != old.get("readingTime"))
                or (key in archives and archives[key] != old.get("category"))
                or (old.get("status") == "已读" and not old.get("myRating"))):
            pending.append(key)
    return pending


if __name__ == "__main__":
    weread_api = get_reader()
    bookshelf_books = weread_api.get_bookshelf()
    notebooks = weread_api.get_notebooklist()
    notion_helper = NotionHelper()
    notion_books = notion_helper.get_all_book()
    archive_dict = {}
    for archive in bookshelf_books.get("archive") or []:
        archive_dict.update({str(k): archive.get("name") for k in archive.get("bookIds") or []})
    books = pending_books(bookshelf_books, notebooks, notion_books, archive_dict)
    print(f"SYNC pending books: {len(books)}")
    for index, bookId in enumerate(books):
        insert_book_to_notion(books, index, bookId)
