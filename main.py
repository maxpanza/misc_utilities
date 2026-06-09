"""Local push-to-talk dictation daemon for macOS.

Holds a Whisper model warm in memory and waits for signals from Karabiner:
  SIGUSR1 -> start recording   (Right Option pressed)
  SIGUSR2 -> stop, transcribe, paste at cursor   (Right Option released)
  SIGHUP  -> reload model from MODEL_FILE
  SIGTERM -> shut down cleanly
"""

import os
import queue
import signal
import subprocess
import sys
import threading
import time

import numpy as np
import sounddevice as sd
import mlx_whisper
from Quartz import (
    CGEventCreateKeyboardEvent,
    CGEventPost,
    CGEventSetFlags,
    kCGEventFlagMaskCommand,
    kCGHIDEventTap,
)

V_KEYCODE = 9  # ANSI 'v'

# Short name -> Hugging Face repo. Edit here to add models.
MODELS: dict[str, str] = {
    # multilingual (Italian + English)
    "tiny":       "mlx-community/whisper-tiny-mlx",
    "base":       "mlx-community/whisper-base-mlx",
    "small":      "mlx-community/whisper-small-mlx",
    "medium":     "mlx-community/whisper-medium-mlx",
    "turbo":      "mlx-community/whisper-large-v3-turbo",
    "turbo-q4":   "mlx-community/whisper-large-v3-turbo-q4",
    # english-only (smaller / more accurate at the same size)
    "tiny.en":    "mlx-community/whisper-tiny.en-mlx",
    "base.en":    "mlx-community/whisper-base.en-mlx",
    "small.en":   "mlx-community/whisper-small.en-mlx",
    "medium.en":  "mlx-community/whisper-medium.en-mlx",
}

DEFAULT_MODEL = "turbo-q4"

SAMPLE_RATE = 16000
MIN_DURATION = 0.3  # ignore accidental taps shorter than this (seconds)

STATE_DIR = os.path.expanduser("~/.dictation")
PIDFILE = os.path.join(STATE_DIR, "daemon.pid")
MODEL_FILE = os.path.join(STATE_DIR, "model")  # short name persisted here

START_SOUND = "/System/Library/Sounds/Tink.aiff"
STOP_SOUND = "/System/Library/Sounds/Pop.aiff"

# Signal handlers push event names here; the main loop consumes them.
events: queue.Queue[str] = queue.Queue()

# Currently active HF repo path. Updated on SIGHUP.
current_model: str = MODELS[DEFAULT_MODEL]


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def play(sound: str) -> None:
    subprocess.Popen(
        ["afplay", sound],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def resolve_model() -> str:
    """Pick the model repo for this run: MODEL_FILE > env var > DEFAULT_MODEL."""
    name: str | None = None
    if os.path.exists(MODEL_FILE):
        try:
            name = open(MODEL_FILE).read().strip() or None
        except OSError:
            name = None
    if not name:
        name = os.environ.get("DICTATION_MODEL")
    if not name:
        name = DEFAULT_MODEL
    if name not in MODELS:
        log(f"unknown model {name!r}, falling back to {DEFAULT_MODEL}")
        name = DEFAULT_MODEL
    return MODELS[name]


class Recorder:
    """Captures mic audio into memory between start() and stop()."""

    def __init__(self) -> None:
        self._frames: list[np.ndarray] = []
        self._stream: sd.InputStream | None = None

    def start(self) -> None:
        self._frames = []
        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            callback=self._on_audio,
        )
        self._stream.start()

    def _on_audio(self, indata, frames, time_info, status) -> None:
        self._frames.append(indata.copy())

    def stop(self) -> np.ndarray:
        assert self._stream is not None
        # abort() skips draining the device's in-flight buffer, unlike stop().
        # The dropped tail is post-key-release silence, so it's fine here.
        self._stream.abort()
        # close() blocks releasing the CoreAudio device; do it off the hot path.
        stream = self._stream
        threading.Thread(target=stream.close, daemon=True).start()
        self._stream = None
        if not self._frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self._frames, axis=0).flatten()


def transcribe(audio: np.ndarray) -> str:
    result = mlx_whisper.transcribe(audio, path_or_hf_repo=current_model)
    return result["text"].strip()


def warm_model() -> None:
    # A throwaway transcription forces the model to load now, so the first
    # real dictation is not slowed down by a cold start.
    transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))


def _press_cmd_v() -> None:
    down = CGEventCreateKeyboardEvent(None, V_KEYCODE, True)
    CGEventSetFlags(down, kCGEventFlagMaskCommand)
    CGEventPost(kCGHIDEventTap, down)
    up = CGEventCreateKeyboardEvent(None, V_KEYCODE, False)
    CGEventSetFlags(up, kCGEventFlagMaskCommand)
    CGEventPost(kCGHIDEventTap, up)


def paste(text: str) -> float:
    """Put text on the clipboard and paste it with Cmd+V.

    Returns the perf_counter timestamp at the instant Cmd+V was posted — that's
    the moment the user sees the paste. Clipboard restore happens after and is
    not part of the user-visible latency.
    """
    previous = subprocess.run(
        ["pbpaste"], capture_output=True, text=True
    ).stdout
    subprocess.run(["pbcopy"], input=text, text=True)
    _press_cmd_v()
    t_visible = time.perf_counter()
    time.sleep(0.2)  # let the focused app consume the clipboard before restoring
    subprocess.run(["pbcopy"], input=previous, text=True)
    return t_visible


def run() -> None:
    global current_model
    recorder = Recorder()
    recording = False

    while True:
        event = events.get()

        if event == "start" and not recording:
            recording = True
            recorder.start()
            play(START_SOUND)
            log("recording...")

        elif event == "stop" and recording:
            recording = False
            t0 = time.perf_counter()
            audio = recorder.stop()
            t_stop = time.perf_counter()
            play(STOP_SOUND)
            duration = len(audio) / SAMPLE_RATE
            if duration < MIN_DURATION:
                log(f"ignored ({duration:.2f}s, too short)")
                continue
            log(f"captured {duration:.1f}s, transcribing...")
            try:
                text = transcribe(audio)
            except Exception as exc:  # keep the daemon alive on any failure
                log(f"transcription error: {exc}")
                continue
            t_transcribe = time.perf_counter()
            log(f"result: {text!r}")
            t_paste_visible = paste(text) if text else t_transcribe
            log(
                f"timing: stop={1000*(t_stop-t0):.0f}ms "
                f"transcribe={1000*(t_transcribe-t_stop):.0f}ms "
                f"paste={1000*(t_paste_visible-t_transcribe):.0f}ms "
                f"total={1000*(t_paste_visible-t0):.0f}ms "
                f"(audio={duration:.2f}s, rtf={(t_transcribe-t_stop)/duration:.2f})"
            )

        elif event == "reload":
            new_model = resolve_model()
            if new_model == current_model:
                log(f"reload: already on {current_model}")
                continue
            log(f"switching model: {current_model} -> {new_model}")
            current_model = new_model
            try:
                warm_model()
                log("ready")
            except Exception as exc:
                log(f"model load failed: {exc}")

        elif event == "quit":
            if recording:
                recorder.stop()
            return


def main() -> None:
    global current_model

    os.makedirs(STATE_DIR, exist_ok=True)
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))

    signal.signal(signal.SIGUSR1, lambda *_: events.put("start"))
    signal.signal(signal.SIGUSR2, lambda *_: events.put("stop"))
    signal.signal(signal.SIGHUP,  lambda *_: events.put("reload"))
    signal.signal(signal.SIGTERM, lambda *_: events.put("quit"))

    current_model = resolve_model()
    log(f"loading model {current_model} (first run downloads the weights)...")
    warm_model()
    log("ready - hold Right Option to dictate")

    try:
        run()
    finally:
        if os.path.exists(PIDFILE):
            os.remove(PIDFILE)
        log("stopped")


if __name__ == "__main__":
    sys.exit(main())
