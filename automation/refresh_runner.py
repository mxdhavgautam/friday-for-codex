#!/usr/bin/env python3
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs"
CACHE_DIR = ROOT / "cache"
CACHE_ROOT = ROOT / ".cache"
LOCK_PATH = CACHE_DIR / "refresh.lock"
MANIFEST_PATH = CACHE_DIR / "latest_briefing.json"
WAKE_BRIEFING = ROOT / "wake_briefing.py"
WORKSPACE_DEFAULT = ROOT.parent
VENV_PYTHON = ROOT / ".venv-coqui" / "bin" / "python"
REFRESH_TIMEOUT_SECONDS = 900
MIN_REFRESH_AGE_SECONDS = 25 * 60


def ensure_dirs() -> None:
    LOG_DIR.mkdir(exist_ok=True)
    CACHE_DIR.mkdir(exist_ok=True)
    CACHE_ROOT.mkdir(exist_ok=True)
    (CACHE_ROOT / "pip").mkdir(exist_ok=True)
    (CACHE_ROOT / "huggingface").mkdir(exist_ok=True)
    (CACHE_ROOT / "xdg").mkdir(exist_ok=True)
    (CACHE_ROOT / "torchinductor").mkdir(exist_ok=True)
    (ROOT / "tmp").mkdir(exist_ok=True)


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def preferred_path() -> str:
    pieces = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ]
    existing = os.environ.get("PATH", "")
    if existing:
        pieces.append(existing)
    return ":".join(dict.fromkeys(piece for piece in pieces if piece))


def log_line(message: str) -> None:
    ensure_dirs()
    with (LOG_DIR / "refresh-runner.log").open("a", encoding="utf-8") as handle:
        handle.write(f"[{timestamp()}] {message}\n")


def require_binary(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(f"Missing required binary in PATH: {name}")


def cache_is_recent_enough() -> bool:
    if not MANIFEST_PATH.exists():
        return False
    try:
        payload = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return False
    generated_at = payload.get("generated_at")
    audio_files = payload.get("audio_files")
    if not isinstance(generated_at, str) or not isinstance(audio_files, list) or not audio_files:
        return False
    try:
        generated = datetime.fromisoformat(generated_at)
    except ValueError:
        return False
    if generated.tzinfo is None:
        generated = generated.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - generated.astimezone(timezone.utc)).total_seconds()
    if age_seconds < 0:
        return False
    if age_seconds > MIN_REFRESH_AGE_SECONDS:
        return False
    return all(Path(path).exists() for path in audio_files)


def run_refresh() -> int:
    ensure_dirs()
    env = os.environ.copy()
    env["PATH"] = preferred_path()
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("TMPDIR", str(ROOT / "tmp"))
    env.setdefault("PIP_CACHE_DIR", str(CACHE_ROOT / "pip"))
    env.setdefault("HF_HOME", str(CACHE_ROOT / "huggingface"))
    env.setdefault("XDG_CACHE_HOME", str(CACHE_ROOT / "xdg"))
    env.setdefault("TORCHINDUCTOR_CACHE_DIR", str(CACHE_ROOT / "torchinductor"))

    if not VENV_PYTHON.exists():
        raise SystemExit(f"Missing virtualenv python: {VENV_PYTHON}")
    if not WAKE_BRIEFING.exists():
        raise SystemExit(f"Missing wake briefing runner: {WAKE_BRIEFING}")

    require_binary("codex")
    if cache_is_recent_enough():
        log_line("Skipped refresh because the cached briefing is still fresh.")
        return 0

    with LOCK_PATH.open("w", encoding="utf-8") as lock_handle:
        try:
            fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log_line("Skipped refresh because another refresh is already running.")
            return 0
        cmd = [
            str(VENV_PYTHON),
            str(WAKE_BRIEFING),
            "--refresh-only",
            "--workspace",
            str(WORKSPACE_DEFAULT),
        ]
        log_line(f"Starting refresh with command: {' '.join(cmd)}")
        try:
            result = subprocess.run(
                cmd,
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                timeout=REFRESH_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            log_line(f"Refresh timed out after {REFRESH_TIMEOUT_SECONDS} seconds.")
            return 124

        if result.stdout.strip():
            log_line(f"stdout: {result.stdout.strip()}")
        if result.stderr.strip():
            log_line(f"stderr: {result.stderr.strip()}")
        if result.returncode != 0:
            log_line(f"Refresh failed with exit code {result.returncode}")
        else:
            log_line("Refresh completed successfully.")
        return result.returncode


def main() -> None:
    try:
        raise SystemExit(run_refresh())
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover - defensive runner guard
        log_line(f"Unexpected runner failure: {exc}")
        raise


if __name__ == "__main__":
    main()
