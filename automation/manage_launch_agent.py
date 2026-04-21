#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
AUTOMATION_DIR = ROOT / "automation"
LOG_DIR = ROOT / "logs"
RUNNER = AUTOMATION_DIR / "refresh_runner.py"
VENV_PYTHON = ROOT / ".venv-coqui" / "bin" / "python"
LABEL = "com.fridayforcodex.refresh"
LAUNCH_AGENTS_DIR = Path.home() / "Library" / "LaunchAgents"
PLIST_PATH = LAUNCH_AGENTS_DIR / f"{LABEL}.plist"
START_INTERVAL_SECONDS = 1800


def run(cmd: list[str], check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def ensure_dirs() -> None:
    LAUNCH_AGENTS_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(exist_ok=True)


def service_target() -> str:
    return f"gui/{os.getuid()}/{LABEL}"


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


def plist_payload() -> dict[str, object]:
    return {
        "Label": LABEL,
        "ProgramArguments": [str(VENV_PYTHON), str(RUNNER)],
        "WorkingDirectory": str(ROOT),
        "RunAtLoad": True,
        "StartInterval": START_INTERVAL_SECONDS,
        "StandardOutPath": str(LOG_DIR / "launchagent.stdout.log"),
        "StandardErrorPath": str(LOG_DIR / "launchagent.stderr.log"),
        "EnvironmentVariables": {
            "PATH": preferred_path(),
            "PYTHONUNBUFFERED": "1",
        },
    }


def write_plist() -> None:
    ensure_dirs()
    with PLIST_PATH.open("wb") as handle:
        plistlib.dump(plist_payload(), handle, sort_keys=False)


def bootout_if_loaded() -> None:
    run(["launchctl", "bootout", f"gui/{os.getuid()}", str(PLIST_PATH)], check=False)


def install_agent() -> None:
    if shutil.which("launchctl") is None:
        raise SystemExit("Missing required binary: launchctl")
    if not VENV_PYTHON.exists():
        raise SystemExit(f"Missing virtualenv python: {VENV_PYTHON}")
    if not RUNNER.exists():
        raise SystemExit(f"Missing refresh runner: {RUNNER}")

    write_plist()
    bootout_if_loaded()
    run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST_PATH)])
    run(["launchctl", "enable", service_target()], check=False)


def uninstall_agent(remove_logs: bool) -> None:
    bootout_if_loaded()
    PLIST_PATH.unlink(missing_ok=True)
    if remove_logs:
        for path in LOG_DIR.glob("*"):
            path.unlink(missing_ok=True)
        try:
            LOG_DIR.rmdir()
        except OSError:
            pass


def status_text() -> str:
    lines = [
        f"label: {LABEL}",
        f"plist: {PLIST_PATH}",
        f"exists: {'yes' if PLIST_PATH.exists() else 'no'}",
        f"runner: {RUNNER}",
        f"venv_python: {VENV_PYTHON}",
    ]
    result = run(["launchctl", "print", service_target()], check=False)
    if result.returncode == 0:
        lines.append("loaded: yes")
        lines.append(result.stdout.strip())
    else:
        lines.append("loaded: no")
        stderr = result.stderr.strip() or result.stdout.strip()
        if stderr:
            lines.append(stderr)
    return "\n".join(lines)


def print_plist() -> None:
    plistlib.dump(plist_payload(), sys.stdout.buffer, sort_keys=False)


def main() -> None:
    parser = argparse.ArgumentParser(description="Install or manage the Friday for Codex LaunchAgent.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("install", help="Write and load the LaunchAgent that refreshes the cache every 30 minutes.")
    uninstall = sub.add_parser("uninstall", help="Unload and remove the LaunchAgent plist.")
    uninstall.add_argument("--remove-logs", action="store_true")
    sub.add_parser("status", help="Print current LaunchAgent status.")
    sub.add_parser("print-plist", help="Print the generated plist to stdout.")
    sub.add_parser("run-now", help="Manually trigger the LaunchAgent job immediately.")

    args = parser.parse_args()

    if args.cmd == "install":
        install_agent()
        print(status_text())
        return
    if args.cmd == "uninstall":
        uninstall_agent(remove_logs=args.remove_logs)
        print(f"Removed {PLIST_PATH}")
        return
    if args.cmd == "status":
        print(status_text())
        return
    if args.cmd == "print-plist":
        print_plist()
        return
    if args.cmd == "run-now":
        run(["launchctl", "kickstart", "-k", service_target()])
        print("Triggered refresh job.")
        return


if __name__ == "__main__":
    main()
