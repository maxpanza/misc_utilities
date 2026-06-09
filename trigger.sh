#!/bin/sh
# Karabiner calls this on Right Option down ("start") and up ("stop").
# Also used from the terminal to list/switch the active Whisper model.
#
# Usage:
#   ./trigger.sh start             # signal: begin recording
#   ./trigger.sh stop              # signal: end recording + transcribe
#   ./trigger.sh models            # list available models
#   ./trigger.sh model <name>      # switch active model (hot reload)
#   ./trigger.sh model             # show current model
STATE_DIR="$HOME/.dictation"
PIDFILE="$STATE_DIR/daemon.pid"
MODEL_FILE="$STATE_DIR/model"

# Keep this list in sync with MODELS in main.py.
MODELS="tiny base small medium turbo turbo-q4 tiny.en base.en small.en medium.en"

signal_daemon() {
  [ -f "$PIDFILE" ] || return 1
  kill "-$1" "$(cat "$PIDFILE")" 2>/dev/null
}

case "$1" in
  start)
    signal_daemon USR1
    ;;
  stop)
    signal_daemon USR2
    ;;
  models)
    echo "available models:"
    for m in $MODELS; do echo "  $m"; done
    echo
    if [ -f "$MODEL_FILE" ]; then
      echo "current: $(cat "$MODEL_FILE")"
    else
      echo "current: (default)"
    fi
    ;;
  model)
    if [ -z "$2" ]; then
      if [ -f "$MODEL_FILE" ]; then cat "$MODEL_FILE"; else echo "(default)"; fi
      exit 0
    fi
    # validate against known list
    found=0
    for m in $MODELS; do [ "$m" = "$2" ] && found=1; done
    if [ "$found" -ne 1 ]; then
      echo "unknown model: $2" >&2
      echo "run '$0 models' to see options" >&2
      exit 1
    fi
    mkdir -p "$STATE_DIR"
    printf '%s' "$2" > "$MODEL_FILE"
    if signal_daemon HUP; then
      echo "switched to $2 (daemon reloading)"
    else
      echo "saved $2 to $MODEL_FILE (daemon not running; will apply on next start)"
    fi
    ;;
  *)
    echo "usage: $0 {start|stop|models|model [name]}" >&2
    exit 2
    ;;
esac
exit 0
