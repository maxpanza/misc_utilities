# dictation

Local push-to-talk dictation for macOS. Hold **Right Option**, speak (English or
Italian), release — the transcribed text is pasted wherever your cursor is.

Runs fully offline on Apple Silicon using Whisper via Apple's MLX framework.
No cloud, no subscription. Default model is `large-v3-turbo-q4` (a 4-bit
quantized turbo — ~2× faster than full turbo at near-identical accuracy);
you can swap to smaller models on the fly (see [Switching models](#switching-models)).

## How it works

1. A background daemon (`main.py`) keeps the Whisper model warm in memory.
2. Karabiner maps Right Option to the daemon: key down starts recording, key up
   stops it, transcribes, and pastes.
3. Text is pasted by copying to the clipboard and synthesizing Cmd+V (the
   clipboard is restored afterwards).

## Setup

### 1. Install dependencies

```sh
cd ~/dictation
uv sync
```

### 2. Try it once in the foreground

```sh
uv run python main.py
```

The first run downloads the model (~1 GB for the default) to `~/.cache/huggingface`. Wait for
`ready - hold Right Option to dictate`. macOS will prompt for **Microphone**
access — allow it. Leave this running for the next steps, then Ctrl+C when done.

### 3. Import the Karabiner rule

- Copy the rule into Karabiner's assets folder:

  ```sh
  mkdir -p ~/.config/karabiner/assets/complex_modifications
  cp karabiner/dictation.json ~/.config/karabiner/assets/complex_modifications/
  ```

- Open **Karabiner-Elements → Complex Modifications → Add rule** and enable
  *"Hold Right Option to dictate"*.

> Note: this repurposes Right Option — it no longer acts as a modifier key.

### 4. Grant Accessibility permission

Pasting needs Accessibility access. The first dictation triggers a prompt, or
add it manually under **System Settings → Privacy & Security → Accessibility**.
The process to authorize is `uv` (or your terminal, while testing).

### 5. Run it automatically at login

```sh
cp com.dictation.daemon.plist ~/Library/LaunchAgents/
launchctl load ~/Library/LaunchAgents/com.dictation.daemon.plist
```

The daemon now starts on login and restarts if it crashes. You never activate
it manually.

To stop / remove it:

```sh
launchctl unload ~/Library/LaunchAgents/com.dictation.daemon.plist
```

## Usage

Hold Right Option, speak, release. A *tink* marks the start of recording, a
*pop* marks the end. Language is auto-detected per utterance, so English and
Italian both work without switching anything.

## Switching models

The active model is stored in `~/.dictation/model` and survives restarts. Swap
it with `trigger.sh`:

```sh
./trigger.sh models             # list available + show current
./trigger.sh model              # print current
./trigger.sh model small.en     # hot-swap (sends SIGHUP, daemon reloads in place)
```

The first time you load a given model, MLX downloads the weights from Hugging
Face into `~/.cache/huggingface/hub/` — after that it's cached. Watch progress
with:

```sh
tail -f ~/.dictation/daemon.log
```

When you see `ready`, the new model is warm and the next Right Option press
will use it.

If the daemon isn't running when you switch, the choice is just written to
`~/.dictation/model` and will take effect on the next start:

```sh
launchctl kickstart -k gui/$(id -u)/com.dictation.daemon
```

To revert to the built-in default (`turbo-q4`):

```sh
rm ~/.dictation/model && ./trigger.sh model turbo-q4
```

### Available models

Defined in `MODELS` at the top of `main.py`. Smaller = faster + lighter on RAM,
at some cost in accuracy. `.en` variants are English-only and noticeably better
than the multilingual model of the same size.

| Short name   | Params | Languages       | Notes                                    |
|--------------|--------|-----------------|------------------------------------------|
| `tiny`       | ~39M   | multilingual    | fastest, weakest                         |
| `base`       | ~74M   | multilingual    |                                          |
| `small`      | ~244M  | multilingual    | sweet spot for IT+EN                     |
| `medium`     | ~769M  | multilingual    |                                          |
| `turbo`      | ~800M  | multilingual    | full-precision turbo                     |
| `turbo-q4`   | ~800M  | multilingual    | **default** — 4-bit quantized turbo      |
| `tiny.en`    | ~39M   | English only    |                                          |
| `base.en`    | ~74M   | English only    |                                          |
| `small.en`   | ~244M  | English only    | great EN-only sweet spot                 |
| `medium.en`  | ~769M  | English only    |                                          |

## Notes

- **Energy**: idle cost is effectively zero — the daemon just waits. It holds
  ~1.5–2 GB of RAM to keep the model warm. Transcription is a brief CPU/GPU
  burst of a second or two; negligible for battery.
- **Logs**: `~/.dictation/daemon.log` and `~/.dictation/daemon.err`.
- **Accuracy**: very short clips (<0.3 s) are ignored as accidental taps.
- If Italian/English mix *within a single sentence* trips up auto-detection,
  the simplest fix is one dictation per language.

## Files

| File | Purpose |
|------|---------|
| `main.py` | The dictation daemon |
| `trigger.sh` | Tiny script Karabiner calls on key down/up |
| `karabiner/dictation.json` | Karabiner complex-modification rule |
| `com.dictation.daemon.plist` | LaunchAgent for auto-start at login |
