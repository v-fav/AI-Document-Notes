from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from docx import Document as WordDocument
from pypdf import PdfReader

from app.core.config import Settings
from app.core.errors import AppError

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt"}


def extract_pages(path: Path, extension: str, settings: Settings) -> tuple[list[dict[str, Any]], int | None]:
    """Extract text while retaining page positions where the format provides them."""
    ext = extension.lower()
    pages: list[dict[str, Any]] = []
    page_count: int | None = None
    try:
        if ext == ".pdf":
            reader = PdfReader(str(path), strict=False)
            page_count = len(reader.pages)
            if page_count > settings.max_pages:
                raise AppError("page_limit", f"Документ містить {page_count} сторінок. Максимум: {settings.max_pages}.", 413)
            for index, page in enumerate(reader.pages, start=1):
                text = page.extract_text() or ""
                pages.append({"page": index, "text": _clean_text(text)})
        elif ext == ".docx":
            doc = WordDocument(str(path))
            text_parts = [p.text for p in doc.paragraphs if p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    text_parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            text = _clean_text("\n".join(text_parts))
            pages.append({"page": None, "text": text})
        elif ext == ".txt":
            try:
                text = path.read_text(encoding="utf-8-sig")
            except UnicodeDecodeError as exc:
                raise AppError("document_unreadable", "Не вдалося прочитати TXT. Збережіть файл у кодуванні UTF-8.", 422) from exc
            pages.append({"page": None, "text": _clean_text(text)})
        else:
            raise AppError("unsupported_format", "Підтримуються лише PDF, DOCX і TXT.", 415)
    except AppError:
        raise
    except Exception as exc:
        raise AppError("document_unreadable", "Не вдалося прочитати файл. Перевірте, чи він не пошкоджений.", 422) from exc

    full_text = "\n\n".join(item["text"] for item in pages if item["text"])
    if not full_text.strip():
        raise AppError("document_unreadable", "У документі не знайдено тексту. Скановані PDF без текстового шару не підтримуються.", 422)
    if len(full_text) > settings.max_text_chars:
        raise AppError("text_limit", f"Обсяг тексту перевищує {settings.max_text_chars:,} символів.", 413)
    return pages, page_count


def _clean_text(text: str) -> str:
    text = text.replace("\x00", " ").replace("\r", "\n")
    text = re.sub(r"[\t\f\v ]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
