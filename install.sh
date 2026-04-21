#!/bin/zsh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$ROOT/.venv-coqui"
PYTHON_BIN="$VENV_DIR/bin/python"
PIP_BIN="$VENV_DIR/bin/pip"
CACHE_ROOT="$ROOT/.cache"
PYTHON_CMD=""
PIP_FLAGS=(--disable-pip-version-check --progress-bar off -q)
WAKE_PHRASE="wake up daddy's home"
ENABLE_VOICE_ACTIVATION=1

log() {
  printf '[install] %s\n' "$1"
}

fail() {
  printf '[install] %s\n' "$1" >&2
  exit 1
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --wake-phrase)
        shift
        [[ $# -gt 0 ]] || fail "Missing value for --wake-phrase"
        WAKE_PHRASE="$1"
        ;;
      --skip-voice-activation)
        ENABLE_VOICE_ACTIVATION=0
        ;;
      *)
        fail "Unknown argument: $1"
        ;;
    esac
    shift
  done
}

require_macos() {
  [[ "$(uname -s)" == "Darwin" ]] || fail "This installer currently supports macOS only."
}

ensure_brew() {
  if command -v brew >/dev/null 2>&1; then
    return
  fi
  fail "Homebrew is required but was not found. Install Homebrew first, then run this script again."
}

ensure_brew_pkg() {
  local pkg="$1"
  if brew list "$pkg" >/dev/null 2>&1; then
    return
  fi
  log "Installing $pkg with Homebrew"
  brew install "$pkg"
}

ensure_python_command() {
  if command -v python3.11 >/dev/null 2>&1; then
    PYTHON_CMD="$(command -v python3.11)"
    return
  fi
  log "Installing python@3.11 via Homebrew"
  brew install python@3.11
  local brew_python
  brew_python="$(brew --prefix python@3.11)/bin/python3.11"
  [[ -x "$brew_python" ]] || fail "python3.11 was installed but not found at $brew_python"
  PYTHON_CMD="$brew_python"
}

ensure_runtime_binary() {
  local name="$1"
  local help_text="$2"
  command -v "$name" >/dev/null 2>&1 || fail "$help_text"
}

create_venv() {
  if [[ ! -x "$PYTHON_BIN" ]]; then
    log "Creating virtual environment at $VENV_DIR"
    "$PYTHON_CMD" -m venv "$VENV_DIR"
  fi
}

configure_local_caches() {
  mkdir -p "$ROOT/tmp" "$CACHE_ROOT/pip" "$CACHE_ROOT/huggingface" "$CACHE_ROOT/xdg" "$CACHE_ROOT/torchinductor"
  export TMPDIR="$ROOT/tmp"
  export PIP_CACHE_DIR="$CACHE_ROOT/pip"
  export HF_HOME="$CACHE_ROOT/huggingface"
  export XDG_CACHE_HOME="$CACHE_ROOT/xdg"
  export TORCHINDUCTOR_CACHE_DIR="$CACHE_ROOT/torchinductor"
  export HF_HUB_DISABLE_PROGRESS_BARS=1
}

install_python_deps() {
  log "Installing Python dependencies"
  "$PIP_BIN" install "${PIP_FLAGS[@]}" --upgrade pip
  "$PIP_BIN" install "${PIP_FLAGS[@]}" -r "$ROOT/requirements-coqui.txt"
}

bootstrap_model() {
  log "Downloading XTTS model files"
  "$PYTHON_BIN" "$ROOT/automation/download_xtts_model.py"
}

prerender_greetings() {
  local existing=("$ROOT"/out/coqui/greeting-bank-*.m4a(N))
  if (( ${#existing[@]} > 0 )); then
    log "Greeting bank already exists, skipping re-render"
    return
  fi
  log "Pre-rendering greeting bank"
  "$PYTHON_BIN" "$ROOT/coqui_lab.py" prerender-greetings --speed 1.05 --pitch-semitones 0.9 >/dev/null
}

warm_cache() {
  local existing_cache="$ROOT/cache/latest_briefing.json"
  local existing_audio=("$ROOT"/out/coqui/cached-briefing-*.m4a(N))
  if [[ -f "$existing_cache" ]] && (( ${#existing_audio[@]} > 0 )); then
    log "Briefing cache already exists, skipping initial warm refresh"
    return
  fi
  log "Warming initial briefing cache"
  local briefing
  briefing="$("$PYTHON_BIN" "$ROOT/wake_briefing.py" --refresh-only | tail -n 1)"
  if [[ -n "$briefing" ]]; then
    log "Initial briefing cached: $briefing"
  fi
}

install_launch_agent() {
  log "Installing 30-minute refresh LaunchAgent"
  "$PYTHON_BIN" "$ROOT/automation/manage_launch_agent.py" install >/dev/null
}

install_voice_activation() {
  log "Installing voice activation shim and guided macOS setup"
  "$PYTHON_BIN" "$ROOT/automation/voice_activation.py" install --repo-root "$ROOT" --wake-phrase "$WAKE_PHRASE"
}

main() {
  parse_args "$@"
  require_macos
  ensure_brew
  ensure_python_command
  ensure_brew_pkg ffmpeg
  ensure_runtime_binary codex "Codex CLI was not found in PATH. Install Codex first, then rerun this installer."

  configure_local_caches
  create_venv
  install_python_deps
  bootstrap_model
  prerender_greetings
  warm_cache
  install_launch_agent
  if (( ENABLE_VOICE_ACTIVATION )); then
    install_voice_activation
  else
    log "Skipping voice activation because --skip-voice-activation was passed."
  fi

  log "Install complete."
  log "Repo root: $ROOT"
  log "Make sure your Codex Gmail/Calendar connectors are configured."
}

main "$@"
