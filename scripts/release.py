"""Release orchestration script: version verification, tests, PyInstaller EXE, and Inno Setup installer."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from scripts.build import build_executable
from study_tracker.config import APP_NAME, parse_windows_version_tuple, read_app_version


def verify_tag_matches_version(tag: str) -> str:
    """Ensure a Git tag like 'v1.0' matches the authoritative version in version.txt."""
    expected = read_app_version()
    normalized = tag.strip().lstrip("vV")
    if normalized != expected:
        raise ValueError(
            f"Git tag '{tag}' (normalized '{normalized}') does not match version.txt ('{expected}')."
        )
    return expected


def find_inno_setup_compiler() -> Path | None:
    """Locate Inno Setup 6 compiler (ISCC.exe) on PATH or standard Windows install paths."""
    on_path = shutil.which("ISCC.exe") or shutil.which("iscc")
    if on_path:
        return Path(on_path)

    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Inno Setup 6" / "ISCC.exe",
        Path.home() / "AppData" / "Local" / "Programs" / "Inno Setup 6" / "ISCC.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def build_installer(iscc_path: Path | None = None) -> Path:
    """Compile installer/setup.iss with Inno Setup 6 and return the generated setup EXE path."""
    compiler = iscc_path or find_inno_setup_compiler()
    if compiler is None:
        raise FileNotFoundError(
            "Inno Setup 6 (ISCC.exe) was not found. Install Inno Setup 6 to compile installer/setup.iss."
        )

    version = read_app_version()
    win_version = ".".join(str(x) for x in parse_windows_version_tuple(version))
    iss_path = ROOT_DIR / "installer" / "setup.iss"
    releases_dir = ROOT_DIR / "releases"
    releases_dir.mkdir(parents=True, exist_ok=True)
    output_setup = releases_dir / f"{APP_NAME}-Setup.exe"

    exe_path = ROOT_DIR / "dist" / f"{APP_NAME}.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"PyInstaller executable missing before installer step: {exe_path}")

    cmd = [
        str(compiler),
        f"/DAppVersion={version}",
        f"/DAppWinVersion={win_version}",
        str(iss_path),
    ]
    print(f"Building installer for {APP_NAME} v{version} ({win_version})...")
    subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)

    if not output_setup.exists() or output_setup.stat().st_size == 0:
        raise RuntimeError(f"Expected installer was not generated: {output_setup}")

    print(f"Installer succeeded: {output_setup} ({output_setup.stat().st_size:,} bytes)")
    return output_setup


def run_tests() -> None:
    """Run the full pytest suite."""
    subprocess.run([sys.executable, "-m", "pytest", "-v"], cwd=str(ROOT_DIR), check=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run tests, build EXE, and compile Windows installer.")
    parser.add_argument("--verify-tag", help="Verify Git tag (e.g. v1.0) matches version.txt and exit.")
    parser.add_argument("--skip-tests", action="store_true", help="Skip pytest execution.")
    parser.add_argument("--skip-exe", action="store_true", help="Skip PyInstaller EXE build.")
    parser.add_argument("--skip-installer", action="store_true", help="Skip Inno Setup installer build.")
    args = parser.parse_args(argv)

    if args.verify_tag:
        matched = verify_tag_matches_version(args.verify_tag)
        print(f"Tag '{args.verify_tag}' matches version.txt ({matched}).")
        return 0

    if not args.skip_tests:
        run_tests()
    if not args.skip_exe:
        build_executable(mode="onefile", clean=True)
    if not args.skip_installer:
        build_installer()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
