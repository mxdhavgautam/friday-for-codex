#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import platform
import plistlib
import select
import shutil
import stat
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_WAKE_PHRASE = "wake up daddy's home"
SHORTCUT_NAME = "Friday for Codex Wake"
APP_SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "FridayForCodex"
INSTALL_STATE_PATH = APP_SUPPORT_DIR / "install_state.json"
LAUNCHER_PATH = APP_SUPPORT_DIR / "friday-wake.command"
REPO_CONFIG_DIR = ROOT / "config"
REPO_CONFIG_PATH = REPO_CONFIG_DIR / "voice_activation.json"
SHORTCUT_TEMPLATE_PATH = ROOT / "assets" / "shortcuts" / f"{SHORTCUT_NAME}.shortcut"
LAUNCH_AGENT_PLIST = Path.home() / "Library" / "LaunchAgents" / "com.fridayforcodex.refresh.plist"
VOICE_CONTROL_COMMANDS_PATH = Path.home() / "Library" / "Preferences" / "com.apple.speech.recognition.AppleSpeechRecognition.CustomCommands.plist"
NOTIFICATION_SOUND = Path("/System/Library/Sounds/Glass.aiff")
DEFAULT_WAIT_SECONDS = 300
POLL_INTERVAL_SECONDS = 1.0
NOTIFY_INTERVAL_SECONDS = 5.0
VOICE_CONTROL_SCOPE = "com.apple.speech.SystemWideScope"
RUNTIME_DIR_NAMES = (
    ".venv-coqui",
    "xtts-model",
    "models",
    "out",
    "tmp",
    "cache",
    "logs",
    ".cache",
    "__pycache__",
)
EXTRA_REPO_FILES = (
    Path("config") / "voice_activation.json",
)


def fail(message: str) -> None:
    raise SystemExit(message)


def now_iso() -> str:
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


def run(cmd: list[str], *, check: bool = True, capture_output: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=check, text=True, capture_output=capture_output)


def run_osascript(script: str, *, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["osascript", "-"],
        input=script,
        text=True,
        check=check,
        capture_output=True,
    )


def run_osascript_tolerant(script: str, *, timeout_seconds: float = 5.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["osascript", "-"],
            input=script,
            text=True,
            check=False,
            capture_output=True,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired:
        return None


def print_prefixed(prefix: str, message: str) -> None:
    print(f"[voice] {prefix}{message}")


def info(message: str) -> None:
    print_prefixed("", message)


def ensure_macos_apple_silicon() -> None:
    if platform.system() != "Darwin":
        fail("Voice activation currently supports macOS only.")
    if platform.machine() != "arm64":
        fail("Voice activation currently supports Apple silicon Macs only.")


def ensure_required_binaries() -> None:
    for name in ("shortcuts", "open", "osascript"):
        if shutil.which(name) is None:
            fail(f"Missing required macOS binary: {name}")


def read_json(path: Path) -> dict[str, object] | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    return payload


def write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def install_state() -> dict[str, object] | None:
    return read_json(INSTALL_STATE_PATH)


def repo_config() -> dict[str, object] | None:
    return read_json(REPO_CONFIG_PATH)


def repo_state_payload(repo_root: Path, wake_phrase: str) -> dict[str, object]:
    return {
        "repo_root": str(repo_root),
        "wake_phrase": wake_phrase,
        "shortcut_name": SHORTCUT_NAME,
        "launcher_path": str(LAUNCHER_PATH),
        "launch_agent_plist": str(LAUNCH_AGENT_PLIST),
        "installed_at": now_iso(),
        "mode": "voice_control",
    }


def unload_launch_agent() -> None:
    launchctl = shutil.which("launchctl")
    if launchctl is None:
        return
    subprocess.run(
        [launchctl, "bootout", f"gui/{os.getuid()}", str(LAUNCH_AGENT_PLIST)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    LAUNCH_AGENT_PLIST.unlink(missing_ok=True)


def cleanup_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def cleanup_repo_artifacts(repo_root: Path) -> None:
    for name in RUNTIME_DIR_NAMES:
        cleanup_path(repo_root / name)
    for relative in EXTRA_REPO_FILES:
        cleanup_path(repo_root / relative)
    if (repo_root / "config").exists() and not any((repo_root / "config").iterdir()):
        (repo_root / "config").rmdir()
    for pycache in repo_root.rglob("__pycache__"):
        if pycache.is_dir():
            shutil.rmtree(pycache)


def cleanup_previous_install(current_repo_root: Path) -> dict[str, object]:
    previous = install_state() or {}
    previous_repo_root_raw = str(previous.get("repo_root") or "").strip()
    if not previous_repo_root_raw:
        return previous
    previous_repo_root = Path(previous_repo_root_raw).expanduser()
    if previous_repo_root == current_repo_root:
        return previous

    info(f"Detected existing install at {previous_repo_root}, cutting over to {current_repo_root}")
    unload_launch_agent()
    if previous_repo_root.exists():
        cleanup_repo_artifacts(previous_repo_root)
    LAUNCHER_PATH.unlink(missing_ok=True)
    INSTALL_STATE_PATH.unlink(missing_ok=True)
    return previous


def launcher_script(repo_root: Path) -> str:
    workspace = repo_root.parent
    app_support = APP_SUPPORT_DIR
    return f"""#!/bin/zsh
set -euo pipefail

ROOT={json.dumps(str(repo_root))}
WORKSPACE={json.dumps(str(workspace))}
APP_SUPPORT={json.dumps(str(app_support))}
LOCK_DIR="$APP_SUPPORT/wake.lock"
STAMP_FILE="$APP_SUPPORT/last_wake_started_at"
COOLDOWN_SECONDS=15
export PATH={json.dumps(preferred_path())}

mkdir -p "$APP_SUPPORT"

now_epoch="$(/bin/date +%s)"
if [[ -f "$STAMP_FILE" ]]; then
  last_epoch="$(<"$STAMP_FILE")"
  if [[ "$last_epoch" == <-> ]] && (( now_epoch - last_epoch < COOLDOWN_SECONDS )); then
    exit 0
  fi
fi

if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  if [[ -r "$LOCK_DIR/pid" ]]; then
    existing_pid="$(<"$LOCK_DIR/pid")"
    if [[ "$existing_pid" == <-> ]] && kill -0 "$existing_pid" 2>/dev/null; then
      exit 0
    fi
  else
    exit 0
  fi
  rm -rf "$LOCK_DIR" 2>/dev/null || exit 0
  mkdir "$LOCK_DIR" 2>/dev/null || exit 0
fi

cleanup() {{
  rm -rf "$LOCK_DIR"
}}
trap cleanup EXIT INT TERM

printf '%s\\n' "$$" > "$LOCK_DIR/pid"
printf '%s\\n' "$now_epoch" > "$STAMP_FILE"

if [[ ! -x "$ROOT/.venv-coqui/bin/python" ]]; then
  /usr/bin/osascript -e 'display notification "Friday for Codex is not fully installed in the current repo path." with title "Friday for Codex"' >/dev/null 2>&1 || true
  exit 1
fi

cd "$ROOT"
"$ROOT/.venv-coqui/bin/python" "$ROOT/wake_briefing.py" --workspace "$WORKSPACE"
"""


def write_launcher(repo_root: Path) -> None:
    APP_SUPPORT_DIR.mkdir(parents=True, exist_ok=True)
    LAUNCHER_PATH.write_text(launcher_script(repo_root), encoding="utf-8")
    current_mode = LAUNCHER_PATH.stat().st_mode
    LAUNCHER_PATH.chmod(current_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def shortcut_exists() -> bool:
    result = run(["shortcuts", "list"], check=False)
    if result.returncode != 0:
        return False
    shortcuts = {line.strip() for line in result.stdout.splitlines() if line.strip()}
    return SHORTCUT_NAME in shortcuts


def shortcut_id() -> str | None:
    result = run_osascript(
        f'tell application "Shortcuts" to get id of every shortcut whose name is {json.dumps(SHORTCUT_NAME)}',
        check=False,
    )
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def read_voice_control_commands() -> dict[str, object]:
    if not VOICE_CONTROL_COMMANDS_PATH.exists():
        return {}
    try:
        payload = plistlib.loads(VOICE_CONTROL_COMMANDS_PATH.read_bytes())
    except Exception:
        return {}
    if isinstance(payload, dict):
        return payload
    return {}


def write_voice_control_commands(payload: dict[str, object]) -> None:
    VOICE_CONTROL_COMMANDS_PATH.parent.mkdir(parents=True, exist_ok=True)
    VOICE_CONTROL_COMMANDS_PATH.write_bytes(plistlib.dumps(payload, sort_keys=False))


def voice_control_enabled() -> bool:
    result = run(["defaults", "read", "com.apple.Accessibility", "CommandAndControlEnabled"], check=False)
    if result.returncode != 0:
        return False
    value = result.stdout.strip().lower()
    return value in {"1", "true", "yes"}


def play_notification_sound() -> None:
    if shutil.which("afplay") is None or not NOTIFICATION_SOUND.exists():
        return
    subprocess.Popen(
        ["afplay", str(NOTIFICATION_SOUND)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def voice_control_command_key(
    *,
    wake_phrase: str | None = None,
    shortcut_uuid: str | None = None,
    stored_key: str | None = None,
) -> str | None:
    commands = read_voice_control_commands()
    for key, value in commands.items():
        if not isinstance(value, dict):
            continue
        if stored_key and key == stored_key:
            return key
        if value.get("CustomType") != "RunShortcutsWorkflow":
            continue
        phrases = value.get("CustomCommands") or {}
        if isinstance(phrases, dict):
            for phrase_values in phrases.values():
                if isinstance(phrase_values, list) and wake_phrase and wake_phrase in phrase_values:
                    return key
        if shortcut_uuid and value.get("CustomShortcutsWorkflow") == shortcut_uuid:
            return key
    return None


def upsert_voice_control_command(wake_phrase: str, shortcut_uuid: str, *, stored_key: str | None = None) -> str:
    commands = read_voice_control_commands()
    key = voice_control_command_key(wake_phrase=wake_phrase, shortcut_uuid=shortcut_uuid, stored_key=stored_key)
    if key is None:
        key = f"Custom.{uuid.uuid4().int % 1_000_000_000}.{uuid.uuid4().int % 1_000_000}"
    commands[key] = {
        "CustomCommands": {"en_US": [wake_phrase]},
        "CustomType": "RunShortcutsWorkflow",
        "CustomModifyDate": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"),
        "CustomShortcutsWorkflow": shortcut_uuid,
        "Enabled": True,
        "CustomScope": VOICE_CONTROL_SCOPE,
    }
    write_voice_control_commands(commands)
    return key


def remove_voice_control_command(*, stored_key: str | None = None, wake_phrase: str | None = None, shortcut_uuid: str | None = None) -> None:
    commands = read_voice_control_commands()
    key = voice_control_command_key(wake_phrase=wake_phrase, shortcut_uuid=shortcut_uuid, stored_key=stored_key)
    if key is None:
        return
    commands.pop(key, None)
    write_voice_control_commands(commands)


def wait_for_condition(
    *,
    predicate,
    timeout_seconds: int,
    waiting_message: str,
    timeout_message: str,
) -> None:
    info(waiting_message)
    deadline = time.monotonic() + timeout_seconds
    next_sound = 0.0
    while True:
        if predicate():
            return
        now = time.monotonic()
        if now >= deadline:
            fail(timeout_message)
        if now >= next_sound:
            play_notification_sound()
            next_sound = now + NOTIFY_INTERVAL_SECONDS
        time.sleep(POLL_INTERVAL_SECONDS)


def wait_for_shortcut_import(timeout_seconds: int) -> None:
    wait_for_condition(
        predicate=shortcut_exists,
        timeout_seconds=timeout_seconds,
        waiting_message=(
            f"Waiting up to {timeout_seconds}s for the Shortcut import to finish. "
            "A reminder sound will play every 5 seconds until it shows up."
        ),
        timeout_message=(
            f"Shortcut import did not finish within {timeout_seconds} seconds. "
            "Re-run ./install.sh after importing the Shortcut."
        ),
    )


def wait_for_user_ack(timeout_seconds: int) -> None:
    wait_for_enter_ack(
        timeout_seconds=timeout_seconds,
        waiting_message=(
            "Press Enter here after you finish creating the Vocal Shortcut in System Settings. "
            f"I'll wait up to {timeout_seconds}s and keep pinging every 5 seconds."
        ),
        timeout_message=(
            f"Timed out after {timeout_seconds} seconds while waiting for Vocal Shortcuts setup. "
            "The core install is fine; re-run ./install.sh when you're ready to finish voice activation."
        ),
    )


def wait_for_enter_ack(*, timeout_seconds: int, waiting_message: str, timeout_message: str) -> None:
    info(
        waiting_message
    )
    deadline = time.monotonic() + timeout_seconds
    next_sound = 0.0
    while True:
        now = time.monotonic()
        if now >= deadline:
            fail(timeout_message)
        ready, _, _ = select.select([sys.stdin], [], [], POLL_INTERVAL_SECONDS)
        if ready:
            sys.stdin.readline()
            return
        if now >= next_sound:
            play_notification_sound()
            next_sound = now + NOTIFY_INTERVAL_SECONDS


def open_shortcut_template() -> None:
    if not SHORTCUT_TEMPLATE_PATH.exists():
        fail(f"Missing Shortcut template: {SHORTCUT_TEMPLATE_PATH}")
    subprocess.run(["open", str(SHORTCUT_TEMPLATE_PATH)], check=True)


def ensure_running_scripts_enabled() -> None:
    script = r'''
tell application "Shortcuts" to activate
delay 0.5
tell application "System Events"
  tell process "Shortcuts"
    click menu bar item "Shortcuts" of menu bar 1
    delay 0.2
    click menu item "Settings…" of menu 1 of menu bar item "Shortcuts" of menu bar 1
    repeat 20 times
      set settingsWindow to missing value
      repeat with currentWindow in windows
        try
          set windowName to name of currentWindow as text
          if windowName is "General" or windowName is "Sidebar" or windowName is "Advanced" then
            set settingsWindow to currentWindow
            exit repeat
          end if
        end try
      end repeat
      if settingsWindow is not missing value then exit repeat
      delay 0.2
    end repeat
    if settingsWindow is missing value then
      error "Shortcuts settings did not open."
    end if
    click button "Advanced" of toolbar 1 of settingsWindow
    delay 0.5
    set uiList to entire contents of settingsWindow
    set checkboxIndex to 0
    repeat with i from 1 to count of uiList
      try
        if role of item i of uiList is "AXCheckBox" then
          set checkboxIndex to i
          exit repeat
        end if
      end try
    end repeat
    if checkboxIndex is 0 then error "Allow Running Scripts checkbox not found."
    set scriptsCheckbox to item checkboxIndex of uiList
    if value of scriptsCheckbox is 0 then click scriptsCheckbox
    keystroke "w" using command down
    return "enabled"
  end tell
end tell
'''
    result = run_osascript(script, check=False)
    if result.returncode != 0:
        stderr = result.stderr.strip() or result.stdout.strip()
        fail(f"Could not enable Shortcuts scripting actions automatically. {stderr}")


def click_add_shortcut_button() -> bool:
    script = r'''
tell application "Shortcuts" to activate
delay 0.2
tell application "System Events"
  tell process "Shortcuts"
    repeat 60 times
      if (count of windows) > 0 then
        set uiList to entire contents of window 1
        set importButtonIndexes to {}
        repeat with i from 1 to count of uiList
          try
            if role of item i of uiList is "AXButton" and description of item i of uiList is "button" then
              set end of importButtonIndexes to i
            end if
          end try
        end repeat
        if (count of importButtonIndexes) ≥ 2 then
          click item (item 2 of importButtonIndexes) of uiList
          return "clicked"
        end if
      end if
      delay 0.2
    end repeat
    return "notfound"
  end tell
end tell
'''
    result = run_osascript(script, check=False)
    if result.returncode != 0:
        return False
    return result.stdout.strip() == "clicked"


def auto_import_shortcut() -> None:
    open_shortcut_template()
    if click_add_shortcut_button():
        return
    info("Shortcut import preview opened, but the Add Shortcut button was not clicked automatically. Falling back to verification wait.")


def open_vocal_shortcuts_settings() -> None:
    subprocess.run(["open", "x-apple.systempreferences:com.apple.Accessibility-Settings.extension?Speech"], check=False)


def open_voice_control_settings() -> None:
    subprocess.run(["open", "x-apple.systempreferences:com.apple.Accessibility-Settings.extension?VoiceControl"], check=False)


def set_voice_control_enabled(enabled: bool) -> None:
    open_voice_control_settings()
    desired = "1" if enabled else "0"
    script = f'''
tell application "System Settings" to activate
delay 0.5
tell application "System Events"
  tell process "System Settings"
    repeat 50 times
      if exists window 1 then exit repeat
      delay 0.2
    end repeat
    if not (exists window 1) then error "Voice Control settings window did not appear."
    repeat 50 times
      set vcSwitch to missing value
      set uiList to entire contents of window 1
      repeat with currentItem in uiList
        try
          if role of currentItem is "AXSwitch" and value of attribute "AXIdentifier" of currentItem is "AX_VOICE_CONTROL_ENABLED" then
            set vcSwitch to currentItem
            exit repeat
          end if
        end try
      end repeat
      if vcSwitch is not missing value then
        if (value of vcSwitch as text) is not {json.dumps(desired)} then
          click vcSwitch
          delay 0.8
        end if
        return value of vcSwitch as text
      end if
      delay 0.2
    end repeat
    error "Voice Control switch not found."
  end tell
end tell
'''
    result = run_osascript(script, check=False)
    if result.returncode != 0:
        stderr = result.stderr.strip() or result.stdout.strip()
        fail(f"Could not toggle Voice Control automatically. {stderr}")

    wait_for_condition(
        predicate=lambda: voice_control_enabled() is enabled,
        timeout_seconds=120,
        waiting_message=(
            "Waiting for Voice Control to finish enabling."
            if enabled
            else "Waiting for Voice Control to finish disabling."
        ),
        timeout_message=(
            "Voice Control did not finish enabling in time."
            if enabled
            else "Voice Control did not finish disabling in time."
        ),
    )


def set_voice_control_command_mode() -> None:
    script = r'''
tell application "System Events"
  tell process "ControlCenter"
    set voiceItem to missing value
    repeat with mbi in menu bar items of menu bar 1
      try
        if description of mbi contains "Voice Control" then
          set voiceItem to mbi
          exit repeat
        end if
      end try
    end repeat
    if voiceItem is missing value then error "Voice Control menu item not found."
    if (count of windows) is 0 then
      click voiceItem
      delay 0.4
    end if
    if (count of windows) is 0 then error "Voice Control popover did not open."
    set rootGroup to UI element 1 of window 1
    set commandModeCheckbox to UI element 6 of rootGroup
    if value of commandModeCheckbox is 0 then
      click commandModeCheckbox
      delay 0.2
    end if
    if (count of windows) > 0 then click voiceItem
  end tell
end tell
'''
    result = run_osascript(script, check=False)
    if result.returncode != 0:
        stderr = result.stderr.strip() or result.stdout.strip()
        fail(f"Could not switch Voice Control into Command mode automatically. {stderr}")


def focus_vocal_shortcuts_entry() -> None:
    script = r'''
tell application "System Settings" to activate
delay 0.5
tell application "System Events"
  tell process "System Settings"
    repeat 30 times
      if exists window 1 then exit repeat
      delay 0.2
    end repeat
    if not (exists window 1) then return "no-window"
    repeat 5 times
      set uiList to entire contents of window 1
      repeat with i from 1 to count of uiList
        try
          if role of item i of uiList is "AXButton" and value of attribute "AXIdentifier" of item i is "AX_FEATURE_AVS" then
            click item i of uiList
            return "clicked"
          end if
        end try
      end repeat
      try
        click button 1 of group 1 of toolbar 1 of window 1
      end try
      delay 0.5
    end repeat
    return "notfound"
  end tell
end tell
'''
    run_osascript_tolerant(script)


def open_shortcuts_delete_screen() -> None:
    script = f'''
tell application "Shortcuts" to activate
delay 0.5
tell application "System Events"
  tell process "Shortcuts"
    try
      if not (exists window "All Shortcuts") then
        click menu bar item "Window" of menu bar 1
        delay 0.2
        click menu item "All Shortcuts" of menu 1 of menu bar item "Window" of menu bar 1
      end if
    end try
    repeat 20 times
      if exists window "All Shortcuts" then exit repeat
      delay 0.2
    end repeat
    if not (exists window "All Shortcuts") then return "no-window"
    set targetWindow to window "All Shortcuts"
    set searchField to text field 1 of group 2 of toolbar 1 of targetWindow
    set value of attribute "AXFocused" of searchField to true
    keystroke "a" using command down
    key code 51
    keystroke {json.dumps(SHORTCUT_NAME)}
    return "ready"
  end tell
end tell
'''
    run_osascript_tolerant(script)


def print_install_guide(wake_phrase: str) -> None:
    info("Voice Control mode is fully automated now.")
    print("  1. Voice Control is enabled.")
    print(f"  2. A custom Voice Control command is installed for: {wake_phrase}")
    print(f"  3. That command runs the shortcut: {SHORTCUT_NAME}")
    print("  4. Voice Control is switched to Command mode to prevent stray dictation.")


def print_uninstall_guide(wake_phrase: str) -> None:
    info("Finish removing the Apple-managed pieces manually:")
    if shortcut_exists():
        print("  1. In Shortcuts, right-click the only visible result and delete:")
        print(f"     {SHORTCUT_NAME}")
        print("  2. Confirm the Delete popup in Shortcuts.")
    else:
        print("  1. No imported Shortcut cleanup is currently needed.")
    print(f"  3. The Voice Control command for {wake_phrase} will be removed automatically.")


def write_install_state(
    repo_root: Path,
    wake_phrase: str,
    *,
    voice_control_was_enabled: bool,
    voice_control_command_key_name: str,
) -> dict[str, object]:
    payload = repo_state_payload(repo_root, wake_phrase)
    payload["voice_control_was_enabled"] = voice_control_was_enabled
    payload["voice_control_command_key"] = voice_control_command_key_name
    write_json(INSTALL_STATE_PATH, payload)
    write_json(REPO_CONFIG_PATH, payload)
    return payload


def remove_machine_files() -> None:
    state = install_state() or {}
    remove_voice_control_command(
        stored_key=str(state.get("voice_control_command_key") or "").strip() or None,
        wake_phrase=str(state.get("wake_phrase") or "").strip() or None,
    )
    was_enabled = bool(state.get("voice_control_was_enabled"))
    if not was_enabled and voice_control_enabled():
        set_voice_control_enabled(False)
    LAUNCHER_PATH.unlink(missing_ok=True)
    INSTALL_STATE_PATH.unlink(missing_ok=True)
    if APP_SUPPORT_DIR.exists() and not any(APP_SUPPORT_DIR.iterdir()):
        APP_SUPPORT_DIR.rmdir()


def delete_shortcut_via_scripting() -> bool:
    script = f'''
tell application "Shortcuts"
  if (count of (every shortcut whose name is {json.dumps(SHORTCUT_NAME)})) is 0 then return "missing"
  delete (first shortcut whose name is {json.dumps(SHORTCUT_NAME)})
  return "deleted"
end tell
'''
    result = run_osascript(script, check=False)
    if result.returncode != 0:
        return False
    return result.stdout.strip() in {"deleted", "missing"}


def delete_shortcut_via_filtered_ui() -> bool:
    if shutil.which("cliclick") is None:
        return False
    prep_script = f'''
tell application "Shortcuts" to activate
delay 0.5
tell application "System Events"
  tell process "Shortcuts"
    set targetWindow to window "All Shortcuts"
    set searchField to text field 1 of group 2 of toolbar 1 of targetWindow
    set value of attribute "AXFocused" of searchField to true
    keystroke "a" using command down
    key code 51
    keystroke {json.dumps(SHORTCUT_NAME)}
    delay 1.0
    set outlineEl to outline 1 of scroll area 1 of group 1 of splitter group 1 of targetWindow
    if (count of rows of outlineEl) is 0 then return "missing"
    if (count of rows of outlineEl) is not 1 then return "ambiguous"
    set rowEl to row 1 of outlineEl
    set rowLabel to value of static text 1 of group 1 of UI element 1 of rowEl as text
    if rowLabel is not {json.dumps(SHORTCUT_NAME)} then return "wrong-row"
    set p to position of rowEl
    set s to size of rowEl
    return (item 1 of p as text) & "," & (item 2 of p as text) & "," & (item 1 of s as text) & "," & (item 2 of s as text)
  end tell
end tell
'''
    prep_result = run_osascript(prep_script, check=False)
    if prep_result.returncode != 0:
        return False
    prep_output = prep_result.stdout.strip()
    try:
        x, y, w, h = [int(part.strip()) for part in prep_output.split(",")]
    except ValueError:
        return prep_output == "missing"

    cx = x + (w // 2)
    cy = y + (h // 2)
    subprocess.run(["cliclick", f"c:{cx},{cy}", "kp:tab"], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    delete_script = '''
tell application "Shortcuts" to activate
delay 0.2
tell application "System Events"
  tell process "Shortcuts"
    click menu bar item "Edit" of menu bar 1
    delay 0.2
    click menu item "Delete" of menu 1 of menu bar item "Edit" of menu bar 1
    delay 0.5
    if exists sheet 1 of window "All Shortcuts" then
      click button "Delete" of sheet 1 of window "All Shortcuts"
      delay 1.0
      return "deleted"
    end if
    return "no-sheet"
  end tell
end tell
'''
    result = run_osascript(delete_script, check=False)
    if result.returncode != 0:
        return False
    return result.stdout.strip() in {"deleted", "missing"}


def remove_imported_shortcut() -> bool:
    if not shortcut_exists():
        return True
    if delete_shortcut_via_filtered_ui():
        for _ in range(10):
            if not shortcut_exists():
                return True
            time.sleep(0.5)
    return False


def can_reuse_existing_vocal_setup(previous_state: dict[str, object], wake_phrase: str) -> bool:
    if not previous_state:
        return False
    if str(previous_state.get("mode") or "").strip() != "voice_control":
        return False
    previous_phrase = str(previous_state.get("wake_phrase") or "").strip()
    if previous_phrase != wake_phrase:
        return False
    current_shortcut_id = shortcut_id()
    return bool(
        current_shortcut_id
        and shortcut_exists()
        and voice_control_enabled()
        and voice_control_command_key(
            wake_phrase=wake_phrase,
            shortcut_uuid=current_shortcut_id,
            stored_key=str(previous_state.get("voice_control_command_key") or "").strip() or None,
        )
    )


def guide_uninstall_cleanup(wake_phrase: str, wait_seconds: int) -> None:
    ensure_required_binaries()
    if shortcut_exists():
        open_shortcuts_delete_screen()
        info(f'Shortcuts is open and filtered to "{SHORTCUT_NAME}".')
        print(f"  Delete the only visible result named {SHORTCUT_NAME}.")
        print("  Use right-click > Delete, then confirm the popup.")
        wait_for_condition(
            predicate=lambda: not shortcut_exists(),
            timeout_seconds=wait_seconds,
            waiting_message=(
                f"Waiting up to {wait_seconds}s for you to delete the imported Shortcut. "
                "A reminder sound will play every 5 seconds until it is gone."
            ),
            timeout_message=(
                f"Timed out after {wait_seconds} seconds while waiting for the imported Shortcut to be deleted. "
                "Re-run ./uninstall.sh when you're ready."
            ),
        )
        info("Imported Shortcut removal confirmed.")
    else:
        info("Imported Shortcut is already gone, so there is nothing manual left for Apple-managed cleanup.")


def install_voice_activation(repo_root: Path, wake_phrase: str, wait_seconds: int) -> None:
    ensure_macos_apple_silicon()
    ensure_required_binaries()
    previous_state = cleanup_previous_install(repo_root)
    write_launcher(repo_root)

    if shortcut_exists():
        info(f'Shortcut "{SHORTCUT_NAME}" is already present, skipping import.')
    else:
        info(f'Auto-importing Shortcut template: {SHORTCUT_TEMPLATE_PATH}')
        auto_import_shortcut()
        wait_for_shortcut_import(wait_seconds)
        info(f'Shortcut "{SHORTCUT_NAME}" is now available.')

    ensure_running_scripts_enabled()
    current_shortcut_id = shortcut_id()
    if not current_shortcut_id:
        fail(f'Could not resolve the imported Shortcut id for "{SHORTCUT_NAME}".')

    voice_control_was_enabled = voice_control_enabled()
    if not voice_control_was_enabled:
        info("Enabling Voice Control.")
        set_voice_control_enabled(True)

    stored_key = str(previous_state.get("voice_control_command_key") or "").strip() or None
    command_key_name = upsert_voice_control_command(
        wake_phrase,
        current_shortcut_id,
        stored_key=stored_key,
    )
    set_voice_control_command_mode()
    write_install_state(
        repo_root,
        wake_phrase,
        voice_control_was_enabled=voice_control_was_enabled,
        voice_control_command_key_name=command_key_name,
    )

    if can_reuse_existing_vocal_setup(previous_state, wake_phrase):
        info("Existing Voice Control setup matches this wake phrase, so no reconfiguration was needed for this path cutover.")
        return

    print_install_guide(wake_phrase)
    info("Voice activation setup is complete.")


def status(repo_root: Path) -> str:
    state = install_state() or {}
    repo_state = repo_config() or {}
    lines = [
        f"repo_root: {repo_root}",
        f"app_support_dir: {APP_SUPPORT_DIR}",
        f"launcher_path: {LAUNCHER_PATH}",
        f"install_state_exists: {'yes' if INSTALL_STATE_PATH.exists() else 'no'}",
        f"repo_config_exists: {'yes' if REPO_CONFIG_PATH.exists() else 'no'}",
        f"shortcut_template: {SHORTCUT_TEMPLATE_PATH}",
        f"shortcut_present: {'yes' if shortcut_exists() else 'no'}",
        f"voice_control_enabled: {'yes' if voice_control_enabled() else 'no'}",
    ]
    if state:
        lines.append(f"stored_repo_root: {state.get('repo_root')}")
        lines.append(f"stored_wake_phrase: {state.get('wake_phrase')}")
        lines.append(f"stored_mode: {state.get('mode')}")
        lines.append(f"stored_voice_control_command_key: {state.get('voice_control_command_key')}")
    if repo_state and not state:
        lines.append(f"repo_only_wake_phrase: {repo_state.get('wake_phrase')}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Friday for Codex voice activation.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    install = sub.add_parser("install", help="Install or refresh the stable voice activation shim.")
    install.add_argument("--repo-root", default=str(ROOT))
    install.add_argument("--wake-phrase", default=DEFAULT_WAKE_PHRASE)
    install.add_argument("--wait-seconds", type=int, default=DEFAULT_WAIT_SECONDS)

    cleanup = sub.add_parser("cleanup-previous-install", help="Hard-cut over from any older repo path.")
    cleanup.add_argument("--repo-root", default=str(ROOT))

    status_cmd = sub.add_parser("status", help="Print current voice activation status.")
    status_cmd.add_argument("--repo-root", default=str(ROOT))

    open_settings = sub.add_parser("open-vocal-shortcuts-settings", help="Open System Settings for the final manual step.")
    open_settings.add_argument("--repo-root", default=str(ROOT))

    print_install = sub.add_parser("print-install-guide", help="Print the final manual install steps.")
    print_install.add_argument("--wake-phrase", default=(repo_config() or install_state() or {}).get("wake_phrase", DEFAULT_WAKE_PHRASE))

    print_uninstall = sub.add_parser("print-uninstall-guide", help="Print the manual uninstall steps.")
    print_uninstall.add_argument("--wake-phrase", default=(repo_config() or install_state() or {}).get("wake_phrase", DEFAULT_WAKE_PHRASE))

    sub.add_parser("remove-machine-files", help="Remove machine-level Friday for Codex launcher state.")
    sub.add_parser("remove-imported-shortcut", help="Remove the imported Friday Shortcut from the Shortcuts library.")
    guide_uninstall = sub.add_parser("guide-uninstall-cleanup", help="Guide the user through Apple-managed uninstall cleanup.")
    guide_uninstall.add_argument("--wait-seconds", type=int, default=DEFAULT_WAIT_SECONDS)
    guide_uninstall.add_argument("--wake-phrase", default=(repo_config() or install_state() or {}).get("wake_phrase", DEFAULT_WAKE_PHRASE))

    args = parser.parse_args()

    if args.cmd == "install":
        install_voice_activation(Path(args.repo_root).resolve(), args.wake_phrase, args.wait_seconds)
        return
    if args.cmd == "cleanup-previous-install":
        cleanup_previous_install(Path(args.repo_root).resolve())
        return
    if args.cmd == "status":
        print(status(Path(args.repo_root).resolve()))
        return
    if args.cmd == "open-vocal-shortcuts-settings":
        open_vocal_shortcuts_settings()
        return
    if args.cmd == "print-install-guide":
        print_install_guide(args.wake_phrase)
        return
    if args.cmd == "print-uninstall-guide":
        print_uninstall_guide(args.wake_phrase)
        return
    if args.cmd == "remove-machine-files":
        remove_machine_files()
        return
    if args.cmd == "remove-imported-shortcut":
        raise SystemExit(0 if remove_imported_shortcut() else 1)
    if args.cmd == "guide-uninstall-cleanup":
        guide_uninstall_cleanup(args.wake_phrase, args.wait_seconds)
        return


if __name__ == "__main__":
    main()
