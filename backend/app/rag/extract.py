"""Turn an uploaded file into plain text, keeping PDF page numbers for citations."""

import io
from dataclasses import dataclass
from pathlib import PurePath

from pypdf import PdfReader
from pypdf.errors import PdfReadError

SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".md", ".markdown"}


class ExtractionError(Exception):
    """The file can't be turned into text. The message is shown to the user."""


@dataclass(frozen=True)
class Page:
    text: str
    number: int | None  # 1-based page number for PDFs, None for plain text


def file_extension(filename: str) -> str:
    return PurePath(filename).suffix.lower()


def extract_pages(filename: str, data: bytes) -> list[Page]:
    extension = file_extension(filename)
    if extension == ".pdf":
        return _extract_pdf(data)
    if extension in SUPPORTED_EXTENSIONS:
        return [Page(text=_decode_text(data), number=None)]
    raise ExtractionError(f"Unsupported file type '{extension}'. Upload PDF, TXT or Markdown files.")


def _decode_text(data: bytes) -> str:
    # utf-8-sig also strips the byte-order mark some Windows editors add.
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")  # never fails; good enough for odd legacy files


def _extract_pdf(data: bytes) -> list[Page]:
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("This PDF is password-protected.")
        pages = [Page(text=page.extract_text() or "", number=i) for i, page in enumerate(reader.pages, 1)]
    except PdfReadError as exc:
        raise ExtractionError("This file isn't a readable PDF.") from exc
    if not any(page.text.strip() for page in pages):
        raise ExtractionError("No text found in this PDF (it may be scanned images, which need OCR).")
    return pages
