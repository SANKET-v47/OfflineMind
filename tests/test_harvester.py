"""Unit tests for BackgroundKnowledgeHarvester."""

import tempfile
from pathlib import Path
from unittest.mock import MagicMock
import pytest

from offlinemind.updates.background_harvester import BackgroundKnowledgeHarvester
from offlinemind.rag.vector_store import LocalVectorStore
from offlinemind.web.search import SearchResultItem


def test_harvester_lifecycle_and_status():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test_vec.db"
        vs = LocalVectorStore(db_path)

        mock_net = MagicMock()
        mock_net.is_online.return_value = True

        mock_search = MagicMock()
        mock_search.search.return_value = [
            SearchResultItem(
                title="DeepSeek-R1 Architecture",
                url="https://example.com/deepseek",
                snippet="DeepSeek-R1 introduces groundbreaking reasoning capabilities in open source AI.",
            )
        ]

        harvester = BackgroundKnowledgeHarvester(
            internet_manager=mock_net,
            vector_store=vs,
            search_provider=mock_search,
            harvest_interval_sec=100.0,
        )

        status_init = harvester.get_status()
        assert status_init["is_running"] is False

        # Ingest topic manually
        added = harvester.ingest_topic_now("DeepSeek-R1")
        assert added == 1

        # Verify ingested in vector store
        docs = vs.list_documents()
        assert len(docs) == 1
        assert "DeepSeek" in docs[0]["name"] or docs[0]["chunk_count"] > 0

        status = harvester.get_status()
        assert "is_running" in status


def test_harvester_stops_cycle_on_rate_limit_and_respects_disabled(tmp_path):
    from unittest.mock import patch
    from offlinemind.web.search import DuckDuckGoSearchProvider

    vs = LocalVectorStore(tmp_path / "vec_rl.db")
    mock_net = MagicMock()
    mock_net.is_online.return_value = True

    ddg = DuckDuckGoSearchProvider(max_retries=0, backoff_sec=0.0, cooldown_sec=60.0)
    harvester = BackgroundKnowledgeHarvester(
        internet_manager=mock_net,
        vector_store=vs,
        search_provider=ddg,
        harvest_interval_sec=100.0,
        enabled=True,
    )

    with patch.object(ddg.session, "post", return_value=MagicMock(status_code=202, headers={}, text="")) as mock_post:
        added = harvester.harvest_cycle()
        assert added == 0
        # Must abort after Topic 1 hits HTTP 202 instead of repeating across all 3 CORE_CHANNELS
        assert mock_post.call_count == 1

        # Respects :web off via set_enabled(False)
        ddg._cooldown_until = 0.0
        harvester.set_enabled(False)
        assert harvester.harvest_cycle() == 0
        assert mock_post.call_count == 1
