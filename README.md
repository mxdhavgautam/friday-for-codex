# Friday for Codex

`Friday for Codex` is a local macOS project that gives Codex a voice-first wake-up flow.

You say your wake phrase, a fast pre-rendered greeting plays, Codex opens, and then you get a spoken briefing about what to pick up next.

This project is inspired by the JARVIS/FRIDAY vibe, but the implementation is practical. It is built for normal local use on a Mac, not as a fake movie demo.

## What It Does

- Plays a polished pre-rendered greeting immediately.
- Opens the Codex app/workspace.
- Uses a cached briefing so wake-up feels fast.
- Refreshes that briefing every 30 minutes with a macOS LaunchAgent.
- Speaks the final briefing sentence by sentence in a local XTTS voice.

## What The Briefing Uses

The briefing is generated from multiple sources together:

- Chronicle summaries
- the 10 most recently updated Codex chats
- the last 10 received emails
- Google Calendar context

The ranking logic tries to balance:

- urgency
- importance
- deadline proximity
- time remaining
- blocking impact
- whether the same task shows up across multiple sources

Important: this project does **not** use live Chronicle screenshots anymore.

It uses:

- Chronicle summary files when they exist
- recent chats, email, and calendar when Chronicle summaries are not ready yet

That keeps the refresh path lighter and more stable.

## How The Wake Flow Works

1. Your wake phrase triggers a script or macOS shortcut.
2. A pre-rendered greeting plays immediately.
3. Codex opens.
4. The latest cached briefing is spoken.
5. In the background, the cache keeps getting refreshed every 30 minutes.

The greeting and briefing are separate on purpose.

The greeting is instant. The real context work happens earlier through scheduled refreshes, so the wake-up experience feels much smoother.

## Requirements

You need:

- macOS
- Homebrew
- Codex CLI already installed and working
- Codex logged in with the connectors you want to use
- Chronicle enabled in Codex if you want Chronicle-based work context

Useful but separate from this repo:

- a macOS Vocal Shortcut, Siri Shortcut, or any other wake-phrase trigger

This repo does **not** create the wake phrase for you. It prepares the local voice, briefing, cache, and refresh automation.

## Quick Start

Clone the repo:

```bash
git clone https://github.com/mxdhavgautam/friday-for-codex.git
cd friday-for-codex
```

Run the installer:

```bash
./install.sh
```

That one command will:

- install `python@3.11` through Homebrew if needed
- install `ffmpeg` through Homebrew if needed
- create `.venv-coqui`
- install the Python dependencies
- download the XTTS model into `xtts-model/`
- pre-render the greeting bank
- build the first cached briefing
- install the 30-minute LaunchAgent refresh job

After that, test the manual flow:

```bash
source .venv-coqui/bin/activate
python wake_briefing.py
```

## Manual Commands

Useful commands after install:

```bash
source .venv-coqui/bin/activate
python coqui_lab.py list-greetings
python coqui_lab.py greeting --play
python coqui_lab.py play-prerendered-greeting --play
python wake_briefing.py
python wake_briefing.py --refresh-only
python wake_briefing.py --print-cache-status
```

## macOS Automation

This project installs a LaunchAgent that refreshes the briefing every 30 minutes.

Useful automation commands:

```bash
source .venv-coqui/bin/activate
python automation/manage_launch_agent.py status
python automation/manage_launch_agent.py run-now
python automation/manage_launch_agent.py uninstall
```

What the LaunchAgent does:

- runs `automation/refresh_runner.py`
- refreshes the cache every 30 minutes
- skips duplicate work when the cache is still fresh
- writes logs into `logs/`

## Uninstall

To remove the project-owned runtime setup:

```bash
./uninstall.sh
```

This removes:

- `.venv-coqui`
- `xtts-model/`
- `out/`
- `tmp/`
- `cache/`
- `.cache/`
- LaunchAgent setup for this project

It does **not** delete the source files of the repo.

It also does **not** delete your general Codex app login or your global connector setup.

## Project Layout

Main files:

- `coqui_lab.py`: voice generation and greeting-bank commands
- `wake_briefing.py`: main wake and briefing flow
- `automation/refresh_runner.py`: scheduled refresh runner
- `automation/manage_launch_agent.py`: LaunchAgent install/status/run/uninstall helper
- `install.sh`: one-command local install
- `uninstall.sh`: project-owned runtime cleanup

Main runtime folders:

- `out/coqui/`: final generated audio
- `tmp/`: temporary audio files during rendering
- `cache/`: latest briefing manifest
- `.cache/`: local package/model/runtime caches
- `logs/`: LaunchAgent and refresh logs

## Design Choices

Some choices here are intentional:

- no backward-compatibility hacks
- keep runtime data inside the project folder
- keep only one active briefing cache at a time
- clean temporary files after refresh
- sort chats by latest activity, not by creation time
- prefer Chronicle summaries over heavier live screen capture tricks

## Limitations

Current limitations:

- macOS only
- depends on Codex being installed already
- depends on Codex connectors being available if you want email/calendar context
- Chronicle is most useful after it has had some time to build summaries
- wake phrase setup is still a manual macOS step outside this repo

## Current Status

This project is already usable.

The install and uninstall scripts have been tested from a clean local copy, including:

- fresh install
- first briefing refresh
- LaunchAgent setup
- uninstall cleanup

So this is no longer just a loose prototype. It now has a real local setup flow.

## License

No license has been added yet.

Until a license is added, treat this repo as source-visible but not automatically open for reuse.
