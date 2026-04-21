# Friday for Codex

`Friday for Codex` is a local macOS project that gives Codex a cinematic assistant-style wake-up flow.

The idea is simple:

- you say a wake phrase
- a short pre-rendered greeting plays in a polished voice
- Codex opens and gathers context
- a spoken briefing tells you what you should probably work on next

The long-term vibe is inspired by JARVIS/FRIDAY, but the implementation is practical and local-first.

## What this project does

Right now this project can:

- generate a custom assistant-style voice using Coqui XTTS v2
- keep a bank of pre-rendered greeting lines for fast startup
- open Codex and speak a cached briefing
- refresh that briefing in advance so wake-up feels more natural
- build the briefing from multiple sources:
  - Chronicle
  - recent Codex chats
  - recent email context
  - Google Calendar context

The briefing engine is trying to answer one useful question:

`What should I pick up next, based on what I was doing, what is coming up, and what is urgent?`

## Current architecture

There are two main scripts in this repo.

### `coqui_lab.py`

This handles the voice side.

It can:

- speak arbitrary text
- generate a random greeting
- pre-render the full greeting bank
- play a pre-rendered greeting instantly

### `wake_briefing.py`

This handles the wake-up flow.

It can:

- play the greeting
- open Codex
- use a cached briefing if it is still fresh
- refresh the briefing when needed
- speak the briefing sentence by sentence

## How the briefing is decided

The refresh logic currently looks at four kinds of context:

1. Chronicle
2. recent Codex chats
3. last 10 received emails
4. calendar context

The intended balance is:

- Chronicle + chats explain what you have actually been doing
- email + calendar explain urgency, deadlines, and outside asks

The model then tries to recommend the top `2-3` next tasks based on:

- urgency
- importance
- deadline proximity
- time remaining
- blocking impact
- overlap across multiple sources

## Chronicle support

This project already supports Chronicle in two ways:

1. If Chronicle memory summaries exist, they are used directly.
2. If Chronicle was only recently enabled and summaries are not ready yet, the project falls back to live Chronicle screenshot context.

This is important because Chronicle is meant to become the strongest signal for:

- what you were actively doing
- what you were reading
- what you should probably resume next

## Current status

This project is working, but it is still in an early practical stage, not a polished one-click product yet.

What is already working well:

- local voice generation
- pre-rendered greetings
- cached spoken briefings
- recent chat ordering by latest activity, not creation time
- cache cleanup and temp-file cleanup
- Chronicle integration path

What is still rough:

- fresh Chronicle setups are noisy at first because Chronicle needs some time to build better memory summaries
- the installer script is not built yet
- macOS automation setup is not packaged yet
- public onboarding is still manual

## Who this is for

This repo is for someone who:

- uses Codex regularly
- is comfortable with Python and terminal commands
- wants a voice-first local assistant workflow on macOS
- is okay with setting up a few things manually for now

If you are a 2nd-year engineering student who knows basic Python, terminal commands, and virtual environments, you should be able to understand and use this repo.

## Requirements

At the moment, assume the following:

- macOS
- Python 3.11 or similar modern Python
- `ffmpeg`
- Codex CLI/Desktop installed and working
- GitHub / Codex account already set up
- Gmail / Google Calendar connectors configured in Codex if you want those sources used
- Chronicle enabled in Codex if you want screen-aware context
- local XTTS model files placed in `xtts-model/`

### Python dependencies

The current Python dependencies are:

```txt
coqui-tts==0.27.5
transformers==4.57.6
torchcodec==0.11.1
```

Install them with:

```bash
python3 -m venv .venv-coqui
source .venv-coqui/bin/activate
pip install -r requirements-coqui.txt
```

## Important note about model files

This repo does **not** ship the XTTS model weights in GitHub.

You need the local XTTS files in:

```text
xtts-model/model.pth
xtts-model/config.json
xtts-model/speakers_xtts.pth
```

Without those files, `coqui_lab.py` will fail on startup.

This is intentional. Model files are large and should not live in the public source repo.

## Quick start

Clone the repo:

```bash
git clone https://github.com/mxdhavgautam/friday-for-codex.git
cd friday-for-codex
```

Create and activate a virtual environment:

```bash
python3 -m venv .venv-coqui
source .venv-coqui/bin/activate
pip install -r requirements-coqui.txt
```

Make sure `ffmpeg` is installed and your XTTS model files are in `xtts-model/`.

Then test the voice system:

```bash
python coqui_lab.py demo --play
python coqui_lab.py greeting --play
```

If that sounds right, pre-render the greeting bank:

```bash
python coqui_lab.py prerender-greetings
```

Then test the wake runner:

```bash
python wake_briefing.py
```

## Most useful commands

### Voice and greeting commands

```bash
python coqui_lab.py list-presets
python coqui_lab.py list-greetings
python coqui_lab.py demo --play
python coqui_lab.py speak "Your generated briefing text here." --play
python coqui_lab.py greeting --play
python coqui_lab.py greeting --seed 7 --play
python coqui_lab.py greeting --index 3 --play
python coqui_lab.py greeting --no-render
python coqui_lab.py prerender-greetings
python coqui_lab.py prerender-greetings --force
python coqui_lab.py play-prerendered-greeting --play
```

### Wake flow and cache commands

```bash
python wake_briefing.py
python wake_briefing.py --no-open-app
python wake_briefing.py --refresh-only
python wake_briefing.py --print-cache-status
python wake_briefing.py --print-prompt
python wake_briefing.py --recent-chats 10
```

## How the wake flow works

The intended flow is:

1. A wake phrase triggers the workflow.
2. A pre-rendered greeting plays immediately.
3. Codex opens.
4. A cached briefing is used if it is still fresh.
5. If the cache is stale, the project refreshes the context.
6. The final briefing is spoken sentence by sentence.

The reason for caching is simple:

live connector fetches and model reasoning take time, so if everything happens only after the wake phrase, the experience feels slow and awkward.

## Cache behaviour

This project is intentionally aggressive about cleanup.

It keeps:

- one current `latest_briefing.json`
- one current `cached-briefing-*.m4a/.json` set
- one greeting bank

It does **not** intentionally keep:

- old briefing generations
- old temporary WAV files
- temporary Chronicle image copies used for briefing refresh

So the repo should not keep filling up with useless runtime garbage after repeated refreshes.

## Output folders

At runtime, the project creates these folders:

- `out/coqui/` for final generated audio and metadata
- `tmp/` for temporary working files
- `cache/` for the latest briefing manifest

These are runtime outputs, not source code.

## Design choices

Some decisions in this repo are deliberate:

- no backward compatibility hacks
- local runtime data should stay local
- source repo should stay clean
- recent chats should be sorted by latest message activity
- voice output should feel natural, so briefing playback is sentence by sentence

## Limitations

Be aware of these current limitations:

- this is macOS-first right now
- `afplay` is used for local playback
- Chronicle context gets much better after it has been running for some time
- the install flow is still manual
- the uninstall flow is not built yet
- one-click automation setup is not built yet

## Roadmap

The most likely next steps are:

- add a proper install script
- add a clean uninstall script
- package macOS automation setup
- improve Chronicle-first reasoning once more Chronicle history exists
- reduce first-run setup friction

## Repo philosophy

This project is not trying to be a fake sci-fi demo.

It is trying to be a real local system that:

- sounds cool
- feels fast
- uses actual context
- stays understandable
- can eventually be installed by normal users without chaos

## License

No license has been added yet.

Until a license is added, treat this repo as source-visible but not automatically open for reuse.
