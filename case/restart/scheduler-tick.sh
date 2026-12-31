#!/bin/bash
# The "scheduler": every 5 s ask Omega whether the call is due, and queue it if so.
# usage: scheduler-tick.sh <schedule-id> <run-store> <last-run-at-iso>
# The call is due at <last-run-at> + 10 minutes. Omega names that epoch after the due time, and the
# run's input carries "key=<schedule-id>-<epoch-id>" as the idempotency key for the stand-in dialer.
cd "$(dirname "$0")" || exit 1
. ./lib.sh
while true; do
  line=$(omega durable-task due-run --spec call-placer.agent.json --schedule-id "$1" --task-id call-brindlemere \
      --cadence interval --interval-ms 600000 --last-run-at "$3" \
      --input-template 'PLACE CALL key={scheduleId}-{epochId}' --run-store "$2" 2>&1 | grep '^- ')
  echo "$(date -u +%H:%M:%SZ) tick $line"
  sleep 5
done
