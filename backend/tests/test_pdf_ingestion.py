import logging

import pymupdf
import pytest

from app.services.pdf_ingestion import (
    MAX_PDF_BYTES,
    MAX_VISION_PAGES,
    PdfIngestionError,
    extract_pdf_payload,
    validate_pdf_bytes,
)


def _make_text_pdf(pages: list[str]) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def _make_blank_pages_pdf(page_count: int) -> bytes:
    doc = pymupdf.open()
    for _ in range(page_count):
        page = doc.new_page(width=200, height=200)
        page.draw_rect(pymupdf.Rect(20, 20, 180, 180), color=(0, 0, 0))
    data = doc.tobytes()
    doc.close()
    return data


def _make_encrypted_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Confidential CV content " * 10)
    data = doc.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="secret",
        owner_pw="owner-secret",
    )
    doc.close()
    return data


def test_rejects_non_pdf_magic_bytes() -> None:
    with pytest.raises(PdfIngestionError) as exc_info:
        validate_pdf_bytes(b"Not a PDF document", "notes.pdf")
    assert exc_info.value.code == "not_pdf"


def test_rejects_oversized_pdf() -> None:
    oversized = b"%PDF-1.4\n" + (b"0" * MAX_PDF_BYTES)
    with pytest.raises(PdfIngestionError) as exc_info:
        validate_pdf_bytes(oversized, "huge.pdf")
    assert exc_info.value.code == "too_large"


def test_rejects_corrupt_and_encrypted_pdfs() -> None:
    with pytest.raises(PdfIngestionError) as corrupt_exc:
        validate_pdf_bytes(b"%PDF-1.4\ncorrupted-body", "broken.pdf")
    assert corrupt_exc.value.code == "corrupt"

    with pytest.raises(PdfIngestionError) as enc_exc:
        validate_pdf_bytes(_make_encrypted_pdf(), "locked.pdf")
    assert enc_exc.value.code == "encrypted"


def test_extracts_text_first_when_text_reaches_threshold() -> None:
    cv_text = (
        "Synthetic Candidate\n"
        "Chief Operating Officer at Northwind Industrial\n"
        "Experience: Led 400-person European manufacturing division from 2019 to 2026.\n"
        "Education: MSc Industrial Engineering, Technical University."
    )
    pdf_bytes = _make_text_pdf([cv_text])

    payload = extract_pdf_payload(pdf_bytes, "synthetic_cv.pdf", job_id="job-1")

    assert payload.mode == "text"
    assert "Synthetic Candidate" in payload.text
    assert payload.page_images == ()
    assert payload.page_count == 1
    assert payload.truncated is False


def test_falls_back_to_vision_pngs_at_150_dpi_capped_at_5_pages_with_non_pii_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    scanned_pdf = _make_blank_pages_pdf(7)

    with caplog.at_level(logging.WARNING, logger="app.services.pdf_ingestion"):
        payload = extract_pdf_payload(scanned_pdf, "scanned_cv.pdf", job_id="job-scan-7")

    assert payload.mode == "vision"
    assert payload.page_count == 7
    assert payload.truncated is True
    assert len(payload.page_images) == MAX_VISION_PAGES
    for png in payload.page_images:
        assert png.startswith(b"\x89PNG\r\n\x1a\n")

    assert any(
        "job-scan-7" in record.getMessage()
        and "page_count=7" in record.getMessage()
        and f"capped_to={MAX_VISION_PAGES}" in record.getMessage()
        for record in caplog.records
    )
