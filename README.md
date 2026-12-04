# Study Time Tracker

An offline Windows desktop application built with **Python 3.11+**, **PySide6**, and **SQLite** to track study time accurately with OS-level idle, lock, sleep, and crash-recovery protection, plus automated PyInstaller EXE and Inno Setup installer releases via GitHub Actions.

---

## Overview

Study Time Tracker records verified study sessions per user account in a local SQLite database inside `%APPDATA%\StudyTimeTracker`. Recorded session start/end timestamps and active durations are protected from manual tampering, while OS monitoring ensures away, locked, sleeping, and powered-off time is never counted.

---

## Features

- **User Accounts**: Argon2id password hashing, manual login/logout only, strict per-user data isolation, password change, offline password reset (with optional recovery key), and single active user enforcement.
- **Study Sessions**: Prompts `"What are you studying?"` after login (pick or create a subject, optional topic/notes), Start / Pause / Resume / Stop / Switch Subject / Logout, live monotonic timer, and today's total.
- **Immutable Session Timings**: Recorded start times, end times, and active durations cannot be altered manually. Users may edit session metadata (Subject, Topic, Notes) with an immutable audit history log.
- **Automatic Timeout & Windows Integration**:
  - **Idle Detection** (`GetLastInputInfo`): Warns with a countdown 60s before timeout (4 minutes for the default 5-minute limit), cancels on any input, ends the session at the **last input timestamp** (never counting the idle period), and logs out.
  - **Screen Lock & Logoff** (`WTSRegisterSessionNotification`): Ends session immediately on lock; if already idle when locked, closes at the last input time.
  - **Sleep / Hibernate / Shutdown** (`WM_POWERBROADCAST`, `WM_QUERYENDSESSION`, `WM_ENDSESSION`): Stops session immediately without counting sleep or powered-off time.
  - **Crash Recovery**: Saves a heartbeat every 30 seconds; on next launch, unfinished sessions are closed at the last heartbeat and marked `recovered`.
  - **Single Instance**: Prevents multiple copies from running concurrently (`CreateMutexW`).
  - **Privacy**: Never records keystrokes, mouse coordinates, screenshots, or window contents.
- **Reports & Projections**:
  - **Daily**: Total time, subject breakdown, session list with end reasons, daily goal progress, and past-date history.
  - **Monthly**: Total so far, subject breakdown, day-by-day bar chart, days studied, current streak, calendar/studied-day averages, standard and 7-day projections (handling 1st of month, mid-month accounts, and leap years), monthly goal progress, and hours/day needed.
- **Extra Features**: CSV exports, SQLite online backup & validated restore, configurable break reminder (default 50 min), minimize-to-tray with quit confirmation, and optional Lecture Mode (up to 60 min idle limit, off by default, resets on session end).

---

## Project Structure

```text
.
├── app.py                        # Thin application entry point
├── version.txt                   # Single authoritative version source (e.g. 1.0)
├── requirements.txt              # Runtime Python dependencies
├── requirements-dev.txt          # Development, test, and packaging dependencies
├── pyproject.toml                # Package metadata and pytest configuration
├── LICENSE                       # MIT License
├── study_tracker/
│   ├── __init__.py               # Exposes __version__ from version.txt
│   ├── main.py                   # Application bootstrap and runtime wiring
│   ├── config.py                 # App constants, AppData paths, resource_path()
│   ├── clock.py                  # SystemClock & FakeClock
│   ├── logging_setup.py          # Rotating logger (redacts passwords and notes)
│   ├── db/                       # SQLite connection, schema.sql, models, repositories, backup
│   ├── platform/                 # OS-independent interfaces + Windows API monitor + Fake monitor
│   ├── services/                 # Auth, SessionEngine, TimeSplitter, Reports, Editor, Export
│   └── ui/                       # PySide6 dark-themed UI views, dialogs, tray, and Qt signal bridge
├── assets/
│   └── icons/app.ico             # Multi-resolution Windows icon (16–256px)
├── installer/
│   └── setup.iss                 # Inno Setup 6 installer script
├── scripts/
│   ├── build.py                  # PyInstaller build script (EXE + version metadata)
│   └── release.py                # Full test + EXE + Inno Setup release orchestrator
├── tests/                        # Deterministic pytest test suite
└── .github/workflows/
    └── release.yml               # GitHub Actions CI/CD build & GitHub Release pipeline
```

---

## Prerequisites

- **OS**: Windows 10 or Windows 11 (x64)
- **Python**: Python 3.11+ (tested on Python 3.13)
- **Optional (for local installer compilation)**: [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`ISCC.exe`)

---

## Installation (End Users)

1. Download either `StudyTimeTracker-Setup.exe` (recommended installer) or `StudyTimeTracker.exe` (portable single-file executable) from the repository's **GitHub Releases** page.
2. Run `StudyTimeTracker-Setup.exe` to install with Start Menu and optional Desktop shortcuts, or run `StudyTimeTracker.exe` directly without installing Python.

User data is stored locally under:
- **Database**: `%APPDATA%\StudyTimeTracker\study_tracker.db`
- **Logs**: `%APPDATA%\StudyTimeTracker\logs\study_tracker.log`

---

## Resetting Your Password (Offline)

Study Time Tracker stores an Argon2id password hash locally and never locks you out for entering a wrong password. If you forget your password:

1. On the login screen, click **Reset Password** (or **"Forgot password? Reset it here"** below the Login button).
2. Enter your **Username**.
3. Enter your **Recovery Key** if you configured one (if you did not set a recovery key—for example, on an older account—leave **Recovery Key** blank).
4. Enter and confirm your **New Password** (minimum 8 characters), then click **Reset Password**.
5. Sign in on the **Sign In** tab using your new password.

> **Tip**: To protect your account from unauthorized local resets on a shared PC, set an optional **Recovery Key** when creating an account, or add/update one anytime from **Settings & Backup → Password & Recovery Key** while signed in.

---

## Development Setup & Running from Source

1. Create and activate a virtual environment:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
2. Install development, testing, and build dependencies:
   ```powershell
   python -m pip install --upgrade pip
   pip install -r requirements-dev.txt
   ```
3. Run the application from source:
   ```powershell
   python app.py
   ```
4. Run the automated test suite:
   ```powershell
   python -m pytest -v
   ```

---

## Dependency Management

- `requirements.txt`: Runtime-only dependencies (`PySide6`, `argon2-cffi`).
- `requirements-dev.txt`: Extends `requirements.txt` with `pytest`, `pyinstaller`, `pillow`, and `tzdata`.

Keep `requirements.txt` minimal so the packaged executable stays clean and self-contained.

---

## Local Windows EXE Generation

Build the standalone single-file executable (`dist\StudyTimeTracker.exe`) using the build script, which automatically reads `version.txt` and embeds Windows `VSVersionInfo` metadata and `assets\icons\app.ico`:

```powershell
python scripts/build.py --mode onefile
```

For a directory-based build (`dist\StudyTimeTracker\StudyTimeTracker.exe`), pass `--mode onedir`:

```powershell
python scripts/build.py --mode onedir
```

---

## Local Windows Installer Generation (Inno Setup)

With [Inno Setup 6](https://jrsoftware.org/isinfo.php) installed (`ISCC.exe` on `PATH` or in `C:\Program Files (x86)\Inno Setup 6\`), run the full release script to execute tests, build `dist\StudyTimeTracker.exe`, and compile `releases\StudyTimeTracker-Setup.exe`:

```powershell
python scripts/release.py
```

To compile only the installer after `dist\StudyTimeTracker.exe` already exists:

```powershell
python scripts/release.py --skip-tests --skip-exe
```

---

## GitHub Actions Automation

The workflow at [.github/workflows/release.yml](.github/workflows/release.yml) runs on `windows-latest`:

- **On push to `main` or manual `workflow_dispatch`**:
  1. Installs Python 3.13 and `requirements-dev.txt`.
  2. Runs `python -m pytest -v`.
  3. Builds `dist\StudyTimeTracker.exe` via `python scripts/build.py --mode onefile`.
  4. Compiles `releases\StudyTimeTracker-Setup.exe` via Inno Setup 6.
  5. Validates both files exist and uploads them as workflow artifacts.
- **On pushing a version tag (e.g. `v1.0`)**:
  - Verifies the tag matches `version.txt`.
  - Runs all build and validation steps above.
  - Creates a GitHub Release using the built-in `GITHUB_TOKEN`, generates release notes, attaches `StudyTimeTracker.exe` and `StudyTimeTracker-Setup.exe`, and preserves previous releases.

No external API keys or custom repository secrets are required.

---

## Creating a New Release

1. Update `version.txt` to the new version (for example, `1.1`).
2. Commit your changes and push to `main`:
   ```powershell
   git add .
   git commit -m "Release v1.1"
   git push origin main
   ```
3. Create and push the matching tag:
   ```powershell
   git tag v1.1
   git push origin v1.1
   ```
4. GitHub Actions automatically builds, validates, and publishes the release with `StudyTimeTracker.exe` and `StudyTimeTracker-Setup.exe`.

---

## Troubleshooting

- **PyInstaller fails with `Access is denied` on `dist\`**: Close any running `StudyTimeTracker.exe` instance (check the system tray icon -> **Quit**) before rebuilding.
- **Tag release check fails in CI**: Ensure the Git tag (e.g. `v1.0`) matches the exact string inside `version.txt` (`1.0`).
- **Missing `ISCC.exe` locally**: Install Inno Setup 6, or push to GitHub where `windows-latest` compiles `installer\setup.iss` automatically.
- **UI tests on headless systems**: Set `QT_QPA_PLATFORM=offscreen` before running `pytest` (handled automatically in `tests/test_ui_smoke.py`).
