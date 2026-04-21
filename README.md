# Friday-Inspired Voice Lab

This folder is now trimmed down to one contained local voice setup only.

- Engine: Coqui XTTS v2
- Active preset: `assistant-home-gloss`
- Voice identity: built-in `Tammie Ema`
- Model files: stored locally in `xtts-model/`
- Python environment: stored locally in `.venv-coqui/`

Nothing should depend on `~/Library/Application Support/tts` anymore.

## What remains

- `coqui_lab.py`: the only voice script we need
- `requirements-coqui.txt`: pinned Python deps
- `.venv-coqui/`: local virtualenv
- `xtts-model/`: local XTTS model files

## Quick use

```bash
cd /Users/mxdhavgautam/CursorRandomStuffLocal/friday-inspired-voice
source .venv-coqui/bin/activate
python coqui_lab.py demo --play
python coqui_lab.py greeting --play
python coqui_lab.py prerender-greetings
python coqui_lab.py play-prerendered-greeting --play
python coqui_lab.py speak "Your calendar is clear until three this afternoon." --play
```

## Notes

- `demo` and `speak` default to `assistant-home-gloss`
- `greeting` picks a random startup line from `greetings.json`
- output is written under `out/coqui/`
- temporary wav files are written under `tmp/`

If you want a totally fresh cleanup later, `out/` and `tmp/` can be deleted anytime and they will be recreated on demand.

## Greeting flow

For the wake-up automation, the intended pattern is:

1. `python coqui_lab.py greeting --play`
2. open Codex and send the briefing prompt
3. when the briefing text is ready, read it with:

```bash
python coqui_lab.py speak "Your generated briefing text here." --play
```

Useful helpers:

```bash
python coqui_lab.py list-greetings
python coqui_lab.py greeting --seed 7 --play
python coqui_lab.py greeting --index 3 --play
python coqui_lab.py greeting --no-render
python coqui_lab.py prerender-greetings
python coqui_lab.py prerender-greetings --force
python coqui_lab.py play-prerendered-greeting --play
```

## Wake briefing runner

There is also a local runner that does the whole wake sequence:

1. plays a randomized greeting
2. opens Codex in the workspace
3. uses a cached connector-aware briefing if one is fresh
4. falls back to a live refresh only when needed
5. reads the context aloud sentence by sentence
6. keeps a background refresh path available for the next wake

Run it like this:

```bash
cd /Users/mxdhavgautam/CursorRandomStuffLocal/friday-inspired-voice
source .venv-coqui/bin/activate
python wake_briefing.py
```

Useful options:

```bash
python wake_briefing.py --no-open-app
python wake_briefing.py --recent-chats 5
python wake_briefing.py --refresh-only
python wake_briefing.py --print-cache-status
python wake_briefing.py --print-prompt
```

Notes:

- the wake runner sorts `~/.codex/session_index.jsonl` by `updated_at`, so recent-chat hints follow the latest message activity rather than creation order
- only one cached briefing is kept at a time: refreshes overwrite `cache/latest_briefing.json` and replace the current `cached-briefing-*.m4a` set
- if the greeting bank has been pre-rendered, wake uses those ready-made greeting files instead of synthesizing a greeting live
- the spoken briefing is sentence-by-sentence, with a fallback split only if a single sentence is too long for XTTS
- the best low-latency setup is to run `python wake_briefing.py --refresh-only` on a schedule so the cache stays warm
- the refresh path uses `gpt-5.4-mini` with a higher-quality reasoning setting because it runs off the critical wake path
- the live fallback path is still slower because it has to fetch fresh connector context before speaking
