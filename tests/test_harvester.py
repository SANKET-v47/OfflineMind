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
