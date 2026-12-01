"""Multi-format document text extractor supporting TXT, Markdown, Code, PDF, and DOCX."""

from __future__ import annotations
import logging
import re
import zlib
from pathlib import Path
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

TEXT_EXTENSIONS = {
    ".txt", ".md", ".py", ".json", ".csv", ".yaml", ".yml",
    ".html", ".htm", ".rst", ".sql", ".log", ".ini", ".toml", ".xml",
}

BINARY_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".svgz",
    ".exe", ".dll", ".so", ".dylib", ".bin", ".zip", ".tar", ".gz", ".7z", ".rar",
    ".mp3", ".mp4", ".wav", ".avi", ".mov", ".mkv", ".pyc", ".pyd", ".db", ".sqlite",
}

MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024  # 50 MB guard


class DocumentLoader:
    """Extracts raw text and metadata from local files safely."""

    @classmethod
    def load(cls, file_path: Path | str) -> Dict[str, Any]:
        path = Path(file_path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"File not found: {path}")
        if not path.is_file():
            raise ValueError(f"Path is not a regular file: {path}")

        file_size = path.stat().st_size
        if file_size > MAX_FILE_SIZE_BYTES:
            raise ValueError(f"File '{path.name}' exceeds maximum supported size ({MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB).")

        ext = path.suffix.lower()
        if ext in BINARY_EXTENSIONS:
            raise ValueError(f"Unsupported binary file format: {ext}")

        if ext in TEXT_EXTENSIONS:
            text = cls._load_text(path)
        elif ext == ".pdf":
            text = cls._load_pdf(path)
        elif ext == ".docx":
            text = cls._load_docx(path)
        else:
            # Verify unknown extension is valid UTF-8 plain text (not binary data)
            text = cls._load_strict_text(path, ext)

        return {
            "file_path": str(path),
            "file_name": path.name,
            "extension": ext,
            "text": text,
            "char_count": len(text),
        }

    @staticmethod
    def _load_text(path: Path) -> str:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()

    @staticmethod
    def _load_strict_text(path: Path, ext: str) -> str:
        with open(path, "rb") as f:
            raw = f.read()
        if b"\x00" in raw[:4096]:
            raise ValueError(f"Unsupported binary file format: {ext or 'unknown'}")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as e:
            raise ValueError(f"Unsupported or non-UTF-8 file format '{ext or 'unknown'}': {e}") from e

    @staticmethod
    def _extract_pdf_strings(data: bytes) -> List[str]:
        """Extracts readable parenthesized PDF literal strings from uncompressed PDF content."""
        blocks = re.findall(rb"\(([^\r\n()\\]{3,}(?:\\.[^\r\n()\\]*)*)\)", data)
        extracted: List[str] = []
        for b in blocks:
            decoded = b.decode("latin-1", errors="ignore")
            decoded = decoded.replace(r"\(", "(").replace(r"\)", ")").replace(r"\\", "\\")
            if any(ch.isalpha() for ch in decoded):
                extracted.append(decoded.strip())
        return extracted

    @classmethod
    def _load_pdf(cls, path: Path) -> str:
        # Try pypdf or PyPDF2 if installed
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(str(path))
                pages = [page.extract_text() or "" for page in reader.pages]
                joined = "\n\n".join(p for p in pages if p.strip())
                if joined.strip():
                    return joined
            except ImportError:
                continue
            except Exception as e:
                raise ValueError(f"Failed to read PDF '{path.name}': {e}") from e

        # Lightweight stdlib fallback: scan uncompressed & FlateDecode streams
        with open(path, "rb") as f:
            content = f.read()

        if not content.lstrip().startswith(b"%PDF"):
            raise ValueError(f"Invalid or corrupted PDF file: '{path.name}'")

        text_parts: List[str] = []
        # 1. Decompress FlateDecode streams if present
        for stream_match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", content, re.DOTALL):
            stream_bytes = stream_match.group(1)
            try:
                decompressed = zlib.decompress(stream_bytes)
                text_parts.extend(cls._extract_pdf_strings(decompressed))
            except Exception:
                text_parts.extend(cls._extract_pdf_strings(stream_bytes))

        # 2. Also scan top-level uncompressed content if streams yielded nothing
        if not text_parts:
            text_parts.extend(cls._extract_pdf_strings(content))

        extracted_text = "\n".join(text_parts).strip()
        if not extracted_text:
            raise ValueError(
                f"Could not extract readable text from PDF '{path.name}' "
                "(file may be scanned/encrypted or corrupted; install pypdf for full PDF support)."
            )
        return extracted_text

    @staticmethod
    def _load_docx(path: Path) -> str:
        try:
            import docx
            doc = docx.Document(str(path))
            text = "\n".join([p.text for p in doc.paragraphs if p.text.strip()])
            if not text.strip():
                raise ValueError(f"No extractable text found in DOCX '{path.name}'.")
            return text
        except ImportError:
            pass
        except Exception as e:
            raise ValueError(f"Failed to read DOCX '{path.name}': {e}") from e

        # DOCX is a zip archive containing word/document.xml
        try:
            import zipfile
            import xml.etree.ElementTree as ET
            with zipfile.ZipFile(str(path), "r") as z:
                if "word/document.xml" not in z.namelist():
                    raise ValueError(f"Invalid DOCX structure in '{path.name}': missing word/document.xml")
                xml_content = z.read("word/document.xml")

            root = ET.fromstring(xml_content)
            paragraphs: List[str] = []
            for elem in root.iter():
                if elem.tag.endswith("}p") or elem.tag == "p":
                    runs = [node.text for node in elem.iter() if (node.tag.endswith("}t") or node.tag == "t") and node.text]
                    para_text = "".join(runs).strip()
                    if para_text:
                        paragraphs.append(para_text)

            if not paragraphs:
                texts = [node.text for node in root.iter() if node.text and node.text.strip()]
                result = " ".join(texts).strip()
            else:
                result = "\n".join(paragraphs).strip()

            if not result:
                raise ValueError(f"No extractable text found in DOCX '{path.name}'.")
            return result
        except ValueError:
            raise
        except Exception as e:
            logger.warning("DOCX extraction failed for '%s': %s", path.name, e)
            raise ValueError(f"Failed to extract text from DOCX '{path.name}': {e}") from e
