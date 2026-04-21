#!/bin/zsh
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$ROOT/.venv-coqui"

log() {
  printf '[uninstall] %s\n' "$1"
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

main() {
  unload_launch_agent
  remove_path "$ROOT/.venv-coqui"
  remove_path "$ROOT/xtts-model"
  remove_path "$ROOT/models"
  remove_path "$ROOT/out"
  remove_path "$ROOT/tmp"
  remove_path "$ROOT/cache"
  remove_path "$ROOT/logs"
  remove_path "$ROOT/.cache"
  remove_path "$ROOT/__pycache__"
  /usr/bin/find "$ROOT" -type d -name "__pycache__" -prune -exec /bin/rm -rf {} +
  /usr/bin/find "$ROOT" -type f \( -name ".DS_Store" -o -name "*.pyc" \) -delete
  log "Project-owned runtime artifacts removed."
}

main "$@"
