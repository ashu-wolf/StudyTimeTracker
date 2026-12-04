"""Tests for centralized version management, bundled resource resolution, and packaging scripts."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.build import build_version_info_text
from scripts.release import verify_tag_matches_version
from study_tracker import __version__
from study_tracker.config import parse_windows_version_tuple, read_app_version, resource_path


def test_version_reads_from_version_txt() -> None:
    expected = Path("version.txt").read_text(encoding="utf-8").strip()
    version = read_app_version()
    assert expected != ""
    assert version == expected
    assert __version__ == expected
    assert parse_windows_version_tuple("1.0") == (1, 0, 0, 0)
    assert parse_windows_version_tuple("v2.3.4") == (2, 3, 4, 0)


def test_bundled_resources_resolve() -> None:
    assert resource_path("version.txt").exists()
    assert resource_path("study_tracker/db/schema.sql").exists()
    assert resource_path("assets/icons/app.ico").exists()


def test_build_version_info_contains_central_version() -> None:
    info = build_version_info_text("1.0")
    assert "(1, 0, 0, 0)" in info
    assert "StudyTimeTracker.exe" in info
    assert "StringStruct('ProductVersion', '1.0')" in info


def test_verify_tag_matches_version_txt() -> None:
    expected = read_app_version()
    assert verify_tag_matches_version(f"v{expected}") == expected
    with pytest.raises(ValueError):
        verify_tag_matches_version("v9.9.9")
