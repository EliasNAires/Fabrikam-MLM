import re
import unicodedata
import zipfile
from io import BytesIO

_UNSAFE_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_WHITESPACE_RE = re.compile(r"\s+")


def sanitize_filename_stem(name: str, fallback: str = "Candidate") -> str:
    """Produce a cross-platform safe filename stem from a candidate or position name."""
    normalized = unicodedata.normalize("NFKC", name or "").strip()
    cleaned = _UNSAFE_CHARS_RE.sub(" ", normalized)
    cleaned = cleaned.replace("..", " ")
    cleaned = _WHITESPACE_RE.sub("_", cleaned).strip("._")
    if len(cleaned) > 100:
        cleaned = cleaned[:100].rstrip("._")
    return cleaned or fallback


def safe_docx_filename(full_name: str) -> str:
    return f"{sanitize_filename_stem(full_name)}.docx"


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
