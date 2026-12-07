import logging
from dataclasses import dataclass
from typing import Literal

import pymupdf

logger = logging.getLogger(__name__)

PDF_MAGIC_PREFIX = b"%PDF-"
MAX_PDF_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_BATCH_FILES = 25
MIN_TEXT_CHARS = 100
VISION_DPI = 150
MAX_VISION_PAGES = 5

PdfErrorCode = Literal["not_pdf", "too_large", "corrupt", "encrypted", "empty_pdf"]


class PdfIngestionError(Exception):
    """Structured error raised when an uploaded PDF fails pre-AI ingestion checks."""

    def __init__(self, code: PdfErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: PdfErrorCode = code
        self.message = message


@dataclass(frozen=True)
class PdfPayload:
    file_name: str
    mode: Literal["text", "vision"]
    text: str
    page_images: tuple[bytes, ...]
    page_count: int
    truncated: bool


def _open_validated_pdf(pdf_bytes: bytes, file_name: str) -> pymupdf.Document:
    if len(pdf_bytes) > MAX_PDF_BYTES:
        raise PdfIngestionError(
            code="too_large",
            message=f'"{file_name}" exceeds the 10 MB PDF size limit.',
        )
    if not pdf_bytes.startswith(PDF_MAGIC_PREFIX):
        raise PdfIngestionError(
            code="not_pdf",
            message=f'"{file_name}" is not a valid PDF file.',
        )

    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PdfIngestionError(
            code="corrupt",
            message=f'"{file_name}" is corrupted or cannot be read.',
        ) from exc

    if doc.is_encrypted or doc.needs_pass:
        doc.close()
        raise PdfIngestionError(
            code="encrypted",
            message=f'"{file_name}" is password-protected and cannot be read.',
        )

    if doc.page_count == 0:
        doc.close()
        raise PdfIngestionError(
            code="empty_pdf",
            message=f'"{file_name}" has no pages.',
        )

    return doc


def validate_pdf_bytes(pdf_bytes: bytes, file_name: str) -> int:
    """Validate PDF magic bytes, size, readability, encryption, and page count."""
    doc = _open_validated_pdf(pdf_bytes, file_name)
    try:
        return int(doc.page_count)
    finally:
        doc.close()


def _log_pdf_ingested(
    *,
    job_id: str | None,
    page_count: int,
    char_count: int,
    vision_fallback: bool,
) -> None:
    logger.info(
        "pdf_ingested",
        extra={
            "fields": {
                "event": "pdf_ingested",
                "job_id": job_id or "unknown",
                "page_count": page_count,
                "char_count": char_count,
                "vision_fallback": vision_fallback,
            }
        },
    )


def extract_pdf_payload(
    pdf_bytes: bytes,
    file_name: str,
    *,
    job_id: str | None = None,
) -> PdfPayload:
    """Extract text first; fall back to 150 DPI PNGs capped at 5 pages for scanned PDFs."""
    doc = _open_validated_pdf(pdf_bytes, file_name)
    try:
        page_count = int(doc.page_count)
        pages_text = [doc.load_page(i).get_text("text") for i in range(page_count)]
        combined_text = "\n\n".join(part.strip() for part in pages_text if part.strip()).strip()

        if len(combined_text) >= MIN_TEXT_CHARS:
            _log_pdf_ingested(
                job_id=job_id,
                page_count=page_count,
                char_count=len(combined_text),
                vision_fallback=False,
            )
            return PdfPayload(
                file_name=file_name,
                mode="text",
                text=combined_text,
                page_images=(),
                page_count=page_count,
                truncated=False,
            )

        render_count = min(page_count, MAX_VISION_PAGES)
        truncated = page_count > MAX_VISION_PAGES
        if truncated:
            logger.warning(
                "vision_fallback_truncated job_id=%s page_count=%d capped_to=%d",
                job_id or "unknown",
                page_count,
                MAX_VISION_PAGES,
            )

        images: list[bytes] = []
        for idx in range(render_count):
            page = doc.load_page(idx)
            pix = page.get_pixmap(dpi=VISION_DPI)
            images.append(bytes(pix.tobytes("png")))

        _log_pdf_ingested(
            job_id=job_id,
            page_count=page_count,
            char_count=len(combined_text),
            vision_fallback=True,
        )
        return PdfPayload(
            file_name=file_name,
            mode="vision",
            text=combined_text,
            page_images=tuple(images),
            page_count=page_count,
            truncated=truncated,
        )
    finally:
        doc.close()
