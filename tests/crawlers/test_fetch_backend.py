"""Unit tests for the configurable fetch backend in ``src.crawlers.base``.

Covers backend selection (scraper API > Bright Data > DRY), the vendor request
shape for each provider, and block detection on the returned HTML. No real network:
``httpx.Client`` and the robots check are stubbed.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.crawlers import base
from src.crawlers.base import CrawlerBlocked, _scraper_api_request, polite_get

URL = "https://www.amazon.com/gp/bestsellers/electronics?pg=1"


class _FakeResponse:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text


class _FakeClient:
    """Stand-in for httpx.Client that records the GET and returns a canned response."""

    last_call: dict[str, Any] = {}

    def __init__(self, response: _FakeResponse) -> None:
        self._response = response

    def __call__(self, **kwargs: Any) -> "_FakeClient":
        _FakeClient.last_call["init"] = kwargs
        return self

    def __enter__(self) -> "_FakeClient":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get(self, url: str, params: dict[str, str] | None = None) -> _FakeResponse:
        _FakeClient.last_call["url"] = url
        _FakeClient.last_call["params"] = params
        return self._response


@pytest.fixture(autouse=True)
def _no_robots(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base, "robots_allows", lambda url, user_agent="*": True)


def _patch_client(monkeypatch: pytest.MonkeyPatch, response: _FakeResponse) -> None:
    monkeypatch.setattr(base.httpx, "Client", _FakeClient(response))
    _FakeClient.last_call = {}


# --- request shape ---------------------------------------------------------- #
def test_scraperapi_request_shape() -> None:
    endpoint, params = _scraper_api_request(URL)
    assert endpoint == "https://api.scraperapi.com/"
    assert params["url"] == URL and params["render"] == "false"


def test_scrapingbee_request_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.settings, "scraper_api_provider", "scrapingbee")
    monkeypatch.setattr(base.settings, "scraper_api_render_js", True)
    endpoint, params = _scraper_api_request(URL)
    assert endpoint == "https://app.scrapingbee.com/api/v1/"
    assert params["url"] == URL and params["render_js"] == "true"


# --- backend selection ------------------------------------------------------ #
def test_dry_mode_when_nothing_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.settings, "scraper_api_key", "")
    monkeypatch.setattr(base.settings, "brightdata_proxy_url", "")
    result = polite_get(URL)
    assert result.status_code == 0 and result.text == ""


def test_scraper_api_path_routes_through_vendor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(base.settings, "scraper_api_key", "free-key-123")
    monkeypatch.setattr(base.settings, "scraper_api_provider", "scraperapi")
    _patch_client(monkeypatch, _FakeResponse(200, "<html>real amazon html</html>"))

    result = polite_get(URL)

    assert result.text == "<html>real amazon html</html>"
    # We hit the vendor endpoint, not Amazon directly, with the target as a param.
    assert _FakeClient.last_call["url"] == "https://api.scraperapi.com/"
    assert _FakeClient.last_call["params"]["url"] == URL


def test_block_page_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(base.settings, "scraper_api_key", "free-key-123")
    _patch_client(monkeypatch, _FakeResponse(200, "Enter the characters you see below"))
    with pytest.raises(CrawlerBlocked):
        polite_get(URL)
