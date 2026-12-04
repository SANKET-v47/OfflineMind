"""Text chunker with overlapping sliding window and semantic boundary awareness."""

from __future__ import annotations
import re
from typing import List, Dict, Any, Optional, Tuple


class TextChunker:
    """Splits long text into contextual chunks suitable for vector retrieval."""

    def __init__(self, chunk_size: int = 500, chunk_overlap: int = 100):
        if chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer")
        if chunk_overlap < 0:
            raise ValueError("chunk_overlap must be non-negative")
        if chunk_overlap >= chunk_size:
            raise ValueError("chunk_overlap must be strictly less than chunk_size")
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def _tail_overlap(self, text: str) -> str:
        if self.chunk_overlap <= 0 or not text:
            return ""
        return text[-self.chunk_overlap:]

    def _append_long_segment(
        self,
        segment: str,
        chunks: List[Dict[str, Any]],
        chunk_index: int,
        metadata: Optional[Dict[str, Any]],
    ) -> Tuple[str, int]:
        """Splits a segment exceeding chunk_size into bounded sliding-window chunks."""
        stride = self.chunk_size - self.chunk_overlap
        pos = 0
        while len(segment) - pos > self.chunk_size:
            piece = segment[pos:pos + self.chunk_size].strip()
            if piece:
                chunks.append(self._create_chunk(piece, chunk_index, metadata))
                chunk_index += 1
            pos += stride
        return segment[pos:].strip(), chunk_index

    def chunk_text(self, text: str, metadata: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Splits text into chunks preserving sentence/paragraph boundaries."""
        clean_text = text.strip()
        if not clean_text:
            return []

        # Split into paragraphs first
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", clean_text) if p.strip()]
        chunks: List[Dict[str, Any]] = []

        current_chunk = ""
        chunk_index = 0

        for p in paragraphs:
            # If paragraph itself is too large, split by sentences
            if len(p) > self.chunk_size:
                sentences = re.split(r"(?<=[.!?])\s+", p)
                for s in sentences:
                    if not s:
                        continue
                    if current_chunk and len(current_chunk) + len(s) + 1 <= self.chunk_size:
                        current_chunk = f"{current_chunk} {s}".strip()
                    elif not current_chunk and len(s) <= self.chunk_size:
                        current_chunk = s
                    else:
                        if current_chunk:
                            chunks.append(self._create_chunk(current_chunk, chunk_index, metadata))
                            chunk_index += 1
                            overlap = self._tail_overlap(current_chunk)
                            candidate = f"{overlap} {s}".strip() if overlap else s
                        else:
                            candidate = s

                        if len(candidate) > self.chunk_size:
                            if current_chunk and len(s) <= self.chunk_size:
                                current_chunk = s
                            else:
                                current_chunk, chunk_index = self._append_long_segment(
                                    candidate, chunks, chunk_index, metadata
                                )
                        else:
                            current_chunk = candidate
            else:
                if current_chunk and len(current_chunk) + len(p) + 2 <= self.chunk_size:
                    current_chunk = f"{current_chunk}\n\n{p}".strip()
                elif not current_chunk:
                    current_chunk = p
                else:
                    chunks.append(self._create_chunk(current_chunk, chunk_index, metadata))
                    chunk_index += 1
                    overlap = self._tail_overlap(current_chunk)
                    candidate = f"{overlap}\n\n{p}".strip() if overlap else p
                    current_chunk = candidate if len(candidate) <= self.chunk_size else p

        if current_chunk.strip():
            chunks.append(self._create_chunk(current_chunk.strip(), chunk_index, metadata))

        return chunks

    def _create_chunk(self, text: str, index: int, metadata: Dict[str, Any] = None) -> Dict[str, Any]:
        chunk_data = {
            "chunk_id": f"chunk_{index}",
            "chunk_index": index,
            "text": text.strip(),
            "char_count": len(text.strip()),
        }
        if metadata:
            chunk_data.update(metadata)
        return chunk_data
