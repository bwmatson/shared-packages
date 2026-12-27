"""Content-hash change detection, to skip rewriting a file whose content
hasn't changed. The hash is stored under "md_md5" in the file's JSON sidecar.
Hash the raw content, before any formatting."""

import hashlib
import json
from pathlib import Path


def content_md5(content: str) -> str:
    """A change-detection fingerprint, not a security hash."""
    return hashlib.md5(content.encode("utf-8")).hexdigest()


def existing_content_matches(json_path: Path, md5_hex: str) -> bool:
    if not json_path.exists():
        return False
    try:
        existing = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    return existing.get("md_md5") == md5_hex
