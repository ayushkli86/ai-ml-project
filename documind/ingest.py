"""PDF text extraction (with OCR fallback for scanned pages) and page-aware chunking.

Every chunk keeps its page number so answers can be cited as file + page.
"""
import importlib.util
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

log = logging.getLogger("documind.ingest")

MIN_TEXT_CHARS = 20  # a page with fewer extractable characters is treated as scanned


@dataclass
class Chunk:
    page: int      # 1-based page number
    index: int     # position within the document
    text: str


def ocr_available() -> bool:
    """OCR needs the tesseract binary plus the pytesseract and pypdfium2 packages."""
    if not shutil.which("tesseract"):
        return False
    return (
        importlib.util.find_spec("pypdfium2") is not None
        and importlib.util.find_spec("pytesseract") is not None
    )


def _ocr_pages(path: Path, page_numbers: list[int], lang: str, dpi: int) -> dict[int, str]:
    """Rasterise the given 1-based pages and run Tesseract on them."""
    import pypdfium2 as pdfium
    import pytesseract

    results: dict[int, str] = {}
    pdf = pdfium.PdfDocument(str(path))
    try:
        for n in page_numbers:
            # pypdfium2 documents scale as float; its current Pylance inference treats
            # the default value (1) as int, so suppress that incorrect stub inference.
            image = pdf[n - 1].render(scale=dpi / 72).to_pil()  # pyright: ignore[reportArgumentType]
            results[n] = pytesseract.image_to_string(image, lang=lang)
    finally:
        pdf.close()
    return results


def extract_pages(path: Path, ocr: bool = False, ocr_lang: str = "eng",
                  ocr_max_pages: int = 50, ocr_dpi: int = 200,
                  max_pages: int = 500, max_chars: int = 5_000_000) -> list[tuple[int, str]]:
    """Return [(page_number, text)] for pages that contain text.

    Pages with no text layer are OCR'd when `ocr` is true and Tesseract is installed
    (at most `ocr_max_pages` pages per document, to bound CPU time).
    Raises ValueError on unreadable or encrypted PDFs.
    """
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            raise ValueError("encrypted PDFs are not supported")
        page_count = len(reader.pages)
        if max_pages < 1 or page_count > max_pages:
            raise ValueError(f"PDF has {page_count} pages; the limit is {max_pages}")
        texts: dict[int, str] = {}
        total_chars = 0
        for i, page in enumerate(reader.pages):
            page_text = page.extract_text() or ""
            total_chars += len(page_text)
            if total_chars > max_chars:
                raise ValueError(f"PDF text exceeds the {max_chars:,}-character extraction limit")
            texts[i + 1] = page_text
    except ValueError:
        raise
    except Exception as exc:  # pypdf raises many types on corrupt files
        raise ValueError(f"could not read PDF: {exc}") from exc

    if ocr:
        scanned = [n for n, t in texts.items() if len(t.strip()) < MIN_TEXT_CHARS]
        if scanned and not ocr_available():
            log.warning("%d page(s) have no text layer but OCR is unavailable (install tesseract-ocr)", len(scanned))
        elif scanned:
            if len(scanned) > ocr_max_pages:
                log.warning("OCR limited to first %d of %d scanned pages", ocr_max_pages, len(scanned))
            try:
                texts.update(_ocr_pages(path, scanned[:ocr_max_pages], ocr_lang, ocr_dpi))
            except Exception as exc:  # a bad page must not sink the whole document
                log.exception("OCR failed: %s", exc)

    return [(n, t) for n, t in sorted(texts.items()) if t.strip()]


_WS = re.compile(r"[ \t]+")
_BLANKS = re.compile(r"\n{3,}")


def clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = _WS.sub(" ", text)
    return _BLANKS.sub("\n\n", text).strip()


def chunk_text(text: str, size: int, overlap: int) -> list[str]:
    """Split text into ~size-char chunks with overlap, preferring paragraph/sentence boundaries."""
    if size <= 0 or overlap < 0 or overlap >= size:
        raise ValueError("require size > 0 and 0 <= overlap < size")
    text = clean(text)
    chunks: list[str] = []
    start, n = 0, len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            window = text[start + size // 2:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("? "), window.rfind("! "), window.rfind("\n"))
            if cut != -1:
                end = start + size // 2 + cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= n:
            break
        start = max(end - overlap, start + 1)  # always make progress
    return chunks


def chunk_pages(pages: list[tuple[int, str]], size: int, overlap: int) -> list[Chunk]:
    chunks: list[Chunk] = []
    for page_no, text in pages:
        for piece in chunk_text(text, size, overlap):
            chunks.append(Chunk(page=page_no, index=len(chunks), text=piece))
    return chunks
