import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx
from notion_client.errors import HTTPResponseError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from notion_rate import Client


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        self.clock = 1.0
        self.calls = []
        self.responses = []

    def sleep(self, delay):
        self.clock += delay

    def send(self, request):
        self.calls.append(self.clock)
        reply = self.responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def execute(self, responses, count=1):
        self.responses = list(responses)
        with httpx.Client(transport=httpx.MockTransport(self.send), trust_env=False) as http, \
                patch("notion_rate.time.monotonic", side_effect=lambda: self.clock), \
                patch("notion_rate.time.sleep", side_effect=self.sleep), redirect_stdout(io.StringIO()):
            client = Client(client=http, auth="test")
            for _ in range(count):
                client.blocks.children.append(block_id="book", children=[])

    def test_throttle_retry_after_is_respected(self):
        self.execute([httpx.Response(429, headers={"retry-after": "67"}, json={"code": "rate_limited", "message": "slow"}),
                      httpx.Response(529, headers={"Retry-After": "4"}, json={}),
                      httpx.Response(200, json={}), httpx.Response(200, json={})], 2)
        self.assertEqual(self.calls, [1.0, 68.0, 72.0, 72.4])

    def test_fallback_wait_and_bound(self):
        with self.assertRaises(HTTPResponseError):
            self.execute([httpx.Response(429, json={}) for _ in range(8)])
        self.assertEqual(len(self.calls), 8)
        self.assertEqual(self.calls[:3], [1.0, 3.0, 7.0])

    def test_never_replay_ambiguous_appends(self):
        for response in (httpx.Response(503, json={}), httpx.ReadTimeout("no reply")):
            self.calls = []
            with self.assertRaises(Exception):
                self.execute([response])
            self.assertEqual(len(self.calls), 1)
