import re
import unicodedata
import zipfile
from collections.abc import Sequence
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import quote

_UNSAFE_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_RESERVED_STEMS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)
_MAX_STEM_BYTES = 100
_ASCII_FALLBACK_TRANSLATIONS = str.maketrans(
    {
        "Ł": "L",
        "ł": "l",
        "Ø": "O",
        "ø": "o",
        "Đ": "D",
        "đ": "d",
        "ß": "ss",
        "Æ": "AE",
        "æ": "ae",
        "Œ": "OE",
        "œ": "oe",
    }
)


def _trim_utf8_bytes(value: str, max_bytes: int) -> str:
    if len(value.encode("utf-8")) <= max_bytes:
        return value
    chars: list[str] = []
    used = 0
    for ch in value:
        size = len(ch.encode("utf-8"))
        if used + size > max_bytes:
            break
        chars.append(ch)
        used += size
    return "".join(chars).rstrip("._")


def sanitize_filename_stem(name: str, fallback: str = "Candidate") -> str:
    """Produce a cross-platform safe filename stem from a candidate or position name."""
    normalized = unicodedata.normalize("NFKC", name or "").strip()
    cleaned = _UNSAFE_CHARS_RE.sub(" ", normalized)
    cleaned = cleaned.replace("..", " ")
    cleaned = _WHITESPACE_RE.sub("_", cleaned).strip("._")
    cleaned = _trim_utf8_bytes(cleaned, _MAX_STEM_BYTES)
    if cleaned.lower() in _WINDOWS_RESERVED_STEMS:
        cleaned = f"{cleaned}_"
    return cleaned or fallback


def safe_docx_filename(full_name: str) -> str:
    return f"{sanitize_filename_stem(full_name)}.docx"


def disambiguated_docx_filename[T](
    target_id: T,
    ordered_candidates: Sequence[tuple[T, str]],
    fallback_full_name: str,
) -> str:
    """Return a case-insensitively disambiguated .docx filename matching ZIP export ordering."""
    used_lower: set[str] = set()
    for cid, full_name in ordered_candidates:
        stem = sanitize_filename_stem(full_name)
        candidate_name = f"{stem}.docx"
        suffix = 2
        while candidate_name.lower() in used_lower:
            candidate_name = f"{stem}_{suffix}.docx"
            suffix += 1
        used_lower.add(candidate_name.lower())
        if cid == target_id:
            return candidate_name
    return safe_docx_filename(fallback_full_name)


def _ascii_fallback_filename(filename: str, fallback_stem: str = "report") -> str:
    path = PurePosixPath(filename)
    stem = path.stem.translate(_ASCII_FALLBACK_TRANSLATIONS)
    decomposed = unicodedata.normalize("NFKD", stem)
    ascii_only = decomposed.encode("ascii", "ignore").decode("ascii")
    safe_stem = sanitize_filename_stem(ascii_only, fallback=fallback_stem)
    suffix = path.suffix.encode("ascii", "ignore").decode("ascii")
    return f"{safe_stem}{suffix}"


def content_disposition_attachment(filename: str) -> str:
    """Return an RFC 6266 / RFC 5987 Content-Disposition header safe for HTTP/1.1."""
    clean_name = _UNSAFE_CHARS_RE.sub("_", filename).replace('"', "_")
    try:
        clean_name.encode("ascii")
    except UnicodeEncodeError:
        ascii_fallback = _ascii_fallback_filename(clean_name)
        encoded = quote(clean_name, safe="._-")
        return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'
    return f'attachment; filename="{clean_name}"'


def build_reports_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """Build a ZIP archive of (full_name, docx_bytes) with case-insensitive deduplicated names."""
    buf = BytesIO()
    used_lower: set[str] = set()

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for full_name, docx_bytes in entries:
            stem = sanitize_filename_stem(full_name)
            candidate_name = f"{stem}.docx"
            suffix = 2
            while candidate_name.lower() in used_lower:
                candidate_name = f"{stem}_{suffix}.docx"
                suffix += 1
            used_lower.add(candidate_name.lower())
            zf.writestr(candidate_name, docx_bytes)

    return buf.getvalue()
