"""Map a URL to a file path (host, then path segments, then a sorted query
suffix), with atomic writes and deletion or moving of a URL's files."""

import os
import re
import uuid
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

_UNSAFE_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')

_MAX_QUERY_SUFFIX_LEN = 150


def sanitize_segment(segment: str) -> str:
    segment = unquote(segment)
    segment = _UNSAFE_CHARS.sub("_", segment).strip()
    return segment or "_"


def path_for_url(url: str) -> Path:
    parsed = urlparse(url)
    hostname = (parsed.hostname or "unknown-host").lower()
    raw_path = parsed.path or "/"
    segments = [s for s in raw_path.split("/") if s]

    if raw_path.endswith("/") or not segments:
        dir_segments, filename = segments, "index"
    else:
        dir_segments, filename = segments[:-1], segments[-1]

    dir_segments = [sanitize_segment(s) for s in dir_segments]
    filename = sanitize_segment(filename)
    if parsed.query:
        pairs = sorted(parse_qsl(parsed.query, keep_blank_values=True))
        query_suffix = "-".join(f"{sanitize_segment(k)}_{sanitize_segment(v)}" for k, v in pairs)
        filename += "-query-" + query_suffix[:_MAX_QUERY_SUFFIX_LEN]
    return Path(hostname, *dir_segments, filename)


def atomic_write_text(path: Path, content: str, *, encoding: str = "utf-8") -> None:
    """Write through a temporary file and os.replace, creating parent folders, so a
    reader never sees a partial file. Not a lock: the last writer wins."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        tmp_path.write_text(content, encoding=encoding)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def delete_page_files(base_dir: Path, url: str, suffixes: list[str]) -> bool:
    """Delete this URL's files with these suffixes; False if there were none."""
    base_path = base_dir / path_for_url(url)
    removed_any = False
    for suffix in suffixes:
        path = base_path.with_suffix(suffix)
        if path.exists():
            path.unlink()
            removed_any = True
    return removed_any


def move_page_files(src_dir: Path, dest_dir: Path, url: str, suffixes: list[str]) -> bool:
    """Move this URL's files with these suffixes to the same relative path under
    `dest_dir`; False if there were none."""
    src_path = src_dir / path_for_url(url)
    dest_path = dest_dir / path_for_url(url)
    moved_any = False
    for suffix in suffixes:
        src = src_path.with_suffix(suffix)
        if src.exists():
            dest = dest_path.with_suffix(suffix)
            dest.parent.mkdir(parents=True, exist_ok=True)
            src.replace(dest)
            moved_any = True
    return moved_any
