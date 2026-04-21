#!/bin/zsh
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$ROOT/.venv-coqui"
PYTHON_RUNNER=""
VOICE_WAIT_SECONDS=300

log() {
  printf '[uninstall] %s\n' "$1"
}

choose_python_runner() {
  if [[ -x "$VENV_DIR/bin/python" ]]; then
    PYTHON_RUNNER="$VENV_DIR/bin/python"
    return
  fi
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_RUNNER="$(command -v python3)"
    return
  fi
  PYTHON_RUNNER=""
}

remove_path() {
  local path="$1"
  if [[ -e "$path" ]]; then
    /bin/rm -rf "$path"
    log "Removed $path"
  fi
}

unload_launch_agent() {
  if [[ -x "$VENV_DIR/bin/python" ]]; then
    "$VENV_DIR/bin/python" "$ROOT/automation/manage_launch_agent.py" uninstall --remove-logs >/dev/null 2>&1 || true
  else
    local plist="$HOME/Library/LaunchAgents/com.fridayforcodex.refresh.plist"
    /bin/launchctl bootout "gui/$(id -u)" "$plist" >/dev/null 2>&1 || true
    /bin/rm -f "$plist"
  fi
}

remove_voice_activation_machine_files() {
  choose_python_runner
  if [[ -n "$PYTHON_RUNNER" ]]; then
    "$PYTHON_RUNNER" "$ROOT/automation/voice_activation.py" remove-machine-files >/dev/null 2>&1 || true
  else
    /bin/rm -f "$HOME/Library/Application Support/FridayForCodex/friday-wake.command"
    /bin/rm -f "$HOME/Library/Application Support/FridayForCodex/install_state.json"
    /bin/rmdir "$HOME/Library/Application Support/FridayForCodex" >/dev/null 2>&1 || true
  fi
}

print_voice_activation_uninstall_guide() {
  choose_python_runner
  if [[ -n "$PYTHON_RUNNER" ]]; then
    "$PYTHON_RUNNER" "$ROOT/automation/voice_activation.py" print-uninstall-guide || true
  else
    log "Manual cleanup:"
    log "1. Delete the shortcut named 'Friday for Codex Wake' in the Shortcuts app."
    log "2. Delete the Vocal Shortcut phrase in System Settings > Accessibility > Speech > Vocal Shortcuts."
  fi
}

guide_voice_activation_uninstall_cleanup() {
  choose_python_runner
  if [[ -n "$PYTHON_RUNNER" ]]; then
    "$PYTHON_RUNNER" "$ROOT/automation/voice_activation.py" guide-uninstall-cleanup --wait-seconds "$VOICE_WAIT_SECONDS" || true
  else
    print_voice_activation_uninstall_guide
  fi
}

main() {
  unload_launch_agent
  guide_voice_activation_uninstall_cleanup
  remove_voice_activation_machine_files
  remove_path "$ROOT/.venv-coqui"
  remove_path "$ROOT/xtts-model"
  remove_path "$ROOT/models"
  remove_path "$ROOT/out"
  remove_path "$ROOT/tmp"
  remove_path "$ROOT/cache"
  remove_path "$ROOT/logs"
  remove_path "$ROOT/.cache"
  remove_path "$ROOT/__pycache__"
  remove_path "$ROOT/config"
  /usr/bin/find "$ROOT" -type d -name "__pycache__" -prune -exec /bin/rm -rf {} +
  /usr/bin/find "$ROOT" -type f \( -name ".DS_Store" -o -name "*.pyc" \) -delete
  log "Project-owned runtime artifacts removed."
}

main "$@"
