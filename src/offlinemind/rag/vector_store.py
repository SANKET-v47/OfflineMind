"""SQLite-backed vector store for local document RAG."""

from __future__ import annotations
import contextlib
import hashlib
import json
import logging
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Any

from offlinemind.rag.document_loader import DocumentLoader
from offlinemind.rag.chunker import TextChunker
from offlinemind.rag.embeddings import (
    EmbeddingProvider,
    LocalHashEmbeddingProvider,
    cosine_similarity,
    _EMBED_STOPWORDS,
)

logger = logging.getLogger(__name__)


def _compute_text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RAGSearchResult:
    """Retrieved document chunk with similarity score and metadata."""

    def __init__(
        self,
        chunk_id: str,
        doc_id: str,
        doc_name: str,
        text: str,
        score: float,
        chunk_index: int,
        metadata: Dict[str, Any],
    ):
        self.chunk_id = chunk_id
        self.doc_id = doc_id
        self.doc_name = doc_name
        self.text = text
        self.score = score
        self.chunk_index = chunk_index
        self.metadata = metadata

    def __repr__(self) -> str:
        return f"<RAGSearchResult doc='{self.doc_name}' score={self.score:.3f}>"


class LocalVectorStore:
    """Persistent embedded vector database using SQLite and deterministic embeddings."""

    def __init__(
        self,
        db_path: Path | str,
        embedding_provider: Optional[EmbeddingProvider] = None,
        chunk_size: int = 500,
        chunk_overlap: int = 100,
    ):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.embedder = embedding_provider or LocalHashEmbeddingProvider()
        self.chunker = TextChunker(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        self._init_tables()

    @contextlib.contextmanager
    def _get_conn(self):
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA busy_timeout = 10000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def close(self) -> None:
        """Closes any resources."""
        pass

    def _get_embedder_id(self) -> str:
        return getattr(self.embedder, "provider_id", self.embedder.__class__.__name__)

    def _init_tables(self) -> None:
        with self._get_conn() as conn:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS rag_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS rag_documents (
                doc_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL,
                extension TEXT,
                char_count INTEGER,
                chunk_count INTEGER,
                content_hash TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS rag_chunks (
                chunk_id TEXT PRIMARY KEY,
                doc_id TEXT NOT NULL,
                doc_name TEXT NOT NULL,
                chunk_index INTEGER NOT NULL,
                text TEXT NOT NULL,
                embedding TEXT NOT NULL,
                metadata TEXT,
                FOREIGN KEY (doc_id) REFERENCES rag_documents(doc_id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_rag_chunks_doc_id ON rag_chunks(doc_id);
            """)

            # Backward-compatible schema migration for existing databases
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(rag_documents);").fetchall()}
            if "content_hash" not in cols:
                conn.execute("ALTER TABLE rag_documents ADD COLUMN content_hash TEXT;")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_rag_docs_hash ON rag_documents(content_hash);")

            # Re-embed stored chunks automatically if embedder changed (e.g., from legacy salted hash())
            current_eid = self._get_embedder_id()
            meta_row = conn.execute("SELECT value FROM rag_meta WHERE key = 'embedder_id';").fetchone()
            stored_eid = meta_row["value"] if meta_row else None

            if stored_eid != current_eid:
                chunk_rows = conn.execute("SELECT chunk_id, text FROM rag_chunks;").fetchall()
                if chunk_rows:
                    logger.info(
                        "Migrating %d stored RAG chunks from embedder '%s' to '%s'.",
                        len(chunk_rows), stored_eid or "legacy", current_eid,
                    )
                    texts = [r["text"] for r in chunk_rows]
                    new_embs = self.embedder.embed_batch(texts)
                    for r, emb in zip(chunk_rows, new_embs):
                        conn.execute(
                            "UPDATE rag_chunks SET embedding = ? WHERE chunk_id = ?;",
                            (json.dumps(emb), r["chunk_id"]),
                        )
                conn.execute(
                    "INSERT INTO rag_meta (key, value) VALUES ('embedder_id', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value;",
                    (current_eid,),
                )

    def add_document(
        self,
        file_path: Path | str,
        metadata: Optional[Dict[str, Any]] = None,
        replace_existing: bool = False,
    ) -> str:
        """Loads, chunks, embeds, and stores a file in the vector store with deduplication."""
        loaded = DocumentLoader.load(file_path)
        meta = dict(metadata) if metadata else {}
        meta.update({
            "source_path": loaded["file_path"],
            "file_name": loaded["file_name"],
            "extension": loaded["extension"],
        })
        return self.add_text(
            text=loaded["text"],
            doc_name=loaded["file_name"],
            source_path=loaded["file_path"],
            extension=loaded["extension"],
            metadata=meta,
            replace_existing=replace_existing,
        )

    def add_text(
        self,
        text: str,
        doc_name: str,
        source_path: Optional[str] = None,
        extension: str = ".txt",
        metadata: Optional[Dict[str, Any]] = None,
        replace_existing: bool = False,
    ) -> str:
        """Chunks, embeds, and stores raw text directly with clean source attribution."""
        if not text or not text.strip():
            raise ValueError(f"No extractable text found in {doc_name}")

        clean_name = (doc_name or "Untitled Document").strip()
        clean_path = source_path or clean_name
        content_hash = _compute_text_hash(text.strip())

        with self._get_conn() as conn:
            existing = conn.execute(
                "SELECT doc_id FROM rag_documents WHERE content_hash = ? OR (path = ? AND path != '');",
                (content_hash, clean_path),
            ).fetchone()
            if existing:
                if not replace_existing:
                    logger.info("Document '%s' already indexed (doc_id=%s); skipping duplicate.", clean_name, existing["doc_id"])
                    return existing["doc_id"]
                conn.execute("DELETE FROM rag_chunks WHERE doc_id = ?;", (existing["doc_id"],))
                conn.execute("DELETE FROM rag_documents WHERE doc_id = ?;", (existing["doc_id"],))

        meta = dict(metadata) if metadata else {}
        meta.setdefault("source_path", clean_path)
        meta.setdefault("file_name", clean_name)
        meta.setdefault("extension", extension)

        chunks = self.chunker.chunk_text(text, metadata=meta)
        if not chunks:
            raise ValueError(f"No extractable text found in {clean_name}")

        doc_id = str(uuid.uuid4())
        chunk_texts = [c["text"] for c in chunks]
        embeddings = self.embedder.embed_batch(chunk_texts)

        with self._get_conn() as conn:
            conn.execute(
                """INSERT INTO rag_documents (doc_id, name, path, extension, char_count, chunk_count, content_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?);""",
                (doc_id, clean_name, clean_path, extension, len(text), len(chunks), content_hash),
            )

            for i, chunk in enumerate(chunks):
                chunk_id = f"{doc_id}_{i}"
                conn.execute(
                    """INSERT INTO rag_chunks (chunk_id, doc_id, doc_name, chunk_index, text, embedding, metadata)
                       VALUES (?, ?, ?, ?, ?, ?, ?);""",
                    (
                        chunk_id,
                        doc_id,
                        clean_name,
                        i,
                        chunk["text"],
                        json.dumps(embeddings[i]),
                        json.dumps(chunk),
                    ),
                )

        logger.info("Ingested document '%s' with %d chunks into RAG store.", clean_name, len(chunks))
        return doc_id

    @staticmethod
    def _lexical_overlap(query: str, text: str) -> float:
        q_words = [w for w in re.findall(r"[a-z0-9_]+", query.lower()) if w not in _EMBED_STOPWORDS]
        if not q_words:
            q_words = re.findall(r"[a-z0-9_]+", query.lower())
        if not q_words:
            return 0.0
        c_tokens = set(re.findall(r"[a-z0-9_]+", text.lower()))
        matches = sum(1 for w in set(q_words) if w in c_tokens)
        return matches / len(set(q_words))

    def search(
        self,
        query: str,
        top_k: int = 3,
        doc_ids: Optional[List[str]] = None,
    ) -> List[RAGSearchResult]:
        """Performs hybrid vector + lexical similarity search across stored document chunks."""
        if not query or not query.strip() or top_k <= 0:
            return []

        q_emb = self.embedder.embed_text(query)
        if not q_emb:
            return []

        with self._get_conn() as conn:
            if doc_ids:
                placeholders = ",".join("?" for _ in doc_ids)
                rows = conn.execute(
                    f"SELECT chunk_id, doc_id, doc_name, chunk_index, text, embedding, metadata "
                    f"FROM rag_chunks WHERE doc_id IN ({placeholders});",
                    tuple(doc_ids),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT chunk_id, doc_id, doc_name, chunk_index, text, embedding, metadata FROM rag_chunks;"
                ).fetchall()

        scored: List[RAGSearchResult] = []
        for r in rows:
            try:
                emb = json.loads(r["embedding"])
                cos = cosine_similarity(q_emb, emb)
                lex = self._lexical_overlap(query, r["text"])
                # Combine deterministic vector similarity with exact content-word coverage
                score = (0.75 * cos) + (0.25 * lex) if (cos > 0.0 or lex > 0.0) else cos
                score = max(-1.0, min(1.0, score))
                meta = json.loads(r["metadata"]) if r["metadata"] else {}
                scored.append(
                    RAGSearchResult(
                        chunk_id=r["chunk_id"],
                        doc_id=r["doc_id"],
                        doc_name=r["doc_name"],
                        text=r["text"],
                        score=score,
                        chunk_index=r["chunk_index"],
                        metadata=meta,
                    )
                )
            except Exception as e:
                logger.debug("Error computing similarity for chunk %s: %s", r["chunk_id"], e)

        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:top_k]

    def search_ranked(
        self,
        query: str,
        top_k: int = 3,
        min_score: float = 0.2,
        doc_ids: Optional[List[str]] = None,
    ) -> List[RAGSearchResult]:
        """Retrieves candidate chunks, ranks them by relevance, and selects best evidence above min_score."""
        if top_k <= 0:
            return []
        results = self.search(query, top_k=top_k * 2, doc_ids=doc_ids)
        filtered = [r for r in results if r.score >= min_score]
        return filtered[:top_k]

    @staticmethod
    def format_evidence_provenance(results: List[RAGSearchResult]) -> str:
        """Formats evidence with metadata (filename, chunk index, relevance score) for transparent citations."""
        if not results:
            return ""
        evidence_lines = []
        for i, r in enumerate(results):
            section_info = f"Section Chunk #{r.chunk_index + 1}"
            evidence_lines.append(
                f"[Evidence {i+1} | Source: {r.doc_name} | {section_info} | Relevance: {round(r.score, 2)}]:\n{r.text}"
            )
        return "\n\n".join(evidence_lines)

    def list_documents(self) -> List[Dict[str, Any]]:
        """Lists all ingested documents."""
        with self._get_conn() as conn:
            rows = conn.execute("SELECT * FROM rag_documents ORDER BY created_at DESC;").fetchall()
            return [dict(r) for r in rows]

    def delete_document(self, doc_id: str) -> bool:
        """Deletes a document and its associated chunks."""
        with self._get_conn() as conn:
            conn.execute("DELETE FROM rag_chunks WHERE doc_id = ?;", (doc_id,))
            cursor = conn.execute("DELETE FROM rag_documents WHERE doc_id = ?;", (doc_id,))
            return cursor.rowcount > 0

    def clear_all(self) -> None:
        """Wipes all documents and chunks from the store."""
        with self._get_conn() as conn:
            conn.execute("DELETE FROM rag_chunks;")
            conn.execute("DELETE FROM rag_documents;")
