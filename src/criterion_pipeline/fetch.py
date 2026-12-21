"""Network helpers shared by adapters: a polite HTTP session and a browser page."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class Throttle:
    """Keeps at least `delay_s` between consecutive requests to one site."""

    def __init__(self, delay_s: float) -> None:
        self._delay_s = delay_s
        self._last: float | None = None

    def wait(self) -> None:
        if self._last is not None:
            remaining = self._delay_s - (time.monotonic() - self._last)
            if remaining > 0:
                time.sleep(remaining)
        self._last = time.monotonic()


class _TimeoutSession(requests.Session):
    """A Session where every request has a timeout unless one is given."""

    def __init__(self, timeout_s: float) -> None:
        super().__init__()
        self._timeout_s = timeout_s

    def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:  # noqa: ANN401
        kwargs.setdefault("timeout", self._timeout_s)
        return super().request(method, url, **kwargs)


def http_session(timeout_s: float, max_retries: int) -> requests.Session:
    """Session with a default timeout and retries with exponential backoff.

    Retries cover connection errors and 429/5xx answers, and honour Retry-After.
    The POSTs sent through it are read-only queries, so retrying them is safe.
    """
    session = _TimeoutSession(timeout_s)
    session.headers["User-Agent"] = USER_AGENT
    retry = Retry(
        total=max_retries,
        backoff_factor=1.0,  # 1 s, 2 s, 4 s ...
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "POST"}),
        respect_retry_after_header=True,
        raise_on_status=False,  # the caller checks the final status
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


@contextmanager
def browser_page() -> Iterator[Any]:
    """A headless Chromium page (Playwright), closed on exit.

    Imported lazily so pipelines that only need HTTP work without a browser.
    """
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            yield browser.new_page(locale="en-US", timezone_id="America/Chicago")
        finally:
            browser.close()
