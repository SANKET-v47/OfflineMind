"""Unit tests for WebSearchProvider."""

from unittest.mock import patch, MagicMock
import pytest
from offlinemind.web.search import (
    SearchResultItem,
    DuckDuckGoSearchProvider,
    MockSearchProvider,
)


def test_mock_search_provider():
    provider = MockSearchProvider()
    assert provider.provider_name == "mock"
    results = provider.search("python news", max_results=1)
    assert len(results) == 1
    assert "Python" in results[0].title
    assert results[0].url.startswith("http")

    page = provider.fetch_page("http://example.com")
    assert "mock webpage" in page


@patch("requests.Session.post")
def test_duckduckgo_search_parsing(mock_post):
    sample_html = """
    <html>
      <body>
        <div class="result web-result">
          <a class="result__a" href="https://example.com/python">Python Official</a>
          <a class="result__snippet">Python is a programming language that lets you work quickly.</a>
        </div>
      </body>
    </html>
    """
    mock_post.return_value = MagicMock(status_code=200, text=sample_html)

    ddg = DuckDuckGoSearchProvider()
    results = ddg.search("python programming", max_results=5)
    assert len(results) == 1
    assert results[0].title == "Python Official"
    assert results[0].url == "https://example.com/python"
    assert "programming language" in results[0].snippet


@patch("requests.Session.get")
def test_duckduckgo_fetch_page_cleaning(mock_get):
    sample_page_html = """
    <html>
      <head><script>alert('bad');</script><style>body {color: red;}</style></head>
      <body>
        <nav>Navigation Bar</nav>
        <main>
          <h1>Main Article Heading</h1>
          <p>This is the important content of the article.</p>
        </main>
        <footer>Copyright 2026</footer>
      </body>
    </html>
    """
    mock_get.return_value = MagicMock(status_code=200, text=sample_page_html)

    ddg = DuckDuckGoSearchProvider()
    content = ddg.fetch_page("https://example.com/article")
    assert content is not None
    assert "Main Article Heading" in content
    assert "important content" in content
    # Verify script, style, nav, and footer were cleanly stripped
    assert "alert('bad')" not in content
    assert "Navigation Bar" not in content
    assert "Copyright 2026" not in content


@patch("requests.Session.post")
def test_duckduckgo_http_200_challenge_and_non_html_rejected(mock_post):
    # 1. Challenge / anomaly HTML served with HTTP 200 must never parse as results
    challenge_html = """
    <html><body>
      <div class="anomaly-modal">Please complete the following challenge</div>
      <a class="result__a" href="https://evil.example/fake">Fake</a>
      <a class="result__snippet">Should not parse</a>
    </body></html>
    """
    mock_post.return_value = MagicMock(
        status_code=200,
        headers={"Content-Type": "text/html; charset=utf-8"},
        text=challenge_html,
    )
    ddg = DuckDuckGoSearchProvider(backoff_sec=0.0, cooldown_sec=60.0)
    assert ddg.search("latest ai") == []
    assert ddg.is_rate_limited() is True
    assert ddg.last_status_message and "challenge" in ddg.last_status_message.lower()

    # 2. Non-HTML content type rejected
    mock_post.return_value = MagicMock(
        status_code=200,
        headers={"Content-Type": "application/json"},
        text='{"status": "deferred"}',
    )
    ddg2 = DuckDuckGoSearchProvider(backoff_sec=0.0, cooldown_sec=0.0)
    assert ddg2.search("latest ai") == []
    assert ddg2.last_status_message and "content-type" in ddg2.last_status_message.lower()


@patch("requests.Session.post")
def test_duckduckgo_http_202_handled_explicitly_with_cooldown(mock_post):
    # Even if HTTP 202 body contains partial anchor tags, do not parse or retry endlessly
    mock_post.return_value = MagicMock(
        status_code=202,
        headers={"Content-Type": "text/html"},
        text='<div class="anomaly-modal"><a class="result__a" href="https://example.com">Not Ready</a></div>',
    )
    ddg = DuckDuckGoSearchProvider(max_retries=2, backoff_sec=0.0, cooldown_sec=60.0)

    first = ddg.search("latest python news")
    assert first == []
    assert mock_post.call_count == 1  # No retry loop on HTTP 202
    assert ddg.is_rate_limited() is True
    assert ddg.last_status_message and "202" in ddg.last_status_message

    # Subsequent call during cooldown must not send duplicate HTTP requests
    second = ddg.search("another query")
    assert second == []
    assert mock_post.call_count == 1


@patch("requests.Session.post")
def test_duckduckgo_http_429_bounded_retry_and_exhaustion(mock_post):
    ok_html = """
    <html><body>
      <div class="result">
        <a class="result__a" href="https://docs.python.org">Python Docs</a>
        <a class="result__snippet">Official Python documentation and guides.</a>
      </div>
    </body></html>
    """
    # 1. Transient 429 then 200 succeeds cleanly within retry budget
    mock_post.side_effect = [
        MagicMock(status_code=429, headers={"Retry-After": "0"}, text="Too Many Requests"),
        MagicMock(status_code=200, headers={"Content-Type": "text/html"}, text=ok_html),
    ]
    ddg = DuckDuckGoSearchProvider(max_retries=2, backoff_sec=0.0, cooldown_sec=60.0)
    res = ddg.search("python docs")
    assert len(res) == 1
    assert res[0].title == "Python Docs"
    assert ddg.last_status_message is None
    assert mock_post.call_count == 2

    # 2. Persistent 429 exhausts bounded retries without infinite loop
    mock_post.reset_mock()
    mock_post.side_effect = None
    mock_post.return_value = MagicMock(status_code=429, headers={}, text="Rate limited")
    ddg2 = DuckDuckGoSearchProvider(max_retries=2, backoff_sec=0.0, cooldown_sec=60.0)
    assert ddg2.search("rate limit test") == []
    assert mock_post.call_count == 3  # 1 initial + 2 retries
    assert ddg2.is_rate_limited() is True
    assert ddg2.last_status_message and "429" in ddg2.last_status_message


@patch("requests.Session.post")
def test_duckduckgo_connection_failures_bounded(mock_post):
    import requests

    mock_post.side_effect = requests.ConnectionError("DNS resolution failed")
    ddg = DuckDuckGoSearchProvider(max_retries=1, backoff_sec=0.0)
    assert ddg.search("offline host") == []
    assert mock_post.call_count == 2
    assert ddg.last_status_message and "connection error" in ddg.last_status_message.lower()

    mock_post.reset_mock()
    mock_post.side_effect = requests.Timeout("Read timed out")
    assert ddg.search("slow host") == []
    assert mock_post.call_count == 2
    assert ddg.last_status_message and "timeout" in ddg.last_status_message.lower()
