import zipfile
from io import BytesIO

from app.services.zip_export import (
    build_reports_zip,
    content_disposition_attachment,
    disambiguated_docx_filename,
    safe_docx_filename,
    sanitize_filename_stem,
)


def test_sanitize_filename_stem_strips_unsafe_characters_and_traversal() -> None:
    assert sanitize_filename_stem("Henrik Dahl") == "Henrik_Dahl"
    assert sanitize_filename_stem("  ../../Henrik:Dahl*  ") == "Henrik_Dahl"
    assert sanitize_filename_stem("Henrik\x7fDahl") == "Henrik_Dahl"
    assert sanitize_filename_stem("///...") == "Candidate"
    assert sanitize_filename_stem("", fallback="Position") == "Position"
    # Reserved Windows device basenames are escaped case-insensitively
    assert sanitize_filename_stem("CON") == "CON_"
    assert sanitize_filename_stem("nul") == "nul_"
    assert sanitize_filename_stem("COM1") == "COM1_"
    # Multibyte UTF-8 stems stay within 100 bytes so filenames remain <= 255 bytes on all OSes
    cjk_stem = sanitize_filename_stem("山田" * 60)
    assert len(cjk_stem.encode("utf-8")) <= 100
    assert cjk_stem.startswith("山田")


def test_safe_docx_filename_and_case_insensitive_zip_deduplication() -> None:
    assert safe_docx_filename("Ana Paz") == "Ana_Paz.docx"

    zip_bytes = build_reports_zip(
        [
            ("Henrik Dahl", b"doc-1"),
            ("henrik dahl", b"doc-2"),
            ("HENRIK DAHL", b"doc-3"),
        ]
    )
    with zipfile.ZipFile(BytesIO(zip_bytes)) as zf:
        assert zf.namelist() == [
            "Henrik_Dahl.docx",
            "henrik_dahl_2.docx",
            "HENRIK_DAHL_3.docx",
        ]
        assert zf.read("Henrik_Dahl.docx") == b"doc-1"
        assert zf.read("henrik_dahl_2.docx") == b"doc-2"
        assert zf.read("HENRIK_DAHL_3.docx") == b"doc-3"


def test_content_disposition_attachment_handles_ascii_and_non_latin1_unicode() -> None:
    assert (
        content_disposition_attachment("Henrik_Dahl.docx")
        == 'attachment; filename="Henrik_Dahl.docx"'
    )

    polish = content_disposition_attachment("Łukasz_Nowak.docx")
    # Must always be strictly ASCII/latin-1 safe for HTTP headers
    polish.encode("ascii")
    assert 'filename="Lukasz_Nowak.docx"' in polish
    assert "filename*=UTF-8''%C5%81ukasz_Nowak.docx" in polish

    czech = content_disposition_attachment("Tomáš_Černý.docx")
    czech.encode("ascii")
    assert 'filename="Tomas_Cerny.docx"' in czech
    assert "filename*=UTF-8''Tom%C3%A1%C5%A1_%C4%8Cern%C3%BD.docx" in czech

    # Purely non-Latin script still yields a valid ASCII fallback with preserved extension
    non_latin = content_disposition_attachment("山田_太郎.docx")
    non_latin.encode("ascii")
    assert 'filename="report.docx"' in non_latin
    assert "filename*=UTF-8''" in non_latin


def test_disambiguated_docx_filename_matches_zip_export_ordering() -> None:
    siblings = [
        ("c1", "Henrik Dahl"),
        ("c2", "Ana Paz"),
        ("c3", "henrik dahl"),
        ("c4", "HENRIK DAHL"),
    ]
    assert disambiguated_docx_filename("c1", siblings, "Henrik Dahl") == "Henrik_Dahl.docx"
    assert disambiguated_docx_filename("c2", siblings, "Ana Paz") == "Ana_Paz.docx"
    assert disambiguated_docx_filename("c3", siblings, "henrik dahl") == "henrik_dahl_2.docx"
    assert disambiguated_docx_filename("c4", siblings, "HENRIK DAHL") == "HENRIK_DAHL_3.docx"
