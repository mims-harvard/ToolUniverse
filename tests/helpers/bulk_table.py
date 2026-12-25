"""A provider's bulk file, for tests of the tools that keep it as an SQLite file."""

import csv
import io
from types import SimpleNamespace

import requests

from tooluniverse import bulk_table


class Provider:
    """Answers ``requests.get`` with ``text``, whole unless told otherwise."""

    def __init__(self, text):
        self.text = text
        self.status = 200
        self.lost = 0  # bytes that never arrive
        self.error = None
        self.refusals = 0  # answered with 503 before the table is sent
        self.requests = []

    def get(self, url, headers=None, timeout=None, stream=False):
        self.requests.append(url)
        if self.error:
            raise self.error
        if self.refusals:
            self.refusals -= 1
            response = requests.Response()
            response.status_code = 503
            response.raw = SimpleNamespace(close=lambda: None)
            return response
        body = self.text.encode()
        etag = f'"{hash(self.text)}"'
        sent = body[: len(body) - self.lost]
        response = requests.Response()
        response.status_code = self.status
        response.headers.update({"Content-Length": str(len(body)), "ETag": etag})
        response.raw = SimpleNamespace(tell=lambda: len(sent))
        response.iter_content = lambda chunk_size: iter([sent])
        response.close = lambda: None
        if (headers or {}).get("If-None-Match") == etag:
            response.status_code = 304
        return response


def as_csv(rows):
    """Dicts with the same keys, as the provider would write them."""
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue()


def publish(monkeypatch, tmp_path, text):
    """Make ``text`` the provider's file and ``tmp_path`` the user's cache folder."""
    provider = Provider(text)
    monkeypatch.setattr(bulk_table.requests, "get", provider.get)
    monkeypatch.setattr(bulk_table, "get_user_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr(bulk_table, "_own_folder", None)
    monkeypatch.setattr(bulk_table.time, "sleep", lambda seconds: None)
    return provider
