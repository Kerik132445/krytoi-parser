import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import (
    HTTP_BACKOFF_BASE,
    HTTP_MAX_RETRIES,
    HTTP_TIMEOUT_SECONDS,
    RATE_LIMIT_INTERVAL_SEC,
)
from app.core.logging import get_logger

logger = get_logger("http")

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}


class HostRateLimiter:
    """Thread-safe per-host rate limiter to respect source request limits."""

    def __init__(self, min_interval: float = RATE_LIMIT_INTERVAL_SEC) -> None:
        self._min_interval = min_interval
        self._lock = threading.Lock()
        self._last_request: dict[str, float] = {}

    def wait(self, url: str) -> None:
        host = urlparse(url).netloc.lower()
        if not host:
            return
        with self._lock:
            now = time.monotonic()
            last = self._last_request.get(host, 0.0)
            delta = now - last
            if delta < self._min_interval:
                time.sleep(self._min_interval - delta)
            self._last_request[host] = time.monotonic()


_rate_limiter = HostRateLimiter()


def request_with_retry(
    method: str,
    url: str,
    *,
    timeout: float = HTTP_TIMEOUT_SECONDS,
    max_retries: int = HTTP_MAX_RETRIES,
    headers: dict[str, str] | None = None,
    json_body: Any = None,
    follow_redirects: bool = True,
    rate_limit: bool = True,
) -> httpx.Response:
    """Execute an HTTP request via httpx with rate limiting and exponential backoff retries."""
    merged_headers = {**DEFAULT_HEADERS, **(headers or {})}
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        if rate_limit:
            _rate_limiter.wait(url)
        try:
            with httpx.Client(timeout=timeout, follow_redirects=follow_redirects) as client:
                resp = client.request(method, url, headers=merged_headers, json=json_body)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                sleep_for = HTTP_BACKOFF_BASE * (2 ** (attempt - 1))
                logger.warning(
                    "HTTP %s for %s (attempt %d/%d), retrying in %.1fs",
                    resp.status_code,
                    url,
                    attempt,
                    max_retries,
                    sleep_for,
                )
                time.sleep(sleep_for)
                continue
            return resp
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            if attempt < max_retries:
                sleep_for = HTTP_BACKOFF_BASE * (2 ** (attempt - 1))
                logger.warning(
                    "Network error for %s (%s), attempt %d/%d, retrying in %.1fs",
                    url,
                    exc,
                    attempt,
                    max_retries,
                    sleep_for,
                )
                time.sleep(sleep_for)
                continue
            raise

    if last_exc:
        raise last_exc
    raise RuntimeError(f"Request failed unexpectedly for {url}")
