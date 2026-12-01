"""Local embedding provider and deterministic vector similarity calculations."""

from __future__ import annotations
from abc import ABC, abstractmethod
import hashlib
import logging
import math
import re
from typing import List, Set
import requests

logger = logging.getLogger(__name__)

_EMBED_STOPWORDS: Set[str] = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
    "has", "have", "he", "her", "his", "how", "i", "in", "is", "it", "its",
    "me", "my", "no", "not", "of", "on", "or", "our", "she", "so", "that",
    "the", "their", "them", "they", "this", "to", "us", "was", "we", "were",
    "what", "when", "where", "which", "who", "why", "will", "with", "you", "your",
}


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    """Computes cosine similarity between two float vectors."""
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    dot = sum(a * b for a, b in zip(v1, v2))
    norm1 = math.sqrt(sum(a * a for a in v1))
    norm2 = math.sqrt(sum(b * b for b in v2))
    if norm1 == 0.0 or norm2 == 0.0:
        return 0.0
    return dot / (norm1 * norm2)


class EmbeddingProvider(ABC):
    """Abstract interface for generating text embeddings."""

    @property
    def provider_id(self) -> str:
        return self.__class__.__name__

    @abstractmethod
    def embed_text(self, text: str) -> List[float]:
        pass

    @abstractmethod
    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        pass


class LocalHashEmbeddingProvider(EmbeddingProvider):
    """Deterministic local signed feature-hashing vectorizer.

    Uses blake2b hashing (process-independent across Python restarts) with
    signed projection, stopword filtering, word unigrams/bigrams, and
    word-internal character trigrams.
    """

    def __init__(self, dimension: int = 512):
        if dimension <= 0:
            raise ValueError("dimension must be a positive integer")
        self.dimension = dimension

    @property
    def provider_id(self) -> str:
        return f"blake2b_signed_v2_{self.dimension}"

    def _hash_feature(self, feature: str) -> tuple[int, float]:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little")
        bucket = val % self.dimension
        sign = 1.0 if ((val >> 63) & 1) == 0 else -1.0
        return bucket, sign

    def embed_text(self, text: str) -> List[float]:
        vec = [0.0] * self.dimension
        if not text or not text.strip():
            return vec

        clean = text.lower().strip()
        all_words = re.findall(r"[a-z0-9_]+", clean)
        if not all_words:
            return vec

        # Filter stopwords unless everything is a stopword
        words = [w for w in all_words if w not in _EMBED_STOPWORDS]
        if not words:
            words = all_words

        # 1. Word unigrams
        for w in words:
            idx, sign = self._hash_feature(f"w:{w}")
            vec[idx] += sign * 1.0

        # 2. Word bigrams for phrase context
        for i in range(len(words) - 1):
            idx, sign = self._hash_feature(f"bg:{words[i]}_{words[i + 1]}")
            vec[idx] += sign * 0.7

        # 3. Word-internal character 3-grams (morphology/subwords without cross-word noise)
        for w in words:
            if len(w) >= 4:
                for i in range(len(w) - 2):
                    idx, sign = self._hash_feature(f"cg:{w[i:i + 3]}")
                    vec[idx] += sign * 0.25

        # Normalize to unit length
        norm = math.sqrt(sum(x * x for x in vec))
        if norm > 0.0:
            vec = [x / norm for x in vec]
        return vec

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        return [self.embed_text(t) for t in texts]


class OllamaEmbeddingProvider(EmbeddingProvider):
    """Generates embeddings using Ollama daemon if an embedding model is available."""

    def __init__(
        self,
        model_name: str = "all-minilm",
        base_url: str = "http://localhost:11434",
        fallback_dimension: int = 512,
    ):
        self.model_name = model_name
        self.base_url = base_url.rstrip("/")
        self.fallback = LocalHashEmbeddingProvider(dimension=fallback_dimension)

    @property
    def provider_id(self) -> str:
        return f"ollama:{self.model_name}"

    def embed_text(self, text: str) -> List[float]:
        if not text or not text.strip():
            return [0.0] * self.fallback.dimension
        try:
            resp = requests.post(
                f"{self.base_url}/api/embeddings",
                json={"model": self.model_name, "prompt": text},
                timeout=5.0,
            )
            if resp.status_code == 200:
                emb = resp.json().get("embedding", [])
                if isinstance(emb, list) and len(emb) > 0:
                    return [float(x) for x in emb]
        except Exception as e:
            logger.debug("Ollama embedding request failed, using local fallback: %s", e)
        return self.fallback.embed_text(text)

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        return [self.embed_text(t) for t in texts]
