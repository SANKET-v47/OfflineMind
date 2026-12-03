"""Background Knowledge Harvester: continuously gathers and updates local intelligence while online."""

from __future__ import annotations
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Any

from offlinemind.web.internet_manager import InternetManager
from offlinemind.web.search import WebSearchProvider, DuckDuckGoSearchProvider
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.core.knowledge_engine import KnowledgeEngine

logger = logging.getLogger(__name__)


class BackgroundKnowledgeHarvester:
    """Continuously monitors online connectivity and gathers real-time intelligence into local storage."""

    # Default key intelligence topics to keep fresh
    CORE_CHANNELS = [
        "latest artificial intelligence models and developments 2026",
        "current global technology news and software releases",
        "latest Python language updates and new features",
    ]

    def __init__(
        self,
        internet_manager: InternetManager,
        vector_store: LocalVectorStore,
        search_provider: Optional[WebSearchProvider] = None,
        knowledge_engine: Optional[KnowledgeEngine] = None,
        harvest_interval_sec: float = 900.0,  # 15 minutes
        enabled: bool = True,
    ):
        self.net_mgr = internet_manager
        self.vector_store = vector_store
        self.search_prov = search_provider or DuckDuckGoSearchProvider()
        self.ke = knowledge_engine
        self.harvest_interval_sec = harvest_interval_sec
        self.enabled = enabled

        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_harvest_time: Optional[str] = None
        self._total_ingested_count: int = 0
        self._recent_topics: List[str] = []
        self._is_harvesting_now = False

    def set_enabled(self, enabled: bool) -> None:
        """Enables or pauses background web harvesting (respects :web on/off)."""
        self.enabled = bool(enabled)

    def start(self) -> None:
        """Starts background harvesting daemon."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="KnowledgeHarvester")
        self._thread.start()
        logger.info("Background Knowledge Harvester started (interval: %ss).", self.harvest_interval_sec)

    def stop(self) -> None:
        """Stops background harvesting daemon."""
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        logger.info("Background Knowledge Harvester stopped.")

    def _run_loop(self) -> None:
        # Initial delay of 10s to let app boot and GUI render smoothly
        self._stop_event.wait(10.0)

        while not self._stop_event.is_set():
            if self.enabled and self.net_mgr.is_online():
                try:
                    self.harvest_cycle()
                except Exception as e:
                    logger.warning("Background knowledge harvest cycle error: %s", e)

            # Wait for next interval or stop signal
            self._stop_event.wait(self.harvest_interval_sec)

    def harvest_cycle(self) -> int:
        """Executes a single harvesting pass across core intelligence channels."""
        if not self.enabled or self._is_harvesting_now or not self.net_mgr.is_online():
            return 0
        if getattr(self.search_prov, "is_rate_limited", lambda: False)():
            logger.debug("Skipping harvest cycle: search provider is in rate-limit cooldown.")
            return 0

        self._is_harvesting_now = True
        added_count = 0
        try:
            for topic in self.CORE_CHANNELS:
                if self._stop_event.is_set() or not self.enabled:
                    break
                if getattr(self.search_prov, "is_rate_limited", lambda: False)():
                    logger.info("Stopping harvest cycle early due to search provider cooldown.")
                    break
                ingested = self.ingest_topic_now(topic, max_sources=2)
                added_count += ingested
                if topic not in self._recent_topics:
                    self._recent_topics.append(topic)
                if len(self._recent_topics) > 10:
                    self._recent_topics.pop(0)

            self._last_harvest_time = datetime.now(timezone.utc).isoformat()
            self._total_ingested_count += added_count
            logger.info("Knowledge harvester pass complete: ingested %d new sources.", added_count)
        finally:
            self._is_harvesting_now = False

        return added_count

    def ingest_topic_now(self, topic: str, max_sources: int = 2) -> int:
        """Searches live web for a topic and immediately stores vector chunks into local RAG."""
        if not self.net_mgr.is_online():
            return 0

        try:
            results = self.search_prov.search(topic, max_results=max_sources)
            if not results:
                return 0

            ingested = 0
            for item in results:
                if not item.snippet or len(item.snippet.strip()) < 30:
                    continue

                # Add chunk directly to vector store with rich metadata
                chunk_id = f"auto_{int(time.time())}_{ingested}"
                doc_name = f"LiveWeb_{item.title[:40].strip()}"
                content = (
                    f"Title: {item.title}\n"
                    f"URL: {item.url}\n"
                    f"Harvested: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}\n"
                    f"Content: {item.snippet}"
                )

                # Ingest into vector store
                import tempfile
                with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
                    tmp.write(content)
                    tmp_p = Path(tmp.name)
                try:
                    self.vector_store.add_document(
                        tmp_p,
                        metadata={
                            "title": item.title,
                            "url": item.url,
                            "topic": topic,
                            "source_type": "background_live_harvest",
                            "harvested_at": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                    ingested += 1
                finally:
                    if tmp_p.exists():
                        tmp_p.unlink()

            return ingested
        except Exception as e:
            logger.debug("Failed harvesting topic '%s': %s", topic, e)
            return 0

    def get_status(self) -> Dict[str, Any]:
        """Returns health diagnostic telemetry for background harvester."""
        return {
            "is_running": bool(self._thread and self._thread.is_alive()),
            "is_harvesting_now": self._is_harvesting_now,
            "last_harvest_time": self._last_harvest_time,
            "total_ingested_count": self._total_ingested_count,
            "recent_topics": list(self._recent_topics),
        }
