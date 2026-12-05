"""Unit tests for Phase 4: Local RAG, Document Extraction, and Vector Search."""

import tempfile
from pathlib import Path
import pytest

from offlinemind.rag.document_loader import DocumentLoader
from offlinemind.rag.chunker import TextChunker
from offlinemind.rag.embeddings import LocalHashEmbeddingProvider, cosine_similarity
from offlinemind.rag.vector_store import LocalVectorStore


def test_chunker_sliding_window():
    chunker = TextChunker(chunk_size=100, chunk_overlap=20)
    sample_text = (
        "Artificial intelligence is transforming industries. "
        "Offline models allow private, secure computation. "
        "Local RAG retrieves information from user files without internet access."
    )
    chunks = chunker.chunk_text(sample_text)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c["text"]) > 0


def test_embeddings_and_cosine_similarity():
    embedder = LocalHashEmbeddingProvider(dimension=64)
    v1 = embedder.embed_text("artificial intelligence and machine learning")
    v2 = embedder.embed_text("machine learning and neural networks")
    v3 = embedder.embed_text("chocolate cake recipe baking instructions")

    sim_related = cosine_similarity(v1, v2)
    sim_unrelated = cosine_similarity(v1, v3)

    assert sim_related > sim_unrelated
    assert -1.0 <= sim_related <= 1.0


def test_vector_store_ingestion_and_search():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "test_rag.db"
        doc_file = Path(tmpdir) / "ai_safety.md"
        doc_file.write_text(
            "# AI Safety Guidelines\n\n"
            "Local AI systems protect user privacy by running models on-device.\n\n"
            "Quantum cryptography provides theoretical resistance against quantum computer decryption attacks.",
            encoding="utf-8"
        )

        store = LocalVectorStore(db_path=db_path)
        doc_id = store.add_document(doc_file)
        assert doc_id is not None

        docs = store.list_documents()
        assert len(docs) == 1
        assert docs[0]["name"] == "ai_safety.md"

        # Search for quantum cryptography
        results = store.search("quantum computer decryption", top_k=2)
        assert len(results) >= 1
        assert "quantum" in results[0].text.lower()

        # Delete document
        deleted = store.delete_document(doc_id)
        assert deleted is True
        assert len(store.list_documents()) == 0


def test_embeddings_deterministic_across_processes():
    import json
    import os
    import subprocess
    import sys

    sample = "OfflineMind deterministic quantum RAG persistence test"
    expected = LocalHashEmbeddingProvider(dimension=128).embed_text(sample)

    script = (
        "import json, sys; "
        "from offlinemind.rag.embeddings import LocalHashEmbeddingProvider; "
        "print(json.dumps(LocalHashEmbeddingProvider(128).embed_text(sys.argv[1])))"
    )
    vectors = []
    src_path = str((Path(__file__).resolve().parent.parent / "src").resolve())
    for seed in ("1", "424242"):
        env = os.environ.copy()
        env["PYTHONHASHSEED"] = seed
        env["PYTHONPATH"] = src_path
        proc = subprocess.run(
            [sys.executable, "-c", script, sample],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        vectors.append(json.loads(proc.stdout.strip()))

    assert vectors[0] == expected
    assert vectors[1] == expected


def test_rag_retrieval_persists_across_restarts():
    import json
    import os
    import subprocess
    import sys

    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "persisted_rag.db"
        doc_file = Path(tmpdir) / "architecture.txt"
        doc_file.write_text(
            "OfflineMind uses SQLite FTS5 and local deterministic vector embeddings for document search.",
            encoding="utf-8",
        )

        ingest_code = (
            "import sys; "
            "from offlinemind.rag.vector_store import LocalVectorStore; "
            "s = LocalVectorStore(sys.argv[1]); "
            "s.add_document(sys.argv[2])"
        )
        query_code = (
            "import json, sys; "
            "from offlinemind.rag.vector_store import LocalVectorStore; "
            "s = LocalVectorStore(sys.argv[1]); "
            "hits = s.search_ranked('deterministic vector embeddings', top_k=1); "
            "print(json.dumps([{'text': h.text, 'score': round(h.score, 6)} for h in hits]))"
        )

        src_path = str((Path(__file__).resolve().parent.parent / "src").resolve())
        env1 = os.environ.copy()
        env1["PYTHONHASHSEED"] = "17"
        env1["PYTHONPATH"] = src_path
        subprocess.run(
            [sys.executable, "-c", ingest_code, str(db_path), str(doc_file)],
            env=env1,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )

        env2 = os.environ.copy()
        env2["PYTHONHASHSEED"] = "987654"
        env2["PYTHONPATH"] = src_path
        proc = subprocess.run(
            [sys.executable, "-c", query_code, str(db_path)],
            env=env2,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=True,
        )
        hits = json.loads(proc.stdout.strip())
        assert len(hits) == 1
        assert "deterministic vector embeddings" in hits[0]["text"]
        assert hits[0]["score"] > 0.3


def test_rag_deduplication_and_invalid_document_handling(tmp_path):
    doc_path = tmp_path / "guide.txt"
    doc_path.write_text("First version of OfflineMind guide.", encoding="utf-8")

    store = LocalVectorStore(db_path=tmp_path / "dedup_rag.db")
    store.add_document(doc_path)
    doc_path.write_text("Updated version of OfflineMind guide.", encoding="utf-8")
    store.add_document(doc_path)

    docs = store.list_documents()
    assert len(docs) == 1
    hits = store.search("Updated version", top_k=2)
    assert len(hits) == 1
    assert "Updated version" in hits[0].text

    bad_bin = tmp_path / "image.png"
    bad_bin.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    with pytest.raises(ValueError, match="Unsupported binary"):
        DocumentLoader.load(bad_bin)

    bad_pdf = tmp_path / "empty.pdf"
    bad_pdf.write_bytes(b"%PDF-1.4\n%%EOF")
    with pytest.raises(ValueError, match="Could not extract readable text"):
        DocumentLoader.load(bad_pdf)
