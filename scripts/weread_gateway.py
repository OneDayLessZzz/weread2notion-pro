"""Official WeRead API. Endpoint reference: https://github.com/Tencent/WeChatReading"""
import os

import pendulum
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from weread_api import WeReadApi, WeReadError, TIMEOUT

GATEWAY = "https://i.weread.qq.com/api/agent/gateway"
VERSION = "1.0.7"
ZONE = "Asia/Shanghai"


class Gateway(WeReadApi):
    def __init__(self, key):
        self.session = requests.Session()
        self.session.headers["Authorization"] = "Bearer " + key.strip()
        # This client only invokes read methods. Never forward credentials across redirects.
        retries = Retry(total=2, backoff_factor=1, allowed_methods={"POST"},
                        status_forcelist=(429, 502, 503, 504), raise_on_status=False)
        self.session.mount(GATEWAY, HTTPAdapter(max_retries=retries))
        self.shelf = {}

    def request(self, path, **params):
        response = self.session.post(
            GATEWAY, json={"api_name": path, "skill_version": VERSION, **params},
            timeout=TIMEOUT, allow_redirects=False,
        )
        try:
            data = response.json()
        except ValueError:
            data = None
        code = data.get("errcode") if isinstance(data, dict) else None
        if response.status_code != 200 or not isinstance(data, dict) or code not in (None, 0, "0"):
            message = code if isinstance(code, int) else "unknown"
            raise WeReadError(f"WeRead API {path} HTTP {response.status_code}, code {message}")
        return data

    def get_bookshelf(self):
        data = self.request("/shelf/sync")
        self.shelf = {str(book["bookId"]): book for book in self.items(data, "books") if book.get("bookId")}
        return data

    def get_notebooklist(self):
        books, params, cursors = {}, {"count": 100}, set()
        while True:
            page = self.request("/user/notebooks", **params)
            rows = self.items(page, "books")
            for item in rows:
                if item.get("bookId"):
                    books.setdefault(str(item["bookId"]), item)
            if page.get("hasMore") not in (True, 1, "1"):
                break
            cursor = rows[-1].get("sort") if rows else None
            if cursor is None or cursor in cursors:
                raise WeReadError("Notebook pagination stopped advancing")
            cursors.add(cursor)
            params["lastSort"] = cursor
        return sorted(books.values(), key=lambda item: item.get("sort") or 0)

    def get_review_list(self, bookId):
        reviews, cursor, cursors = {}, 0, {0}
        while True:
            page = self.request("/review/list/mine", bookid=str(bookId), count=100, synckey=cursor)
            for row in self.items(page, "reviews"):
                review = dict(row["review"])
                if not review.get("chapterUid"):
                    review["chapterUid"] = 1000000
                reviews[str(review["reviewId"])] = review
            if page.get("hasMore") not in (True, 1, "1"):
                return list(reviews.values())
            cursor = page.get("synckey")
            if cursor is None or cursor in cursors:
                raise WeReadError("Review pagination stopped advancing")
            cursors.add(cursor)

    def get_chapter_info(self, bookId):
        data = self.request("/book/chapterinfo", bookId=str(bookId))
        chapters = {int(c["chapterUid"]): c for c in self.items(data, "chapters")}
        chapters[1000000] = {"chapterUid": 1000000, "chapterIdx": 1000000,
                             "title": "点评", "level": 1, "readAhead": 0}
        return chapters

    def get_bookinfo(self, bookId):
        info = {**self.shelf.get(str(bookId), {}), **self.request("/book/info", bookId=str(bookId))}
        if not info.get("title"):
            raise WeReadError("Missing book metadata")
        if isinstance(info.get("category"), str) and info["category"]:
            info["categories"] = [{"title": info["category"]}]
        return info

    def get_read_info(self, bookId):
        info = self.request("/book/readinfo", bookId=str(bookId))
        item = self.shelf.get(str(bookId), {})
        if info.get("finishedDate") or item.get("finishReading") == 1 or info.get("readingProgress") == 100:
            info["markedStatus"] = 4
        detail = info.get("readDetail") or {}
        if "readingTime" not in info and "totalReadingTime" in detail:
            info["readingTime"] = detail["totalReadingTime"]
        return info

    def daily_times(self, year, today):
        first = pendulum.datetime(year, 1, 1, tz=ZONE)
        data = self.request("/readdata/detail", mode="annually", baseTime=first.int_timestamp)
        # Annual readTimes are monthly buckets. Only dailyReadTimes is day-level.
        days = data.get("dailyReadTimes")
        if not days:
            days = {}
            for month in range(1, 13):
                start = first.replace(month=month)
                if start > today:
                    break
                page = self.request("/readdata/detail", mode="monthly", baseTime=start.int_timestamp)
                bucket = page.get("readTimes")
                if not isinstance(bucket, dict) or (not bucket and page.get("totalReadTime")):
                    raise WeReadError("Missing daily reading history")
                if any(pendulum.from_timestamp(int(k), tz=ZONE).month != month for k in bucket):
                    raise WeReadError("Unexpected month in reading history")
                days.update(bucket)
        for key, value in days.items():
            day = pendulum.from_timestamp(int(key), tz=ZONE)
            if day.year != year:
                raise WeReadError("Unexpected year in reading history")
            if day <= today and value is not None and value > 0:
                yield str(day.start_of("day").int_timestamp), value

    def get_api_data(self):
        today = pendulum.now(ZONE).end_of("day")
        overview = self.request("/readdata/detail", mode="overall")
        years = {today.year, int(os.getenv("YEAR") or today.year)}
        for key, seconds in (overview.get("readTimes") or {}).items():
            year = pendulum.from_timestamp(int(key), tz=ZONE).year
            if seconds and 2015 <= year <= today.year:
                years.add(year)
        times = {}
        for year in sorted(years):
            times.update(self.daily_times(year, today))
        return {"readTimes": times}


def get_reader():
    key = os.getenv("WEREAD_API_KEY", "").strip()
    if key:
        return Gateway(key)
    return WeReadApi()
