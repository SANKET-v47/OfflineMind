"""Unit tests for Phase 4: Local RAG, Document Extraction, and Vector Search."""

import json
import os
import subprocess
import sys
import tempfile
import zipfile
import zlib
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
        assert 0 < len(c["text"]) <= 100

    # Long single sentence must also obey chunk_size strictly
    long_sentence = "Token " * 60 + "end."
    long_chunks = chunker.chunk_text(long_sentence)
    assert len(long_chunks) >= 3
    for c in long_chunks:
        assert len(c["text"]) <= 100

    with pytest.raises(ValueError):
        TextChunker(chunk_size=100, chunk_overlap=-5)


def test_embeddings_and_cosine_similarity():
    embedder = LocalHashEmbeddingProvider(dimension=64)
    v1 = embedder.embed_text("artificial intelligence and machine learning")
    v2 = embedder.embed_text("machine learning and neural networks")
    v3 = embedder.embed_text("chocolate cake recipe baking instructions")

    sim_related = cosine_similarity(v1, v2)
    sim_unrelated = cosine_similarity(v1, v3)

    assert sim_related > sim_unrelated
    assert -1.0 <= sim_related <= 1.0


def test_embeddings_deterministic_across_processes():
    src_dir = str(Path(__file__).resolve().parent.parent / "src")
    code = (
        f"import sys, json; sys.path.insert(0, {src_dir!r}); "
        "from offlinemind.rag.embeddings import LocalHashEmbeddingProvider; "
        "print(json.dumps(LocalHashEmbeddingProvider().embed_text('OfflineMind SQLite privacy')))"
    )
    env1 = os.environ.copy()
    env1["PYTHONHASHSEED"] = "101"
    env2 = os.environ.copy()
    env2["PYTHONHASHSEED"] = "999"
    v1 = json.loads(
        subprocess.check_output(
            [sys.executable, "-c", code],
            env=env1,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
    )
    v2 = json.loads(
        subprocess.check_output(
            [sys.executable, "-c", code],
            env=env2,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
    )
    assert cosine_similarity(v1, v2) == pytest.approx(1.0, abs=1e-6)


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

        # Duplicate ingestion should deduplicate cleanly
        doc_id_dup = store.add_document(doc_file)
        assert doc_id_dup == doc_id

        docs = store.list_documents()
        assert len(docs) == 1
        assert docs[0]["name"] == "ai_safety.md"

        # Search for quantum cryptography
        results = store.search("quantum computer decryption", top_k=2)
        assert len(results) >= 1
        assert "quantum" in results[0].text.lower()

        # Unrelated query should not pass ranked relevance threshold
        unrelated = store.search_ranked("recipe for strawberry cheesecake", top_k=3, min_score=0.22)
        assert unrelated == []

        # Delete document
        deleted = store.delete_document(doc_id)
        assert deleted is True
        assert len(store.list_documents()) == 0


def test_document_loader_formats_and_error_handling():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)

        # Valid compressed PDF stream (FlateDecode)
        compressed_stream = zlib.compress(b"BT (OfflineMind compressed PDF text.) Tj ET")
        pdf_path = tmp / "compressed.pdf"
        pdf_path.write_bytes(b"%PDF-1.4\n1 0 obj\nstream\n" + compressed_stream + b"\nendstream\n%%EOF")
        loaded_pdf = DocumentLoader.load(pdf_path)
        assert "OfflineMind compressed PDF text." in loaded_pdf["text"]

        # Unextractable / corrupted PDF must raise ValueError (not return placeholder text)
        bad_pdf = tmp / "empty_scan.pdf"
        bad_pdf.write_bytes(b"%PDF-1.4\n1 0 obj\nstream\n\x01\x02\x03\nendstream\n%%EOF")
        with pytest.raises(ValueError):
            DocumentLoader.load(bad_pdf)

        # Corrupted DOCX must raise ValueError
        bad_docx = tmp / "corrupted.docx"
        bad_docx.write_bytes(b"NOT_A_ZIP_FILE")
        with pytest.raises(ValueError):
            DocumentLoader.load(bad_docx)

        # Binary image must raise ValueError
        png_file = tmp / "image.png"
        png_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
        with pytest.raises(ValueError):
            DocumentLoader.load(png_file)

        # Valid DOCX XML extraction
        good_docx = tmp / "valid.docx"
        with zipfile.ZipFile(good_docx, "w") as z:
            z.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Hello DOCX World</w:t></w:r></w:p></w:body></w:document>',
            )
        loaded_docx = DocumentLoader.load(good_docx)
        assert "Hello DOCX World" in loaded_docx["text"]


def test_legacy_vector_store_migration():
    import sqlite3
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "legacy_vec.db"
        conn = sqlite3.connect(str(db_path))
        conn.executescript("""
            CREATE TABLE rag_documents (
                doc_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL,
                extension TEXT,
                char_count INTEGER,
                chunk_count INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE rag_chunks (
                chunk_id TEXT PRIMARY KEY,
                doc_id TEXT NOT NULL,
                doc_name TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                text TEXT NOT NULL,
                embedding TEXT NOT NULL,
                metadata TEXT
            );
            INSERT INTO rag_documents (doc_id, name, path, extension, char_count, chunk_count)
            VALUES ('leg_1', 'legacy.txt', 'legacy.txt', '.txt', 45, 1);
            INSERT INTO rag_chunks (chunk_id, doc_id, doc_name, chunk_index, text, embedding, metadata)
            VALUES ('leg_1_0', 'leg_1', 'legacy.txt', 0, 'OfflineMind SQLite legacy migration test.', '[0.1, 0.2]', '{}');
        """)
        conn.commit()
        conn.close()

        store = LocalVectorStore(db_path=db_path)
        docs = store.list_documents()
        assert len(docs) == 1
        assert "content_hash" in docs[0]
        hits = store.search_ranked("SQLite legacy migration", top_k=1, min_score=0.2)
        assert len(hits) == 1
        assert hits[0].doc_name == "legacy.txt"
