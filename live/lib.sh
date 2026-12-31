# Shared helpers for the Part 5 logs. Every command is printed with "$ " and then run, output captured as it came.
# `omega` and `python3` are taken from PATH (see live/README.md). P5 is this folder.
P5="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OMEGA=omega
PY=python3
command -v omega >/dev/null 2>&1 || { echo "omega is not on PATH. Install it with: npm install @future-agi/omega@1.17.2 (then add node_modules/.bin to PATH)" >&2; exit 1; }
mkdir -p "$P5/run-logs"
note() { printf '\n# %s\n' "$*"; }
run() { printf '\n$ %s\n' "$*"; eval "$@" 2>&1; printf '[exit %s]\n' "$?"; }
wait_port() { for i in $(seq 1 200); do curl -s -o /dev/null "http://127.0.0.1:$1/" && return 0; done; return 1; }
