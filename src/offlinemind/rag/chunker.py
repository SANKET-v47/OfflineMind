"""Text chunker with overlapping sliding window and semantic boundary awareness."""

from __future__ import annotations
import re
from typing import List, Dict, Any, Optional


class TextChunker:
    """Splits long text into contextual chunks strictly bounded by chunk_size."""

    def __init__(self, chunk_size: int = 500, chunk_overlap: int = 100):
        if chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer")
        if chunk_overlap < 0:
            raise ValueError("chunk_overlap must be non-negative")
        if chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be strictly less than chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def _hard_split(self, text: str) -> List[str]:
        """Splits an oversized string into overlapping pieces strictly <= chunk_size."""
        clean = text.strip()
        if not clean:
            return []
        if len(clean) <= self.chunk_size:
            return [clean]

        pieces: List[str] = []
        stride = self.chunk_size - self.chunk_overlap
        start = 0
        while start < len(clean):
            end = start + self.chunk_size
            piece = clean[start:end].strip()
            if piece:
                pieces.append(piece)
            if end >= len(clean):
                break
            start += stride
        return pieces

    def _overlap_tail(self, text: str) -> str:
        if self.chunk_overlap <= 0 or not text:
            return ""
        return text[-self.chunk_overlap:].lstrip()

    def chunk_text(self, text: str, metadata: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Splits text into chunks preserving sentence/paragraph boundaries within chunk_size."""
        if not text or not text.strip():
            return []

        clean_text = text.strip()
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean_text) if p.strip()]
        chunks: List[Dict[str, Any]] = []
        current_chunk = ""
        chunk_index = 0

        def flush_chunk(chunk_str: str) -> None:
            nonlocal chunk_index
            for piece in self._hard_split(chunk_str):
                chunks.append(self._create_chunk(piece, chunk_index, metadata))
                chunk_index += 1

        for p in paragraphs:
            if len(p) > self.chunk_size:
                sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", p) if s.strip()]
                for s in sentences:
                    if len(s) > self.chunk_size:
                        if current_chunk:
                            flush_chunk(current_chunk)
                            current_chunk = ""
                        parts = self._hard_split(s)
                        for part in parts[:-1]:
                            chunks.append(self._create_chunk(part, chunk_index, metadata))
                            chunk_index += 1
                        current_chunk = parts[-1] if parts else ""
                        continue

                    candidate = f"{current_chunk} {s}".strip() if current_chunk else s
                    if len(candidate) <= self.chunk_size:
                        current_chunk = candidate
                    else:
                        if current_chunk:
                            flush_chunk(current_chunk)
                            tail = self._overlap_tail(current_chunk)
                            combined = f"{tail} {s}".strip() if tail else s
                            current_chunk = combined if len(combined) <= self.chunk_size else s
                        else:
                            current_chunk = s
            else:
                candidate = f"{current_chunk}\n\n{p}".strip() if current_chunk else p
                if len(candidate) <= self.chunk_size:
                    current_chunk = candidate
                else:
                    if current_chunk:
                        flush_chunk(current_chunk)
                        tail = self._overlap_tail(current_chunk)
                        combined = f"{tail}\n\n{p}".strip() if tail else p
                        current_chunk = combined if len(combined) <= self.chunk_size else p
                    else:
                        current_chunk = p

        if current_chunk.strip():
            flush_chunk(current_chunk)

        return chunks

    def _create_chunk(self, text: str, index: int, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        clean = text.strip()
        chunk_data: Dict[str, Any] = {}
        if metadata:
            chunk_data.update(metadata)
        chunk_data.update({
            "chunk_id": f"chunk_{index}",
            "chunk_index": index,
            "text": clean,
            "char_count": len(clean),
        })
        return chunk_data
