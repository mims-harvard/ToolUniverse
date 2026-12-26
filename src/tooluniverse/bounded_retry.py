"""Retries that never wait longer than a caller can.

A busy service may answer ``Retry-After: 3600``. urllib3 obeys that to the letter,
so a tool call that repeats three times would hold its caller for three hours.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional

from urllib3.util.retry import Retry

MAX_RETRY_AFTER_SECONDS = 30.0


def retry_after_seconds(
    header: Optional[str], default: float, limit: float = MAX_RETRY_AFTER_SECONDS
) -> float:
    """Seconds to wait for a ``Retry-After`` header (a number or a date), at most *limit*.

    *default* is used when the header is missing or unreadable.
    """
    text = str(header or "").strip()
    try:
        seconds = float(int(text))
    except ValueError:
        try:
            when = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            return min(default, limit)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        seconds = (when - datetime.now(timezone.utc)).total_seconds()
    return min(max(seconds, 0.0), limit)


class BoundedRetry(Retry):
    """urllib3's ``Retry`` with a limit on what ``Retry-After`` can demand."""

    def parse_retry_after(self, retry_after: str) -> float:
        return min(super().parse_retry_after(retry_after), MAX_RETRY_AFTER_SECONDS)
