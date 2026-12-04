"""Split text into overlapping chunks small enough to embed and to fit in a prompt.

We split on the most natural boundary available (paragraph, then line, then
sentence, then word), so a chunk rarely cuts a sentence in half. Consecutive
chunks overlap a little, so a fact that straddles a boundary still appears
whole in at least one chunk.
"""

import re
from dataclasses import dataclass

from app.rag.extract import Page

SEPARATORS = ("\n\n", "\n", ". ", " ")


@dataclass(frozen=True)
class TextChunk:
    index: int
    content: str
    page: int | None


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _split(text: str, size: int, separators: tuple[str, ...] = SEPARATORS) -> list[str]:
    """Recursively split text into pieces no longer than `size`."""
    if len(text) <= size:
        return [text]
    if not separators:  # no natural boundary left: hard cut
        return [text[i : i + size] for i in range(0, len(text), size)]
    separator, rest = separators[0], separators[1:]
    pieces: list[str] = []
    for part in text.split(separator):
        part = part.strip()
        if part:
            pieces.extend(_split(part, size, rest) if len(part) > size else [part])
    return pieces


def _merge(pieces: list[str], size: int, overlap: int) -> list[str]:
    """Greedily pack pieces into chunks, carrying the tail of each chunk into the next."""
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        candidate = f"{current} {piece}".strip() if current else piece
        if len(candidate) <= size:
            current = candidate
            continue
        if current:
            chunks.append(current)
            tail = current[-overlap:] if overlap else ""
            # Start the overlap at a word boundary so it doesn't begin mid-word.
            tail = tail[tail.find(" ") + 1 :] if " " in tail else tail
            current = f"{tail} {piece}".strip() if len(tail) + len(piece) + 1 <= size else piece
        else:
            current = piece
    if current:
        chunks.append(current)
    return chunks


def chunk_pages(pages: list[Page], size: int = 1000, overlap: int = 150) -> list[TextChunk]:
    """Chunk each page separately, so every chunk knows which page it came from."""
    if overlap >= size:
        raise ValueError("overlap must be smaller than size")
    chunks: list[TextChunk] = []
    for page in pages:
        text = _normalize(page.text)
        if not text:
            continue
        for content in _merge(_split(text, size), size, overlap):
            chunks.append(TextChunk(index=len(chunks), content=content, page=page.number))
    return chunks
