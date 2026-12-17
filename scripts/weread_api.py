"""WeRead reads only. Do not include response bodies, cookies or URLs in errors."""
import os

import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from utils import get_weread_url

load_dotenv()
WEREAD_URL = "https://weread.qq.com/"
API = "https://i.weread.qq.com"
TIMEOUT = (8, 30)


class WeReadError(RuntimeError):
    pass


def cloud_cookie(url, key, password):
    if not url.startswith("https://"):
        raise WeReadError("CookieCloud requires an HTTPS URL")
    response = requests.post(
        f"{url.rstrip('/')}/get/{key}", data={"password": password},
        timeout=TIMEOUT, allow_redirects=False,
    )
    if response.status_code != 200:
        raise WeReadError(f"CookieCloud HTTP {response.status_code}")
    data = response.json().get("cookie_data") or {}
    cookies = data.get("weread.qq.com") or data.get(".weread.qq.com") or []
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def get_cookie():
    direct = os.getenv("WEREAD_COOKIE", "").strip()
    key, password = os.getenv("CC_ID"), os.getenv("CC_PASSWORD")
    if key and password:
        url = os.getenv("CC_URL") or "https://cookiecloud.malinkang.com/"
        try:
            direct = cloud_cookie(url, key, password) or direct
        except (requests.RequestException, ValueError, WeReadError):
            if not direct:
                raise WeReadError("CookieCloud unavailable, no WEREAD_COOKIE") from None
    if not direct:
        raise WeReadError("WeRead sign-in missing: set WEREAD_COOKIE or CookieCloud")
    return direct


def parse_cookies(raw):
    jar = requests.cookies.RequestsCookieJar()
    for part in raw.removeprefix("Cookie:").strip().split(";"):
        key, sep, value = part.strip().partition("=")
        if key and sep and value:
            jar.set(key, value, domain=".weread.qq.com", path="/", secure=True)
    if not jar:
        raise WeReadError("WEREAD_COOKIE format invalid")
    return jar


class WeReadApi:
    def __init__(self):
        self.session = requests.Session()
        self.session.cookies = parse_cookies(get_cookie())
        retries = Retry(total=2, backoff_factor=1, allowed_methods={"GET"},
                        status_forcelist=(429, 502, 503, 504), raise_on_status=False)
        self.session.mount(API + "/", HTTPAdapter(max_retries=retries))
        self.session.get(WEREAD_URL, timeout=TIMEOUT, allow_redirects=False)

    def request(self, path, *, body=None, **params):
        for attempt in range(2):
            response = self.session.request(
                "GET" if body is None else "POST", API + path, params=params,
                json=body, timeout=TIMEOUT, allow_redirects=False,
            )
            try:
                data = response.json()
            except ValueError:
                data = None
            code = data.get("errcode") if isinstance(data, dict) else None
            if code in (-2010, -2012) or response.status_code == 401:
                if not attempt:
                    self.session.get(WEREAD_URL, timeout=TIMEOUT, allow_redirects=False)
                    continue
                raise WeReadError(f"WeRead sign-in expired or rejected ({code if isinstance(code, int) else 401})")
            if response.status_code != 200 or not isinstance(data, dict) or code not in (None, 0, "0"):
                error = code if isinstance(code, int) else "unknown"
                raise WeReadError(f"WeRead {path} HTTP {response.status_code}, code {error}")
            return data

    @staticmethod
    def items(data, key):
        if not isinstance(data.get(key), list):
            raise WeReadError(f"WeRead response missing list: {key}")
        return data[key]

    def get_bookshelf(self):
        data = self.request("/shelf/sync", synckey=0, teenmode=0, album=1, onlyBookid=0)
        self.items(data, "books")
        return data

    def get_notebooklist(self):
        books = self.items(self.request("/user/notebooks"), "books")
        return sorted(books, key=lambda b: b.get("sort") or 0)

    def get_bookinfo(self, bookId):
        return self.request("/book/info", bookId=bookId)

    def get_bookmark_list(self, bookId):
        return self.items(self.request("/book/bookmarklist", bookId=bookId), "updated")

    def get_read_info(self, bookId):
        return self.request("/book/readinfo", bookId=bookId, readingDetail=1,
                            readingBookIndex=1, finishedDate=1)

    def get_review_list(self, bookId):
        data = self.request("/review/list", bookId=bookId, listType=11, mine=1, syncKey=0)
        reviews = [item["review"] for item in self.items(data, "reviews")]
        return [{"chapterUid": 1000000, **r} if r.get("type") == 4 else r for r in reviews]

    def get_api_data(self):
        data = self.request("/readdata/summary", synckey=0)
        if not isinstance(data.get("readTimes"), dict):
            raise WeReadError("WeRead response missing readTimes")
        return data

    def get_chapter_info(self, bookId):
        result = self.request("/book/chapterInfos", body={
            "bookIds": [bookId], "synckeys": [0], "teenmode": 0,
        })
        chapters = self.items(result, "data")
        if len(chapters) != 1:
            raise WeReadError("WeRead chapter response incomplete")
        index = {item["chapterUid"]: item for item in self.items(chapters[0], "updated")}
        index[1000000] = {"chapterUid": 1000000, "chapterIdx": 1000000,
                          "readAhead": 0, "title": "点评", "level": 1}
        return index

    def get_url(self, book_id):
        return get_weread_url(book_id)
