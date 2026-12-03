"""Web search provider abstraction and privacy-preserving DuckDuckGo searcher using standard library."""

from __future__ import annotations
from abc import ABC, abstractmethod
import html
import logging
import re
import time
from typing import Dict, List, Optional, Any
from urllib.parse import unquote
import requests

logger = logging.getLogger(__name__)


def strip_html_tags(text: str) -> str:
    """Removes HTML tags and unescapes entities."""
    clean = re.sub(r"<[^>]+>", " ", text)
    clean = html.unescape(clean)
    return " ".join(clean.split())


class SearchResultItem:
    """Structured search result with title, snippet, and source URL."""

    def __init__(self, title: str, snippet: str, url: str, source: str = "Web"):
        self.title = title.strip()
        self.snippet = snippet.strip()
        self.url = url.strip()
        self.source = source.strip()

    def to_dict(self) -> Dict[str, str]:
        return {
            "title": self.title,
            "snippet": self.snippet,
            "url": self.url,
            "source": self.source,
        }

    def __repr__(self) -> str:
        return f"<SearchResultItem title='{self.title[:30]}' url='{self.url}'>"


class WebSearchProvider(ABC):
    """Abstract interface for web search providers."""

    @property
    @abstractmethod
    def provider_name(self) -> str:
        pass

    @abstractmethod
    def search(self, query: str, max_results: int = 5) -> List[SearchResultItem]:
        """Performs search and returns ranked list of results."""
        pass

    @abstractmethod
    def fetch_page(self, url: str, timeout: float = 8.0) -> Optional[str]:
        """Fetches and cleans plain text content from a web page."""
        pass


class DuckDuckGoSearchProvider(WebSearchProvider):
    """Zero-dependency web search provider using DuckDuckGo HTML endpoint."""

    SEARCH_URL = "https://html.duckduckgo.com/html/"
    CHALLENGE_MARKERS = (
        "anomaly-modal",
        "challenge-form",
        "please complete the following challenge",
        "verify you are human",
        "bots use duckduckgo",
        "cc=botnet",
        "g-recaptcha",
        "hcaptcha",
    )

    def __init__(
        self,
        user_agent: Optional[str] = None,
        timeout: float = 7.0,
        max_retries: int = 2,
        backoff_sec: float = 0.5,
        cooldown_sec: float = 60.0,
    ):
        self.user_agent = user_agent or (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.backoff_sec = max(0.0, backoff_sec)
        self.cooldown_sec = max(0.0, cooldown_sec)
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            }
        )
        self.last_status_message: Optional[str] = None
        self._cooldown_until: float = 0.0

    @property
    def provider_name(self) -> str:
        return "duckduckgo"

    def is_rate_limited(self) -> bool:
        """Returns True if provider is currently in a cooldown window after HTTP 202/429."""
        return time.monotonic() < self._cooldown_until

    @classmethod
    def _is_challenge_or_incomplete_html(cls, raw_html: str) -> bool:
        if not raw_html or not raw_html.strip():
            return True
        lower = raw_html.lower()
        return any(marker in lower for marker in cls.CHALLENGE_MARKERS)

    def _enter_cooldown(self, message: str) -> None:
        self.last_status_message = message
        self._cooldown_until = time.monotonic() + self.cooldown_sec

    def _retry_delay(self, attempt: int, resp: Optional[Any] = None) -> float:
        delay = min(self.backoff_sec * (2 ** attempt), 4.0)
        headers = getattr(resp, "headers", None)
        if resp is not None and hasattr(headers, "get"):
            retry_after = headers.get("Retry-After")
            if isinstance(retry_after, str) and retry_after.strip().isdigit():
                delay = max(delay, min(float(retry_after.strip()), 5.0))
        return delay

    def search(self, query: str, max_results: int = 5) -> List[SearchResultItem]:
        clean_query = query.strip()
        if not clean_query:
            return []

        if self.is_rate_limited():
            self.last_status_message = (
                "DuckDuckGo search is temporarily paused due to recent rate limiting (HTTP 202/429). "
                "Continuing with local knowledge."
            )
            return []

        self.last_status_message = None
        results: List[SearchResultItem] = []

        for attempt in range(self.max_retries + 1):
            try:
                resp = self.session.post(
                    self.SEARCH_URL,
                    data={"q": clean_query},
                    timeout=self.timeout,
                )
            except (requests.Timeout, requests.ConnectionError, requests.RequestException) as e:
                if attempt < self.max_retries:
                    delay = self._retry_delay(attempt)
                    logger.debug("Web search transient error on '%s' (attempt %d): %s", clean_query, attempt + 1, e)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                self.last_status_message = (
                    "Web search failed due to a network timeout or connection error. "
                    "Continuing with local knowledge."
                )
                logger.warning("Web search connection failed on '%s': %s", clean_query, e)
                return []
            except Exception as e:
                self.last_status_message = "Web search encountered an unexpected error. Continuing with local knowledge."
                logger.warning("Web search failed on '%s': %s", clean_query, e)
                return []

            status = resp.status_code

            if status == 202:
                msg = (
                    "DuckDuckGo returned HTTP 202 (rate-limited or bot-challenge response). "
                    "Skipping web parsing and falling back to local knowledge."
                )
                logger.info(msg)
                self._enter_cooldown(msg)
                return []

            if status in (429, 502, 503, 504):
                if attempt < self.max_retries:
                    delay = self._retry_delay(attempt, resp)
                    logger.debug("DuckDuckGo HTTP %d on attempt %d; backing off %.2fs", status, attempt + 1, delay)
                    if delay > 0:
                        time.sleep(delay)
                    continue
                msg = f"DuckDuckGo returned HTTP {status} (rate limited or service unavailable). Try again shortly."
                logger.warning(msg)
                self._enter_cooldown(msg)
                return []

            if status != 200:
                self.last_status_message = f"DuckDuckGo returned HTTP {status}. Continuing with local knowledge."
                logger.warning("DuckDuckGo returned HTTP %d", status)
                return []

            headers = getattr(resp, "headers", None)
            if hasattr(headers, "get"):
                content_type = headers.get("Content-Type", "")
                if isinstance(content_type, str) and content_type.strip():
                    ct_lower = content_type.lower()
                    if "html" not in ct_lower and "text/" not in ct_lower:
                        self.last_status_message = (
                            f"DuckDuckGo returned unexpected Content-Type '{content_type}'. "
                            "Continuing with local knowledge."
                        )
                        logger.warning(self.last_status_message)
                        return []

            raw_html = resp.text if isinstance(getattr(resp, "text", None), str) else ""
            if self._is_challenge_or_incomplete_html(raw_html):
                msg = (
                    "DuckDuckGo returned an incomplete or bot-challenge page. "
                    "Continuing with local knowledge."
                )
                logger.info(msg)
                self._enter_cooldown(msg)
                return []

            # Match result blocks: result__a (title and url) and result__snippet
            blocks = re.findall(
                r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
                r'<(?:a|div)[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
                raw_html,
                re.DOTALL,
            )

            for href, raw_title, raw_snippet in blocks:
                if "uddg=" in href:
                    m = re.search(r"uddg=([^&]+)", href)
                    target_url = unquote(m.group(1)) if m else href
                else:
                    target_url = href

                title = strip_html_tags(raw_title)
                snippet = strip_html_tags(raw_snippet)

                if target_url.startswith("http") and title and snippet:
                    results.append(SearchResultItem(title=title, snippet=snippet, url=target_url, source="DuckDuckGo"))
                    if len(results) >= max_results:
                        break
            return results

        return results

    def fetch_page(self, url: str, timeout: float = 8.0) -> Optional[str]:
        try:
            resp = self.session.get(url, timeout=timeout)
            if resp.status_code != 200:
                return None
            raw = resp.text
            # Strip scripts, styles, nav, footer, header
            cleaned = re.sub(r"<(script|style|nav|header|footer|noscript)[^>]*>.*?</\1>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
            text = strip_html_tags(cleaned)
            return text[:10000]
        except Exception as e:
            logger.warning("Failed to fetch page %s: %s", url, e)
            return None


class MockSearchProvider(WebSearchProvider):
    """Deterministic mock search provider for unit tests and air-gapped demo environments."""

    def __init__(self, predefined_results: Optional[List[SearchResultItem]] = None):
        self.predefined_results = predefined_results or [
            SearchResultItem(
                title="Python 3.14 Official Release Notes",
                snippet="Python 3.14 introduces new features including improved performance and type system enhancements.",
                url="https://docs.python.org/3.14/whatsnew/3.14.html",
                source="Python Official Docs",
            )
        ]

    @property
    def provider_name(self) -> str:
        return "mock"

    def search(self, query: str, max_results: int = 5) -> List[SearchResultItem]:
        return self.predefined_results[:max_results]

    def fetch_page(self, url: str, timeout: float = 8.0) -> Optional[str]:
        return "This is mock webpage content for " + url
