#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "out"
TMP_DIR = ROOT / "tmp"
COQUI_OUT_DIR = OUT_DIR / "coqui"
CACHE_ROOT = ROOT / ".cache"
MODEL_DIR = ROOT / "xtts-model"
MODEL_PATH = MODEL_DIR / "model.pth"
CONFIG_PATH = MODEL_DIR / "config.json"
SPEAKERS_PATH = MODEL_DIR / "speakers_xtts.pth"
GREETINGS_PATH = ROOT / "greetings.json"
DEFAULT_TEXT = "Hi Boss. Welcome back. Let me check what is on your agenda."


PRESETS = {
    "assistant-home-gloss": {
        "speaker": "Tammie Ema",
        "speed": 1.02,
        "temperature": 0.50,
        "top_p": 0.64,
        "top_k": 22,
        "repetition_penalty": 6.5,
        "length_penalty": 1.0,
        "pitch_semitones": 0.70,
        "split_sentences": False,
        "desc": "Slightly more lifted and polished than assistant-home.",
    },
}


DEFAULT_GREETINGS = [
    "Back with you, boss.",
    "At your service, boss.",
    "Online and ready, boss.",
    "Standing by, boss.",
    "Ready when you are, boss.",
    "Systems ready, boss.",
    "Welcome back, boss.",
    "All set here, boss.",
    "Good to have you back, boss.",
    "Right here, boss.",
    "Ready on your word, boss.",
    "On standby, boss.",
    "Everything's up, boss.",
    "Up and listening, boss.",
    "Back online, boss.",
    "Awaiting your lead, boss.",
    "Ready to move, boss.",
    "Here when you need me, boss.",
    "Standing by for the next move, boss.",
    "Systems online, boss.",
]

GREETING_BANK_PREFIX = "greeting-bank"


def bootstrap_runtime_env() -> None:
    TMP_DIR.mkdir(exist_ok=True)
    CACHE_ROOT.mkdir(exist_ok=True)
    (CACHE_ROOT / "pip").mkdir(exist_ok=True)
    (CACHE_ROOT / "huggingface").mkdir(exist_ok=True)
    (CACHE_ROOT / "xdg").mkdir(exist_ok=True)
    (CACHE_ROOT / "torchinductor").mkdir(exist_ok=True)
    os.environ.setdefault("TMPDIR", str(TMP_DIR))
    os.environ.setdefault("PIP_CACHE_DIR", str(CACHE_ROOT / "pip"))
    os.environ.setdefault("HF_HOME", str(CACHE_ROOT / "huggingface"))
    os.environ.setdefault("XDG_CACHE_HOME", str(CACHE_ROOT / "xdg"))
    os.environ.setdefault("TORCHINDUCTOR_CACHE_DIR", str(CACHE_ROOT / "torchinductor"))


bootstrap_runtime_env()

import torch
from TTS.api import TTS
from TTS.utils.synthesizer import Synthesizer


def ensure_dirs() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    TMP_DIR.mkdir(exist_ok=True)
    COQUI_OUT_DIR.mkdir(exist_ok=True)


def load_greetings() -> list[str]:
    if not GREETINGS_PATH.exists():
        GREETINGS_PATH.write_text(json.dumps(DEFAULT_GREETINGS, indent=2), encoding="utf-8")
        return list(DEFAULT_GREETINGS)
    data = json.loads(GREETINGS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not all(isinstance(item, str) and item.strip() for item in data):
        raise SystemExit(f"Invalid greetings file: {GREETINGS_PATH}")
    return [item.strip() for item in data]


def require_binary(name: str) -> None:
    if shutil.which(name) is None:
        raise SystemExit(f"Missing required binary: {name}")


def run(cmd: list[str], *, quiet: bool = False) -> None:
    kwargs = {}
    if quiet:
        kwargs["stdout"] = subprocess.DEVNULL
        kwargs["stderr"] = subprocess.DEVNULL
    subprocess.run(cmd, check=True, **kwargs)


def sanitize_filename(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip()).strip("-").lower()
    return slug[:96] or "speech"


def greeting_bank_stem(index: int, text: str) -> str:
    return f"{GREETING_BANK_PREFIX}-{index:02d}-{sanitize_filename(text)}"


def greeting_bank_mastered_path(index: int, text: str) -> Path:
    return mastered_path(greeting_bank_stem(index, text))


def cleanup_greeting_bank() -> None:
    for path in COQUI_OUT_DIR.glob(f"{GREETING_BANK_PREFIX}-*.m4a"):
        path.unlink(missing_ok=True)
    for path in COQUI_OUT_DIR.glob(f"{GREETING_BANK_PREFIX}-*.json"):
        path.unlink(missing_ok=True)
    for path in TMP_DIR.glob(f"{GREETING_BANK_PREFIX}-*.wav"):
        path.unlink(missing_ok=True)


def ffmpeg_master_filter(pitch_semitones: float = 0.0) -> str:
    chain = [
        "volume=-3dB,"
        "highpass=f=70,"
        "equalizer=f=210:t=q:w=0.9:g=0.7,"
        "equalizer=f=2400:t=q:w=1.1:g=1.0,"
        "equalizer=f=5200:t=q:w=1.0:g=0.6,"
        "acompressor=threshold=-19dB:ratio=1.8:attack=10:release=110:makeup=1.2,"
    ]
    if abs(pitch_semitones) > 1e-6:
        factor = 2 ** (pitch_semitones / 12.0)
        chain.append(f"asetrate=24000*{factor:.8f},")
        chain.append(f"atempo={1/factor:.8f},")
    chain.append("loudnorm=I=-16:LRA=8:TP=-1.5")
    return "".join(chain)


def auto_device() -> str:
    if torch.backends.mps.is_available():
        return "mps"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def load_tts(device: str | None = None) -> TTS:
    chosen_device = device or auto_device()
    if not MODEL_PATH.exists() or not CONFIG_PATH.exists() or not SPEAKERS_PATH.exists():
        raise SystemExit(
            "Missing local XTTS model files. Expected:\n"
            f"  {MODEL_PATH}\n"
            f"  {CONFIG_PATH}\n"
            f"  {SPEAKERS_PATH}"
        )
    tts = TTS(progress_bar=False)
    tts.synthesizer = Synthesizer(
        model_dir=str(MODEL_DIR),
        voice_dir=str(ROOT / "voices"),
        use_cuda=False,
    )
    tts.model_name = str(MODEL_DIR)
    tts.config = tts.synthesizer.tts_config
    return tts.to(chosen_device)


def mastered_path(stem: str) -> Path:
    return COQUI_OUT_DIR / f"{sanitize_filename(stem)}.m4a"


def raw_path(stem: str) -> Path:
    return TMP_DIR / f"{sanitize_filename(stem)}.wav"


def render_mastered(
    tts: TTS,
    text: str,
    stem: str,
    *,
    language: str,
    speaker: str | None = None,
    speaker_wav: list[str] | None = None,
    split_sentences: bool = False,
    speed: float = 1.0,
    temperature: float = 0.75,
    top_p: float = 0.85,
    top_k: int = 50,
    repetition_penalty: float = 10.0,
    length_penalty: float = 1.0,
    pitch_semitones: float = 0.0,
    play: bool = False,
    delete_after_play: bool = False,
    cache_speaker_as: str | None = None,
) -> Path:
    require_binary("ffmpeg")
    ensure_dirs()

    raw_wav = raw_path(stem)
    mastered = mastered_path(stem)
    meta_json = COQUI_OUT_DIR / f"{sanitize_filename(stem)}.json"

    kwargs = {
        "text": text,
        "language": language,
        "file_path": str(raw_wav),
        "split_sentences": split_sentences,
        "speed": speed,
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "repetition_penalty": repetition_penalty,
    }
    if abs(length_penalty - 1.0) > 1e-6:
        kwargs["length_penalty"] = length_penalty
    if speaker:
        kwargs["speaker"] = speaker
    if speaker_wav:
        kwargs["speaker_wav"] = speaker_wav
    if cache_speaker_as:
        kwargs["speaker"] = cache_speaker_as

    tts.tts_to_file(**kwargs)

    run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(raw_wav),
            "-af",
            ffmpeg_master_filter(pitch_semitones),
            "-ar",
            "48000",
            "-c:a",
            "aac",
            "-b:a",
            "224k",
            str(mastered),
        ],
        quiet=True,
    )

    meta = {
        "text": text,
        "language": language,
        "speaker": speaker,
        "speaker_wav": speaker_wav,
        "cache_speaker_as": cache_speaker_as,
        "split_sentences": split_sentences,
        "speed": speed,
        "temperature": temperature,
        "top_p": top_p,
        "top_k": top_k,
        "repetition_penalty": repetition_penalty,
        "length_penalty": length_penalty,
        "pitch_semitones": pitch_semitones,
        "raw_wav": None,
        "mastered_m4a": str(mastered),
    }
    meta_json.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    raw_wav.unlink(missing_ok=True)

    if play:
        run(["afplay", str(mastered)])
        if delete_after_play:
            mastered.unlink(missing_ok=True)
            meta_json.unlink(missing_ok=True)
            print(f"Deleted {mastered}")
            return mastered

    print(f"Saved {mastered}")
    return mastered


def resolve_synthesis(args: argparse.Namespace) -> dict:
    if args.preset:
        if args.preset not in PRESETS:
            raise SystemExit(f"Unknown preset '{args.preset}'. Use list-presets.")
        base = dict(PRESETS[args.preset])
    else:
        base = {
            "speaker": None,
            "speed": 1.0,
            "temperature": 0.75,
            "top_p": 0.85,
            "top_k": 50,
            "repetition_penalty": 10.0,
            "length_penalty": 1.0,
            "pitch_semitones": 0.0,
            "split_sentences": False,
            "desc": "",
        }

    if args.speaker:
        base["speaker"] = args.speaker
    if args.speed is not None:
        base["speed"] = args.speed
    if args.temperature is not None:
        base["temperature"] = args.temperature
    if args.top_p is not None:
        base["top_p"] = args.top_p
    if args.top_k is not None:
        base["top_k"] = args.top_k
    if args.repetition_penalty is not None:
        base["repetition_penalty"] = args.repetition_penalty
    if args.length_penalty is not None:
        base["length_penalty"] = args.length_penalty
    if args.pitch_semitones is not None:
        base["pitch_semitones"] = args.pitch_semitones
    if args.split_sentences:
        base["split_sentences"] = True
    if args.no_split_sentences:
        base["split_sentences"] = False

    return base


def pick_greeting_entry(args: argparse.Namespace) -> tuple[int, str]:
    greetings = load_greetings()
    if args.index is not None:
        if args.index < 0 or args.index >= len(greetings):
            raise SystemExit(f"Greeting index out of range: {args.index}")
        return args.index, greetings[args.index]
    rng = random.Random(args.seed)
    index = rng.randrange(len(greetings))
    return index, greetings[index]


def cmd_list_presets(_: argparse.Namespace) -> None:
    for name, preset in PRESETS.items():
        print(
            f"{name}: speaker={preset['speaker']} speed={preset['speed']} "
            f"temperature={preset['temperature']} top_p={preset['top_p']} "
            f"top_k={preset['top_k']} repetition_penalty={preset['repetition_penalty']} "
            f"pitch_semitones={preset['pitch_semitones']}  "
            f"{preset['desc']}"
        )


def cmd_demo(args: argparse.Namespace) -> None:
    cfg = resolve_synthesis(args)
    tts = load_tts(args.device)
    render_mastered(
        tts,
        text=args.text or DEFAULT_TEXT,
        stem=f"demo-{args.preset or cfg['speaker'] or 'reference'}",
        language=args.language,
        speaker=cfg["speaker"],
        split_sentences=cfg["split_sentences"],
        speed=cfg["speed"],
        temperature=cfg["temperature"],
        top_p=cfg["top_p"],
        top_k=cfg["top_k"],
        repetition_penalty=cfg["repetition_penalty"],
        length_penalty=cfg["length_penalty"],
        pitch_semitones=cfg["pitch_semitones"],
        play=args.play,
        delete_after_play=args.delete_after_play,
    )


def cmd_speak(args: argparse.Namespace) -> None:
    cfg = resolve_synthesis(args)
    tts = load_tts(args.device)
    speaker_wav = args.speaker_wav or None
    stem = args.output or args.text
    render_mastered(
        tts,
        text=args.text,
        stem=stem,
        language=args.language,
        speaker=cfg["speaker"] if not speaker_wav else None,
        speaker_wav=speaker_wav,
        split_sentences=cfg["split_sentences"],
        speed=cfg["speed"],
        temperature=cfg["temperature"],
        top_p=cfg["top_p"],
        top_k=cfg["top_k"],
        repetition_penalty=cfg["repetition_penalty"],
        length_penalty=cfg["length_penalty"],
        pitch_semitones=cfg["pitch_semitones"],
        play=args.play,
        delete_after_play=args.delete_after_play,
        cache_speaker_as=args.cache_speaker_as,
    )


def pick_greeting(args: argparse.Namespace) -> str:
    _, greeting = pick_greeting_entry(args)
    return greeting


def cmd_list_greetings(_: argparse.Namespace) -> None:
    for idx, greeting in enumerate(load_greetings()):
        print(f"{idx}: {greeting}")


def cmd_greeting(args: argparse.Namespace) -> None:
    _, text = pick_greeting_entry(args)
    print(text)
    if args.no_render:
        return
    cfg = resolve_synthesis(args)
    tts = load_tts(args.device)
    stem = args.output or f"greeting-{sanitize_filename(text)}"
    render_mastered(
        tts,
        text=text,
        stem=stem,
        language=args.language,
        speaker=cfg["speaker"],
        split_sentences=cfg["split_sentences"],
        speed=cfg["speed"],
        temperature=cfg["temperature"],
        top_p=cfg["top_p"],
        top_k=cfg["top_k"],
        repetition_penalty=cfg["repetition_penalty"],
        length_penalty=cfg["length_penalty"],
        pitch_semitones=cfg["pitch_semitones"],
        play=args.play,
        delete_after_play=args.delete_after_play,
    )


def cmd_prerender_greetings(args: argparse.Namespace) -> None:
    cfg = resolve_synthesis(args)
    greetings = load_greetings()
    if args.force:
        cleanup_greeting_bank()
    tts = load_tts(args.device)
    for index, text in enumerate(greetings):
        output_path = greeting_bank_mastered_path(index, text)
        if output_path.exists() and not args.force:
            print(f"Exists {output_path}")
            continue
        render_mastered(
            tts,
            text=text,
            stem=greeting_bank_stem(index, text),
            language=args.language,
            speaker=cfg["speaker"],
            split_sentences=cfg["split_sentences"],
            speed=cfg["speed"],
            temperature=cfg["temperature"],
            top_p=cfg["top_p"],
            top_k=cfg["top_k"],
            repetition_penalty=cfg["repetition_penalty"],
            length_penalty=cfg["length_penalty"],
            pitch_semitones=cfg["pitch_semitones"],
            play=False,
            delete_after_play=False,
        )


def cmd_play_prerendered_greeting(args: argparse.Namespace) -> None:
    index, text = pick_greeting_entry(args)
    print(text)
    output_path = greeting_bank_mastered_path(index, text)
    if not output_path.exists():
        raise SystemExit(
            f"Missing pre-rendered greeting: {output_path}\n"
            "Run `python coqui_lab.py prerender-greetings` first."
        )
    if args.play:
        run(["afplay", str(output_path)])
    else:
        print(output_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Coqui XTTS voice lab.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list-presets", help="List tuned assistant presets.").set_defaults(
        func=cmd_list_presets
    )
    sub.add_parser("list-greetings", help="List available randomized greeting lines.").set_defaults(
        func=cmd_list_greetings
    )

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--device", choices=["cpu", "mps", "cuda"], default=None)
    common.add_argument("--language", default="en")
    common.add_argument("--preset", default="assistant-home-gloss")
    common.add_argument("--speaker")
    common.add_argument("--speed", type=float)
    common.add_argument("--temperature", type=float)
    common.add_argument("--top-p", dest="top_p", type=float)
    common.add_argument("--top-k", dest="top_k", type=int)
    common.add_argument("--repetition-penalty", dest="repetition_penalty", type=float)
    common.add_argument("--length-penalty", dest="length_penalty", type=float)
    common.add_argument("--pitch-semitones", dest="pitch_semitones", type=float)
    common.add_argument("--split-sentences", action="store_true")
    common.add_argument("--no-split-sentences", action="store_true")
    common.add_argument("--play", action="store_true")
    common.add_argument(
        "--delete-after-play",
        action="store_true",
        help="Delete rendered audio, metadata, and temp wav after a successful local playback.",
    )

    demo = sub.add_parser("demo", help="Render the default demo line.", parents=[common])
    demo.add_argument("--text")
    demo.set_defaults(preset="assistant-home-gloss")
    demo.set_defaults(func=cmd_demo)

    speak = sub.add_parser("speak", help="Render arbitrary text.", parents=[common])
    speak.add_argument("text")
    speak.add_argument("--speaker-wav", nargs="+")
    speak.add_argument("--cache-speaker-as")
    speak.add_argument("--output")
    speak.set_defaults(func=cmd_speak)

    greeting = sub.add_parser(
        "greeting",
        help="Pick a random greeting and optionally render it.",
        parents=[common],
    )
    greeting.add_argument("--seed", type=int)
    greeting.add_argument("--index", type=int)
    greeting.add_argument("--no-render", action="store_true")
    greeting.add_argument("--output")
    greeting.set_defaults(func=cmd_greeting)

    prerender = sub.add_parser(
        "prerender-greetings",
        help="Pre-render the full greeting bank for instant playback later.",
        parents=[common],
    )
    prerender.add_argument("--force", action="store_true")
    prerender.set_defaults(func=cmd_prerender_greetings)

    play_prerendered = sub.add_parser(
        "play-prerendered-greeting",
        help="Play or print a greeting from the pre-rendered greeting bank.",
    )
    play_prerendered.add_argument("--seed", type=int)
    play_prerendered.add_argument("--index", type=int)
    play_prerendered.add_argument("--play", action="store_true")
    play_prerendered.set_defaults(func=cmd_play_prerendered_greeting)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    ensure_dirs()
    args.func(args)


if __name__ == "__main__":
    main()
