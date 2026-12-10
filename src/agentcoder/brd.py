"""Extract plain text from an uploaded Business Requirements Document."""

from __future__ import annotations

import html
import io
import re
from pathlib import Path

SUPPORTED_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".pdf", ".docx", ".html", ".htm", ".json", ".yaml", ".yml", ".csv"}
MAX_BRD_BYTES = 15 * 1024 * 1024


class BRDError(ValueError):
    pass


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise BRDError("PDF support needs the 'pypdf' package") from exc
    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(p for p in pages if p)


def _docx_text(data: bytes) -> str:
    try:
        import docx
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise BRDError("Word support needs the 'python-docx' package") from exc
    document = docx.Document(io.BytesIO(data))
    blocks: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style is not None else ""
        if style.startswith("heading"):
            level = "".join(ch for ch in style if ch.isdigit()) or "1"
            blocks.append("#" * min(int(level), 6) + " " + text)
        elif "list" in style:
            blocks.append("- " + text)
        else:
            blocks.append(text)
    for table in document.tables:
        for row in table.rows:
            cells = [cell.text.strip() for cell in row.cells]
            if any(cells):
                blocks.append("| " + " | ".join(cells) + " |")
    return "\n\n".join(blocks)


def _html_text(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</h\d>|</li>", "\n", text)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    return re.sub(r"\n{3,}", "\n\n", text)


def extract_text(filename: str, data: bytes) -> str:
    if not data:
        raise BRDError("The uploaded document is empty.")
    if len(data) > MAX_BRD_BYTES:
        raise BRDError("The document is larger than 15 MB.")
    suffix = Path(filename or "brd.txt").suffix.lower()
    if suffix and suffix not in SUPPORTED_SUFFIXES:
        raise BRDError(f"Unsupported file type '{suffix}'. Use Markdown, text, PDF or Word (.docx).")
    if suffix in {".pdf", ".docx"}:
        try:
            text = _pdf_text(data) if suffix == ".pdf" else _docx_text(data)
        except BRDError:
            raise
        except Exception as exc:  # corrupt or password-protected files raise library-specific errors
            kind = "PDF" if suffix == ".pdf" else "Word document"
            raise BRDError(f"Couldn't read the {kind}: {exc}") from exc
    elif suffix in {".html", ".htm"}:
        text = _html_text(data)
    else:
        text = data.decode("utf-8-sig", errors="replace")
    text = text.replace("\r\n", "\n").strip()
    if len(text) < 20:
        raise BRDError("The document has almost no readable text. If it's a scanned PDF, paste the text instead.")
    return text
