from pathlib import Path
from unittest.mock import patch

import pytest
from shared.paths import atomic_write_text, delete_page_files, move_page_files, path_for_url


def test_move_page_files_relocates_existing_suffixes_preserving_url_path(tmp_path: Path):
    src_dir = tmp_path / "cache"
    dest_dir = tmp_path / "flagged"
    url = "https://example.com/scene/1"
    base = src_dir / path_for_url(url)
    base.parent.mkdir(parents=True)
    base.with_suffix(".html").write_text("<html></html>")
    base.with_suffix(".json").write_text("{}")

    moved = move_page_files(src_dir, dest_dir, url, [".html", ".json"])

    assert moved is True
    assert not base.with_suffix(".html").exists()
    assert not base.with_suffix(".json").exists()
    dest_base = dest_dir / path_for_url(url)
    assert dest_base.with_suffix(".html").read_text() == "<html></html>"
    assert dest_base.with_suffix(".json").read_text() == "{}"


def test_move_page_files_returns_false_when_nothing_to_move(tmp_path: Path):
    src_dir = tmp_path / "cache"
    dest_dir = tmp_path / "flagged"
    moved = move_page_files(
        src_dir, dest_dir, "https://example.com/never-cached", [".html", ".json"]
    )
    assert moved is False
    assert not dest_dir.exists()


def test_move_page_files_only_moves_suffixes_that_exist(tmp_path: Path):
    src_dir = tmp_path / "cache"
    dest_dir = tmp_path / "flagged"
    url = "https://example.com/scene/2"
    base = src_dir / path_for_url(url)
    base.parent.mkdir(parents=True)
    base.with_suffix(".html").write_text("<html></html>")

    moved = move_page_files(src_dir, dest_dir, url, [".html", ".json"])

    assert moved is True
    dest_base = dest_dir / path_for_url(url)
    assert dest_base.with_suffix(".html").exists()
    assert not dest_base.with_suffix(".json").exists()


def test_move_page_files_does_not_affect_delete_page_files(tmp_path: Path):
    src_dir = tmp_path / "cache"
    dest_dir = tmp_path / "flagged"
    url = "https://example.com/scene/3"
    base = src_dir / path_for_url(url)
    base.parent.mkdir(parents=True)
    base.with_suffix(".html").write_text("<html></html>")

    assert move_page_files(src_dir, dest_dir, url, [".html", ".json"]) is True
    assert delete_page_files(src_dir, url, [".html", ".json"]) is False


def test_atomic_write_text_creates_parent_and_writes_content(tmp_path: Path):
    path = tmp_path / "hostname" / "section.json"
    atomic_write_text(path, '{"a": 1}')
    assert path.read_text(encoding="utf-8") == '{"a": 1}'


def test_atomic_write_text_overwrites_existing_file(tmp_path: Path):
    path = tmp_path / "section.json"
    atomic_write_text(path, "first")
    atomic_write_text(path, "second")
    assert path.read_text(encoding="utf-8") == "second"


def test_atomic_write_text_leaves_no_temp_file_behind(tmp_path: Path):
    path = tmp_path / "section.json"
    atomic_write_text(path, "content")
    assert [p.name for p in tmp_path.iterdir()] == ["section.json"]


def test_atomic_write_text_leaves_original_untouched_on_failure(tmp_path: Path):
    path = tmp_path / "section.json"
    atomic_write_text(path, "original")

    with patch("shared.paths.os.replace", side_effect=OSError("disk full")), pytest.raises(OSError):
        atomic_write_text(path, "new")

    assert path.read_text(encoding="utf-8") == "original"
    assert [p.name for p in tmp_path.iterdir()] == ["section.json"]
