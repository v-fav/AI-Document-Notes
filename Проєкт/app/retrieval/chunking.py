from __future__ import annotations

import re
from typing import Any


def make_chunks(pages: list[dict[str, Any]], chunk_size: int = 600, overlap: int = 100) -> list[dict[str, Any]]:
    """Split text into approximate 600-word chunks without crossing page boundaries."""
    chunks: list[dict[str, Any]] = []
    step = max(1, chunk_size - overlap)
    absolute_offset = 0
    for page_item in pages:
        text = page_item["text"]
        page = page_item.get("page")
        token_items = [
            {"token": match.group(0), "start": match.start(), "end": match.end()}
            for match in re.finditer(r"\S+", text)
        ]
        for start_i in range(0, len(token_items), step):
            group = token_items[start_i:start_i + chunk_size]
            if not group:
                break
            start_char = absolute_offset + group[0]["start"]
            end_char = absolute_offset + group[-1]["end"]
            chunk_text = " ".join(item["token"] for item in group)
            chunks.append({
                "chunk_id": f"src_{len(chunks) + 1:03d}",
                "text": chunk_text,
                "page": page,
                "start_char": start_char,
                "end_char": end_char,
            })
            if start_i + chunk_size >= len(token_items):
                break
        absolute_offset += len(text) + 2
    return chunks
