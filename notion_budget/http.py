"""Small HTTP helper with retry/backoff shared by the Plaid and Notion clients."""

from __future__ import annotations

import logging
import time
from typing import Any, Callable

import requests

log = logging.getLogger(__name__)

RETRY_STATUSES = {409, 429, 500, 502, 503, 504, 529}


def request_with_retry(
    session: requests.Session,
    method: str,
    url: str,
    *,
    max_attempts: int = 5,
    sleep: Callable[[float], None] = time.sleep,
    **kwargs: Any,
) -> requests.Response:
    """Send a request, retrying rate limits, conflicts, server errors and network errors."""
    kwargs.setdefault("timeout", 60)
    delay = 1.0
    for attempt in range(1, max_attempts + 1):
        try:
            resp = session.request(method, url, **kwargs)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if attempt == max_attempts:
                raise
            log.warning("Network error calling %s (%s); retrying in %.0fs", url, exc, delay)
            sleep(delay)
            delay = min(delay * 2, 30)
            continue

        if resp.status_code not in RETRY_STATUSES or attempt == max_attempts:
            return resp

        wait = delay
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                wait = max(float(retry_after), 0.5)
            except ValueError:
                pass
        log.info("HTTP %s from %s; retrying in %.1fs", resp.status_code, url, wait)
        sleep(wait)
        delay = min(delay * 2, 30)
    raise AssertionError("unreachable")
