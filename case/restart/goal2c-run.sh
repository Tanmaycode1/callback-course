#!/bin/bash
cd "$(dirname "$0")" || exit 1
export LOG="$PWD/run-logs/goal2-exact-minute.md"
. ./lib.sh
note '## M7. Addendum to M6 (run by `goal2c-run.sh`): first look happens 3 hours late, and 7 days late, each on a fresh store (simulated clock again)'
r 'for pair in 3h:2026-12-31T10:10:00Z 7d:2027-01-07T07:10:00Z; do n=${pair%%:*}; now=${pair#*:}; echo "first tick $n late (now=$now): $(omega durable-task due-run --spec call-placer.agent.json --schedule-id late-$n --task-id call-brindlemere --cadence interval --interval-ms 600000 --last-run-at 2026-12-31T07:00:00Z --run-store g2m/late-$n.sqlite --now $now --input-template "PLACE CALL key={scheduleId}-{epochId}" | grep "^- " | head -1)"; omega runs list --run-store g2m/late-$n.sqlite | tail -1; done'
r 'pgrep -fl "standin_model|scheduler-tick|omega" | grep -v -E "pgrep|zsh -c|goal2c" | cut -c1-100; for p in 18941 18942 18943 18951 18952; do lsof -nP -iTCP:$p -sTCP:LISTEN; done; echo "[nothing listed above: no test process or listener is left]"'
