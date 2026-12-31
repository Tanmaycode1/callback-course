# helper: run a command, append the command and its real output to $LOG
# usage: cd to the script's own folder; export LOG=<file>; . ./lib.sh; r '<command>'
# `omega` and `python3` are taken from PATH (see the README next to this file).
command -v omega >/dev/null 2>&1 || { echo "omega is not on PATH. Install it with: npm install @future-agi/omega@1.17.2 (then add node_modules/.bin to PATH)" >&2; exit 1; }
export OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off
[ -n "$LOG" ] && mkdir -p "$(dirname "$LOG")"
r() {
  printf '\n```console\n$ %s\n' "$*" >> "$LOG"
  out=$(eval "$*" 2>&1); code=$?
  printf '%s\n[exit %s]\n```\n' "$out" "$code" >> "$LOG"
  printf '$ %s\n%s\n[exit %s]\n' "$*" "$out" "$code"
}
note() { printf '\n%s\n' "$*" >> "$LOG"; }
