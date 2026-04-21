#!/usr/bin/env python3
from __future__ import annotations

import argparse
import warnings
from pathlib import Path

from huggingface_hub import snapshot_download
from huggingface_hub.utils import disable_progress_bars


ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = ROOT / "xtts-model"
REQUIRED_FILES = ("model.pth", "config.json", "speakers_xtts.pth", "vocab.json", "hash.md5")
REPO_ID = "coqui/XTTS-v2"


def has_required_files(target: Path) -> bool:
    return all((target / name).exists() for name in REQUIRED_FILES)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download the XTTS v2 model files into the local project.")
    parser.add_argument("--target-dir", default=str(MODEL_DIR))
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    target = Path(args.target_dir).resolve()
    target.mkdir(parents=True, exist_ok=True)
    disable_progress_bars()
    warnings.filterwarnings(
        "ignore",
        message="`local_dir_use_symlinks` parameter is deprecated and will be ignored.",
        category=UserWarning,
    )

    if has_required_files(target) and not args.force:
        print(f"XTTS model already present in {target}")
        return

    snapshot_download(
        repo_id=REPO_ID,
        local_dir=str(target),
        local_dir_use_symlinks=False,
        allow_patterns=list(REQUIRED_FILES),
    )
    missing = [name for name in REQUIRED_FILES if not (target / name).exists()]
    if missing:
        raise SystemExit(f"XTTS download incomplete. Missing: {', '.join(missing)}")
    print(f"XTTS model ready in {target}")


if __name__ == "__main__":
    main()
