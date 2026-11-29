"""Build standalone Windows executables using PyInstaller and centralized version metadata."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from study_tracker.config import APP_DISPLAY_NAME, APP_NAME, parse_windows_version_tuple, read_app_version


def build_version_info_text(version: str) -> str:
    """Generate a PyInstaller VSVersionInfo resource file from the centralized version string."""
    v_tuple = parse_windows_version_tuple(version)
    win_ver_str = ".".join(str(x) for x in v_tuple)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={v_tuple},
    prodvers={v_tuple},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '040904B0',
          [
            StringStruct('CompanyName', 'Study Time Tracker Contributors'),
            StringStruct('FileDescription', '{APP_DISPLAY_NAME}'),
            StringStruct('FileVersion', '{win_ver_str}'),
            StringStruct('InternalName', '{APP_NAME}'),
            StringStruct('LegalCopyright', 'MIT License'),
            StringStruct('OriginalFilename', '{APP_NAME}.exe'),
            StringStruct('ProductName', '{APP_DISPLAY_NAME}'),
            StringStruct('ProductVersion', '{version}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def build_executable(mode: str = "onefile", clean: bool = True) -> Path:
    """Run PyInstaller to produce dist/StudyTimeTracker.exe (onefile) or dist/StudyTimeTracker/."""
    version = read_app_version()
    build_dir = ROOT_DIR / "build"
    work_dir = build_dir / "pyinstaller_work"
    dist_dir = ROOT_DIR / "dist"
    build_dir.mkdir(parents=True, exist_ok=True)
    dist_dir.mkdir(parents=True, exist_ok=True)

    version_file = build_dir / "version_info.txt"
    version_file.write_text(build_version_info_text(version), encoding="utf-8")

    icon_path = ROOT_DIR / "assets" / "icons" / "app.ico"
    schema_path = ROOT_DIR / "study_tracker" / "db" / "schema.sql"
    version_txt = ROOT_DIR / "version.txt"
    entry_script = ROOT_DIR / "app.py"

    for required in (entry_script, schema_path, icon_path, version_txt):
        if not required.exists():
            raise FileNotFoundError(f"Required build input missing: {required}")

    if clean and work_dir.exists():
        shutil.rmtree(work_dir, ignore_errors=True)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--windowed",
        "--name",
        APP_NAME,
        "--specpath",
        str(build_dir),
        "--workpath",
        str(work_dir),
        "--distpath",
        str(dist_dir),
        "--icon",
        str(icon_path),
        "--version-file",
        str(version_file),
        "--add-data",
        f"{schema_path};study_tracker/db",
        "--add-data",
        f"{icon_path};assets/icons",
        "--add-data",
        f"{version_txt};.",
        "--collect-all",
        "argon2",
        "--hidden-import",
        "_cffi_backend",
    ]
    if clean:
        cmd.append("--clean")
    cmd.append("--onefile" if mode == "onefile" else "--onedir")
    cmd.append(str(entry_script))

    print(f"Building {APP_NAME} v{version} ({mode})...")
    subprocess.run(cmd, cwd=str(ROOT_DIR), check=True)

    output_exe = (
        dist_dir / f"{APP_NAME}.exe"
        if mode == "onefile"
        else dist_dir / APP_NAME / f"{APP_NAME}.exe"
    )
    if not output_exe.exists() or output_exe.stat().st_size == 0:
        raise RuntimeError(f"Expected executable was not generated: {output_exe}")

    print(f"Build succeeded: {output_exe} ({output_exe.stat().st_size:,} bytes)")
    return output_exe


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build StudyTimeTracker Windows executable.")
    parser.add_argument(
        "--mode",
        choices=("onefile", "onedir"),
        default="onefile",
        help="PyInstaller packaging mode (default: onefile).",
    )
    parser.add_argument(
        "--no-clean",
        action="store_true",
        help="Skip cleaning PyInstaller work cache before building.",
    )
    args = parser.parse_args(argv)
    build_executable(mode=args.mode, clean=not args.no_clean)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
