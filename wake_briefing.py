#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parent
WORKSPACE_DEFAULT = ROOT.parent
SESSION_INDEX = Path.home() / ".codex" / "session_index.jsonl"
SESSIONS_DIR = Path.home() / ".codex" / "sessions"
GREETINGS_PATH = ROOT / "greetings.json"
TIMEZONE = "Asia/Singapore"
COQUI_OUT_DIR = ROOT / "out" / "coqui"
TMP_DIR = ROOT / "tmp"
CACHE_DIR = ROOT / "cache"
CACHE_PATH = CACHE_DIR / "latest_briefing.json"
CHRONICLE_DIR = Path.home() / ".codex" / "memories_extensions" / "chronicle"
CHRONICLE_RESOURCES_DIR = CHRONICLE_DIR / "resources"
CHRONICLE_SCREEN_DIR = Path(tempfile.gettempdir()) / "chronicle" / "screen_recording"
CHRONICLE_PIDFILE = Path(tempfile.gettempdir()) / "codex_tape_recorder" / "chronicle-started.pid"
DEFAULT_RECENT_CHATS = 10
DEFAULT_MAX_CACHE_AGE_MINUTES = 30
FAST_MODEL = "gpt-5.4-mini"
FAST_REASONING = "high"
BRIEFING_AUDIO_PREFIX = "cached-briefing"
LEGACY_RUNTIME_AUDIO_PREFIXES = ("live-fallback", "wake-briefing")
GREETING_BANK_PREFIX = "greeting-bank"
CHRONICLE_TEMP_IMAGE_PREFIX = "chronicle-live-display"
CHRONICLE_MAX_10MIN_SUMMARIES = 2
CHRONICLE_MAX_6H_SUMMARIES = 1
CHRONICLE_RESOURCE_CHAR_LIMIT = 1400
CHRONICLE_LIVE_IMAGE_MAX_AGE_MINUTES = 15


def run(cmd: list[str], *, capture_output: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, check=True, text=True, capture_output=capture_output)


def ensure_dirs() -> None:
    CACHE_DIR.mkdir(exist_ok=True)
    COQUI_OUT_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(exist_ok=True)


def now_local() -> datetime:
    return datetime.now(ZoneInfo(TIMEZONE))


def sanitize_filename(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip()).strip("-").lower()
    return slug[:96] or "speech"


def load_greetings() -> list[str]:
    data = json.loads(GREETINGS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(item, str) and item.strip() for item in data):
        raise SystemExit(f"Invalid greetings file: {GREETINGS_PATH}")
    return [item.strip() for item in data]


def greeting_bank_mastered_path(index: int, text: str) -> Path:
    stem = f"{GREETING_BANK_PREFIX}-{index:02d}-{sanitize_filename(text)}"
    return COQUI_OUT_DIR / f"{stem}.m4a"


def has_prerendered_greeting_bank() -> bool:
    greetings = load_greetings()
    return all(greeting_bank_mastered_path(index, text).exists() for index, text in enumerate(greetings))


def recent_sessions(limit: int) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    if not SESSION_INDEX.exists():
        return []

    with SESSION_INDEX.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            session_id = (item.get("id") or "").strip()
            title = (item.get("thread_name") or "").strip()
            updated_at = (item.get("updated_at") or "").strip()
            if not session_id or not title or not updated_at:
                continue
            entries.append(
                {
                    "id": session_id,
                    "title": title,
                    "updated_at": updated_at,
                }
            )

    entries.sort(key=lambda item: item["updated_at"], reverse=True)
    return entries[:limit]


def extract_text_fragments(content: object) -> str:
    if not isinstance(content, list):
        return ""
    parts: list[str] = []
    for item in content:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text.strip())
    return "\n".join(parts).strip()


def clean_snippet(text: str, limit: int = 220) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def clean_multiline_snippet(text: str, limit: int = CHRONICLE_RESOURCE_CHAR_LIMIT) -> str:
    text = text.replace("\r\n", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def chronicle_is_running() -> bool:
    try:
        pid = int(CHRONICLE_PIDFILE.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def chronicle_resource_entries() -> list[dict[str, str]]:
    if not CHRONICLE_RESOURCES_DIR.exists():
        return []

    entries: list[dict[str, str]] = []
    for pattern, limit in (
        ("*10min*.md", CHRONICLE_MAX_10MIN_SUMMARIES),
        ("*6h*.md", CHRONICLE_MAX_6H_SUMMARIES),
    ):
        paths = sorted(
            CHRONICLE_RESOURCES_DIR.glob(pattern),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )[:limit]
        for path in paths:
            entries.append(
                {
                    "name": path.name,
                    "text": clean_multiline_snippet(path.read_text(encoding="utf-8")),
                }
            )
    return entries


def cleanup_chronicle_temp_images() -> None:
    for path in TMP_DIR.glob(f"{CHRONICLE_TEMP_IMAGE_PREFIX}-*.jpg"):
        path.unlink(missing_ok=True)


def chronicle_ocr_path_for_image(image_path: Path) -> Path:
    return image_path.with_name(image_path.name.replace("-latest.jpg", ".ocr.jsonl"))


def chronicle_image_rank(image_path: Path) -> tuple[int, float]:
    ocr_path = chronicle_ocr_path_for_image(image_path)
    ocr_size = ocr_path.stat().st_size if ocr_path.exists() else 0
    return (ocr_size, image_path.stat().st_mtime)


def copy_live_chronicle_images(max_images: int = 1) -> list[Path]:
    cleanup_chronicle_temp_images()
    if not chronicle_is_running() or not CHRONICLE_SCREEN_DIR.exists():
        return []

    cutoff = time.time() - (CHRONICLE_LIVE_IMAGE_MAX_AGE_MINUTES * 60)
    paths: list[Path] = []
    seen_displays: set[str] = set()

    candidates = sorted(CHRONICLE_SCREEN_DIR.glob("*-latest.jpg"), key=chronicle_image_rank, reverse=True)
    for source in candidates:
        if source.stat().st_mtime < cutoff:
            continue
        match = re.search(r"display-(\d+)-latest\.jpg$", source.name)
        display_id = match.group(1) if match else str(len(paths) + 1)
        if display_id in seen_displays:
            continue
        target = TMP_DIR / f"{CHRONICLE_TEMP_IMAGE_PREFIX}-{display_id}.jpg"
        shutil.copy2(source, target)
        paths.append(target)
        seen_displays.add(display_id)
        if len(paths) >= max_images:
            break
    return paths


def chronicle_context() -> dict[str, object]:
    resources = chronicle_resource_entries()
    live_images = copy_live_chronicle_images()
    return {
        "running": chronicle_is_running(),
        "resources": resources,
        "live_images": live_images,
    }


@lru_cache(maxsize=64)
def find_session_file(session_id: str) -> Path | None:
    for path in SESSIONS_DIR.rglob(f"*{session_id}*.jsonl"):
        return path
    return None


def recent_chat_contexts(limit: int) -> list[dict[str, str]]:
    contexts: list[dict[str, str]] = []
    for session in recent_sessions(limit):
        session_file = find_session_file(session["id"])
        last_user = ""
        last_assistant = ""

        if session_file is not None:
            with session_file.open(encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue

                    if item.get("type") != "response_item":
                        continue
                    payload = item.get("payload")
                    if not isinstance(payload, dict) or payload.get("type") != "message":
                        continue

                    role = payload.get("role")
                    text = extract_text_fragments(payload.get("content"))
                    if not text:
                        continue
                    if role == "user":
                        last_user = text
                    elif role == "assistant":
                        last_assistant = text

        contexts.append(
            {
                "id": session["id"],
                "title": session["title"],
                "updated_at": session["updated_at"],
                "last_user": clean_snippet(last_user),
                "last_assistant": clean_snippet(last_assistant),
            }
        )
    return contexts


def build_prompt(workspace: Path, chat_contexts: list[dict[str, str]], chronicle: dict[str, object]) -> str:
    now = now_local().strftime("%A, %B %d, %Y at %I:%M %p %Z")
    if chat_contexts:
        recent = "\n".join(
            (
                f"- {ctx['updated_at']} | {ctx['title']}\n"
                f"  last user: {ctx['last_user'] or '[none captured]'}\n"
                f"  last assistant: {ctx['last_assistant'] or '[none captured]'}"
            )
            for ctx in chat_contexts
        )
    else:
        recent = "- No recent chat context found."
    chronicle_resources = chronicle.get("resources", [])
    if isinstance(chronicle_resources, list) and chronicle_resources:
        chronicle_recent = "\n".join(
            f"- {entry['name']}\n{entry['text']}"
            for entry in chronicle_resources
            if isinstance(entry, dict) and isinstance(entry.get("name"), str) and isinstance(entry.get("text"), str)
        )
    else:
        chronicle_recent = "- No persisted Chronicle summaries are available yet."
    chronicle_live_images = chronicle.get("live_images", [])
    live_image_count = len(chronicle_live_images) if isinstance(chronicle_live_images, list) else 0
    return f"""You are generating a short spoken context update for the user.

Context:
- Current local time: {now}
- Current workspace: {workspace}
- Chronicle is currently {"running" if chronicle.get("running") else "not confirmed running"}.
- Latest Chronicle memory summaries:
{chronicle_recent}
- Live Chronicle screenshots attached: {live_image_count}
- Recent Codex chat context from the most recently updated chats:
{recent}

Instructions:
- Use the available Gmail, Google Calendar, and Google Drive connectors if available and useful.
- Use Chronicle as the main source for what the user has been actively doing and what they likely need to pick back up next.
- Use recent Codex chats as strong supporting context for what has been discussed, decided, or left unresolved.
- Use calendar and the last 10 received emails to judge upcoming obligations, deadlines, and external asks.
- Do not let any single source dominate automatically. Chronicle and chats describe active work context; calendar and email define timing and urgency.
- Before writing the final response, internally extract candidate tasks or obligations from all available sources and compare them.
- Weigh each candidate using urgency, importance, deadline proximity, time remaining, blocking impact, and whether it is reinforced by multiple sources.
- If Chronicle screenshots are attached, use them to infer the user's very recent work context before deciding what they should resume.
- When using Chronicle screenshots, focus on the main foreground work window and ignore small notifications, menu extras, or transient system alerts.
- Do not infer that the machine is locked unless the main Chronicle screenshot is clearly a full login or lock screen.
- If Chronicle memory summaries are present, treat them as high-value evidence of what the user has been doing recently.
- If Chronicle and recent chats both point to the same active workstream, strongly prefer that as the first thing to resume unless another task has a clearly tighter deadline within the next 48 hours.
- Do not let a routine administrative email outrank the user's live work context unless it is genuinely urgent, blocks current work, or has a near deadline.
- If live Chronicle context shows the user is actively in the middle of something right now, that task should usually appear first or second in the recommendation order.
- A task supported by multiple sources should usually outrank a single-source task, unless the single-source task has a clearly tighter deadline or higher impact.
- Use the recent chat context above to reason about what is most pressing based on recency and overall urgency, not just titles.
- Return plain text only.
- No markdown, no bullets, no headings.
- Do not greet the user and do not say Hi Boss.
- Start directly with the context update.
- Keep it concise and natural for speech: 3 to 4 sentences max.
- Keep each sentence short for speech, ideally under about 140 characters.
- Briefly cover:
  1. the most relevant upcoming calendar item or free block,
  2. the genuinely important email or theme after reviewing the last 10 received emails,
  3. the top 2 to 3 suggested next tasks in priority order, chosen after comparing all candidate tasks across Chronicle, chats, emails, and calendar.
- Make the priority order explicit in natural speech using phrasing like first, next, and then.
- Do not use phrases like hottest item or hottest email.
- If a connector is unavailable or empty, just skip it gracefully instead of mentioning failure.
"""


def split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    parts = [
        part.strip()
        for part in re.split(r"(?<=[,;:])\s+", sentence)
        if part.strip()
    ]
    if len(parts) <= 1:
        words = sentence.split()
        if not words:
            return []
        chunks: list[str] = []
        current = ""
        for word in words:
            candidate = f"{current} {word}".strip() if current else word
            if current and len(candidate) > max_chars:
                chunks.append(current)
                current = word
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks

    chunks: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current} {part}".strip() if current else part
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = part
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def split_for_speech(text: str, max_chars: int = 220) -> list[str]:
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(text.split()))
        if sentence.strip()
    ]
    if not sentences:
        return []

    chunks: list[str] = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            chunks.append(sentence)
            continue
        chunks.extend(split_long_sentence(sentence, max_chars))
    return chunks


def audio_paths_for_prefix(prefix: str, count: int) -> list[Path]:
    return [COQUI_OUT_DIR / f"{prefix}-{index}.m4a" for index in range(1, count + 1)]


def cleanup_audio_prefix(prefix: str) -> None:
    for path in COQUI_OUT_DIR.glob(f"{prefix}-*.m4a"):
        path.unlink(missing_ok=True)
    for path in COQUI_OUT_DIR.glob(f"{prefix}-*.json"):
        path.unlink(missing_ok=True)
    for path in TMP_DIR.glob(f"{prefix}-*.wav"):
        path.unlink(missing_ok=True)


def cleanup_legacy_runtime_audio() -> None:
    for prefix in LEGACY_RUNTIME_AUDIO_PREFIXES:
        cleanup_audio_prefix(prefix)


def render_audio_cache(python_bin: str, text: str, prefix: str = BRIEFING_AUDIO_PREFIX) -> list[str]:
    chunks = split_for_speech(text)
    cleanup_audio_prefix(prefix)
    for index, chunk in enumerate(chunks, start=1):
        run(
            [
                python_bin,
                str(ROOT / "coqui_lab.py"),
                "speak",
                chunk,
                "--output",
                f"{prefix}-{index}",
            ]
        )
    return [str(path) for path in audio_paths_for_prefix(prefix, len(chunks))]


def load_cache() -> dict | None:
    if not CACHE_PATH.exists():
        return None
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def cache_age_minutes(cache: dict) -> float | None:
    generated_at = cache.get("generated_at")
    if not isinstance(generated_at, str) or not generated_at.strip():
        return None
    try:
        generated = datetime.fromisoformat(generated_at)
    except ValueError:
        return None
    return (now_local() - generated).total_seconds() / 60.0


def cache_is_fresh(cache: dict | None, max_age_minutes: int) -> bool:
    if not cache:
        return False
    age = cache_age_minutes(cache)
    if age is None:
        return False
    audio_files = cache.get("audio_files")
    if not isinstance(audio_files, list) or not audio_files:
        return False
    if any(not Path(path).exists() for path in audio_files):
        return False
    return age <= max_age_minutes


def save_cache(text: str, chat_contexts: list[dict[str, str]], audio_files: list[str]) -> dict:
    ensure_dirs()
    payload = {
        "generated_at": now_local().isoformat(),
        "timezone": TIMEZONE,
        "text": text,
        "recent_chat_contexts": chat_contexts,
        "audio_files": audio_files,
    }
    CACHE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def play_greeting(python_bin: str) -> subprocess.Popen[bytes]:
    if has_prerendered_greeting_bank():
        return subprocess.Popen(
            [python_bin, str(ROOT / "coqui_lab.py"), "play-prerendered-greeting", "--play"],
            cwd=ROOT,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    return subprocess.Popen(
        [python_bin, str(ROOT / "coqui_lab.py"), "greeting", "--play"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def open_codex_app(workspace: Path) -> None:
    subprocess.Popen(
        ["codex", "app", str(workspace)],
        cwd=workspace,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def generate_briefing(workspace: Path, prompt: str, image_paths: list[Path]) -> str:
    with tempfile.NamedTemporaryFile("r+", encoding="utf-8", delete=False) as handle:
        output_path = Path(handle.name)

    try:
        cmd = [
            "codex",
            "exec",
            "-C",
            str(workspace),
            "--skip-git-repo-check",
            "-m",
            FAST_MODEL,
            "-c",
            f'model_reasoning_effort="{FAST_REASONING}"',
            "-o",
            str(output_path),
        ]
        for image_path in image_paths:
            cmd.extend(["-i", str(image_path)])
        cmd.extend(["--", prompt])
        run(
            cmd,
            capture_output=True,
        )
        text = output_path.read_text(encoding="utf-8").strip()
        return " ".join(text.split())
    finally:
        output_path.unlink(missing_ok=True)
        cleanup_chronicle_temp_images()


def refresh_cache(workspace: Path, python_bin: str, recent_chats: int) -> dict:
    chat_contexts = recent_chat_contexts(recent_chats)
    chronicle = chronicle_context()
    prompt = build_prompt(workspace, chat_contexts, chronicle)
    image_paths = chronicle.get("live_images", [])
    text = generate_briefing(
        workspace,
        prompt,
        [path for path in image_paths if isinstance(path, Path)],
    )
    audio_files = render_audio_cache(python_bin, text)
    return save_cache(text, chat_contexts, audio_files)


def spawn_background_refresh(workspace: Path, recent_chats: int) -> None:
    subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "wake_briefing.py"),
            "--refresh-only",
            "--workspace",
            str(workspace),
            "--recent-chats",
            str(recent_chats),
        ],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def play_audio_files(audio_files: list[str]) -> None:
    for audio_file in audio_files:
        run(["afplay", audio_file])


def live_fallback_briefing(workspace: Path, python_bin: str, recent_chats: int) -> dict:
    cache = refresh_cache(workspace, python_bin, recent_chats)
    play_audio_files(cache["audio_files"])
    return cache


def should_refresh_in_background(cache: dict | None, max_age_minutes: int) -> bool:
    if cache is None:
        return True
    age = cache_age_minutes(cache)
    if age is None:
        return True
    return age >= max_age_minutes / 2


def main() -> None:
    parser = argparse.ArgumentParser(description="Play a greeting, open Codex, and speak a cached or live briefing.")
    parser.add_argument("--workspace", default=str(WORKSPACE_DEFAULT))
    parser.add_argument("--recent-chats", type=int, default=DEFAULT_RECENT_CHATS)
    parser.add_argument("--max-cache-age-minutes", type=int, default=DEFAULT_MAX_CACHE_AGE_MINUTES)
    parser.add_argument("--no-open-app", action="store_true")
    parser.add_argument("--print-prompt", action="store_true")
    parser.add_argument("--refresh-only", action="store_true")
    parser.add_argument("--print-cache-status", action="store_true")
    args = parser.parse_args()

    ensure_dirs()
    cleanup_legacy_runtime_audio()
    cleanup_chronicle_temp_images()
    workspace = Path(args.workspace).resolve()
    python_bin = sys.executable
    chat_contexts = recent_chat_contexts(args.recent_chats)
    chronicle = chronicle_context()
    prompt = build_prompt(workspace, chat_contexts, chronicle)

    if args.print_prompt:
        print(prompt)
        cleanup_chronicle_temp_images()
        return

    cache = load_cache()
    if args.print_cache_status:
        print(json.dumps(
            {
                "has_cache": cache is not None,
                "age_minutes": cache_age_minutes(cache) if cache else None,
                "is_fresh": cache_is_fresh(cache, args.max_cache_age_minutes),
            },
            indent=2,
        ))
        cleanup_chronicle_temp_images()
        return

    if args.refresh_only:
        refreshed = refresh_cache(workspace, python_bin, args.recent_chats)
        print(refreshed["text"])
        return

    greeting_proc = play_greeting(python_bin)
    if not args.no_open_app:
        open_codex_app(workspace)

    if cache_is_fresh(cache, args.max_cache_age_minutes) and should_refresh_in_background(
        cache, args.max_cache_age_minutes
    ):
        spawn_background_refresh(workspace, args.recent_chats)

    greeting_proc.wait()

    if cache_is_fresh(cache, args.max_cache_age_minutes):
        print(cache["text"])
        play_audio_files(cache["audio_files"])
        return

    try:
        refreshed = live_fallback_briefing(workspace, python_bin, args.recent_chats)
        print(refreshed["text"])
    except subprocess.CalledProcessError:
        fallback = "Calendar and inbox refresh hit a snag. Open the app first and I will catch up from there."
        render_audio_cache(python_bin, fallback, prefix="live-fallback")
        play_audio_files([str(path) for path in audio_paths_for_prefix("live-fallback", len(split_for_speech(fallback)))])
        cleanup_audio_prefix("live-fallback")
        print(fallback)


if __name__ == "__main__":
    main()
