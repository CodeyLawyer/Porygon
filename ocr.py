"""Local OCR for scanned PDFs (crawler image only). Engine: Tesseract.

Nothing leaves the server: pages are rendered with pypdfium2 and recognised by the local
`tesseract` binary, one page at a time to keep memory low.
"""

from __future__ import annotations

import os
import re
import shutil
import time

OCR_LANGS = os.environ.get("OCR_LANGS", "deu+fra+eng")
OCR_DPI = int(os.environ.get("OCR_DPI", "200"))
OCR_MAX_PAGES = int(os.environ.get("OCR_MAX_PAGES", "120"))
OCR_PAGE_TIMEOUT = int(os.environ.get("OCR_PAGE_TIMEOUT", "90"))  # seconds per page
OCR_DOC_BUDGET = int(os.environ.get("OCR_DOC_BUDGET", "1500"))  # seconds per document
NOTICE = "[OCR-Text: automatisch erkannt, kann Fehler enthalten. Massgebend ist das Original-PDF.]"


def available() -> bool:
    """True if the tesseract binary and the Python libraries are installed (crawler image)."""
    if shutil.which("tesseract") is None:
        return False
    try:
        import pypdfium2  # noqa: F401
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return True


def ocr_pdf(data: bytes) -> str:
    """Recognise the text of a scanned PDF; returns "" if nothing usable was found."""
    import pypdfium2 as pdfium
    import pytesseract

    pdf = pdfium.PdfDocument(data)
    started = time.monotonic()
    parts: list[str] = []
    try:
        for i in range(min(len(pdf), OCR_MAX_PAGES)):
            if time.monotonic() - started > OCR_DOC_BUDGET:
                break
            page = pdf[i]
            try:
                img = page.render(scale=OCR_DPI / 72).to_pil().convert("L")  # grayscale: less memory
                text = pytesseract.image_to_string(img, lang=OCR_LANGS, timeout=OCR_PAGE_TIMEOUT)
            except RuntimeError:  # tesseract timeout on this page: skip it
                text = ""
            finally:
                page.close()
            parts.append(f"--- Seite {i + 1} ---\n{text.strip()}")
    finally:
        pdf.close()
    joined = "\n\n".join(parts)
    if len(re.findall(r"\w{3,}", re.sub(r"--- Seite \d+ ---", "", joined))) < 20:
        return ""  # too little text to be useful
    return f"{NOTICE}\n\n{joined}"
