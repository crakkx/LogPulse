"""Security helpers for filename sanitization, safe paths, and upload validation."""
import re
from pathlib import Path

from fastapi import HTTPException, status


SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")

BINARY_SIGNATURES = (
    b"\x7fELF",         # ELF
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"\xff\xd8\xff",    # JPEG
    b"%PDF-",           # PDF
    b"PK\x03\x04",      # ZIP
    b"\x1f\x8b\x08",    # GZIP
    b"SQLite format 3", # SQLite
)


def sanitize_filename(filename: str) -> str:
    """Strip path components and neutralize unsafe characters in uploaded filenames."""
    base = Path(filename or "upload.log").name.strip()
    base = base.replace("\x00", "")
    cleaned = SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = "uploaded.log"
    return cleaned[:180]


def safe_join(base_dir: Path, filename: str) -> Path:
    """Resolve child path under base_dir and guarantee no path traversal escapes it."""
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / Path(filename).name).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid file path outside permitted storage directory.",
        )
    return candidate


def validate_text_log_sample(sample: bytes, filename: str) -> None:
    """Reject empty files and binary executables/archives disguised as logs."""
    if not sample:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Uploaded file '{filename}' is empty.",
        )
    for sig in BINARY_SIGNATURES:
        if sample.startswith(sig):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unsupported binary file '{filename}'. Please upload a plain-text or JSON-lines log file.",
            )
    if b"\x00" in sample:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File '{filename}' contains binary NUL bytes and cannot be ingested as text logs.",
        )
