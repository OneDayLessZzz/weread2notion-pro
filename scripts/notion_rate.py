"""Rate limiting for the synchronous Notion client used by the import jobs."""
import time

from notion_client import Client as BaseClient
from notion_client.errors import HTTPResponseError


class Client(BaseClient):
    # Space requests from this single-threaded process, including paginated queries.
    _next_request = 0.0
    _interval = 0.4

    def request(self, *args, **kwargs):
        for attempt in range(8):
            wait = self._next_request - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._next_request = time.monotonic() + self._interval
            try:
                return super().request(*args, **kwargs)
            except HTTPResponseError as exc:
                # Retry explicit rate-limit rejections only. Never replay a create
                # or append on a timeout or other ambiguous network failure.
                if exc.status not in (429, 529):
                    raise
                raw = exc.headers.get("Retry-After", "").strip()
                seconds = max(1, int(raw)) if raw.isdecimal() else min(60, 2 ** (attempt + 1))
                self._next_request = time.monotonic() + seconds
                if attempt == 7:
                    raise
                print(f"SYNC Notion throttled, waiting {seconds}s")
