#!/bin/bash
# Goal 2, second part: kill a worker in the MIDDLE of a run. Appends to the Goal 2 log.
cd "$(dirname "$0")" || exit 1
export LOG="$PWD/run-logs/goal2-exact-minute.md"
. ./lib.sh
export STANDIN_KEY=unused
mkdir -p g2m g2
# The stand-in dialer is normally left running by goal2-run.sh. If it is not running, start it.
if ! kill -0 "$(cat g2/standin.pid 2>/dev/null)" 2>/dev/null; then python3 standin_model.py 18941 g2/standin > g2/standin.out 2>&1 & echo $! > g2/standin.pid; sleep 1; fi
WF="--run-store g2m/runs.sqlite --provider chat-completions --provider-id standin-dialer --base-url http://127.0.0.1:18941/v1 --model standin-dialer --api-key-env STANDIN_KEY"; export WF
alive() { for f in "$@"; do if kill -0 $(cat g2m/$f.pid) 2>/dev/null; then echo "$f alive"; else echo "$f DEAD"; fi; done; }
bgworker() { omega worker $WF --watch --poll-ms 1000 --worker-id $1 > g2m/$1.log 2>&1 & echo $! > g2m/$1.pid; echo "started $1 pid $(cat g2m/$1.pid)"; }
runs() { omega runs list --run-store g2m/runs.sqlite --json | python3 -c '
import sys,json
for r in json.load(sys.stdin)["runs"]:
    m=r.get("metadata") or {}
    print(r["id"][:20],r["status"],"worker="+str(m.get("assignedWorkerId")),"recoveredBy="+str(m.get("recoveredByWorkerId")),"started="+str(r.get("startedAt")),"ended="+str(r.get("endedAt")),"output="+repr((r.get("output") or {}).get("content")))'; }

note '---'
note '# Goal 2, second part: kill a worker in the MIDDLE of a run'
note 'Same stand-in dialer (still running from the first part, or started by this script), new run store `g2m/runs.sqlite`, new stand-in log lines only for keys starting `midrun-`. The run input carries `slow=N`, which makes the stand-in hold the "call" open for N seconds, so the run takes long enough to kill.'
note 'Helpers (defined in `goal2b-run.sh`):'
note '```sh
WF="--run-store g2m/runs.sqlite --provider chat-completions --provider-id standin-dialer --base-url http://127.0.0.1:18941/v1 --model standin-dialer --api-key-env STANDIN_KEY"
bgworker <id>   # omega worker $WF --watch --poll-ms 1000 --worker-id <id> > g2m/<id>.log 2>&1 &   (PID saved)
alive <id>...   # kill -0 on each saved PID
runs            # omega runs list --run-store g2m/runs.sqlite --json, one line per run
```'

note '## M1. SIGKILL the worker 8 s into a 40 s run'
r 'kill -0 $(cat g2/standin.pid) && echo "standin alive"'
r 'omega run --spec call-placer.agent.json --input "PLACE CALL key=midrun-1 slow=40" --durable --queued --run-store g2m/runs.sqlite 2>&1 | tail -2'
r 'bgworker M-worker-1; sleep 8; date -u +%H:%M:%SZ; runs; grep midrun-1 g2/standin/attempts.log'
r 'kill -9 $(cat g2m/M-worker-1.pid); sleep 1; alive M-worker-1; date -u +%H:%M:%SZ; runs'
r 'sleep 36; date -u +%H:%M:%SZ; grep midrun-1 g2/standin/attempts.log; runs'
note '## M2. A new worker with no recovery option does not touch the stuck run'
r 'omega worker $WF --worker-id M-worker-2 --json | grep -E "\"dispatched\"|\"stoppedReason\"|\"reason\": \"No|\"reason\": \"Drained"; runs'
r 'bgworker M-worker-2b; sleep 15; runs; kill -9 $(cat g2m/M-worker-2b.pid); sleep 1; alive M-worker-2b'
note '## M3. A worker with `--recover-stale-after-ms 10000` takes the stuck run and runs it again from the start'
r 'date -u +%H:%M:%SZ; omega worker $WF --worker-id M-worker-3 --recover-stale-after-ms 10000 --json | grep -E "\"dispatched\"|\"stoppedReason\"|Recovered|recoveredAt|recoveredByWorkerId|\"reason\": \"Drained" | sort -u; date -u +%H:%M:%SZ'
r 'runs; omega runs get $(omega runs list --run-store g2m/runs.sqlite | awk "NR==2{print \$1}") --run-store g2m/runs.sqlite'
r 'grep midrun-1 g2/standin/attempts.log; echo ---; grep midrun-1 g2/standin/calls-placed.log; echo ---; grep midrun-1 g2/standin/duplicates-suppressed.log'
note '## M4. Does a short `--recover-stale-after-ms` steal a run from a worker that is still alive?'
r 'omega run --spec call-placer.agent.json --input "PLACE CALL key=midrun-2 slow=30" --durable --queued --run-store g2m/runs.sqlite 2>&1 | tail -2'
r 'bgworker M-worker-4; sleep 12; date -u +%H:%M:%SZ; alive M-worker-4; runs | grep -v M-worker-3'
r 'date -u +%H:%M:%SZ; omega worker $WF --worker-id M-worker-5 --recover-stale-after-ms 5000 --json | grep -E "\"dispatched\"|\"stoppedReason\"|Recovered|recoveredByWorkerId|\"reason\": \"No|\"reason\": \"Drained" | sort -u; date -u +%H:%M:%SZ; alive M-worker-4'
r 'sleep 25; date -u +%H:%M:%SZ; runs | grep -v M-worker-3; grep midrun-2 g2/standin/attempts.log; echo ---; grep midrun-2 g2/standin/calls-placed.log; echo ---; grep midrun-2 g2/standin/duplicates-suppressed.log; echo "[grep exit $?]"'
r 'kill -9 $(cat g2m/M-worker-4.pid); sleep 1; alive M-worker-4'
note '## M5. SIGTERM (a polite stop) 5 s into a 20 s run'
r 'omega run --spec call-placer.agent.json --input "PLACE CALL key=midrun-3 slow=20" --durable --queued --run-store g2m/runs.sqlite 2>&1 | tail -2'
r 'bgworker M-worker-6; sleep 5; date -u +%H:%M:%SZ; runs | grep -E "running|queued"; kill -TERM $(cat g2m/M-worker-6.pid); sleep 2; alive M-worker-6; runs | grep -v -E "M-worker-3|midrun-2"'
r 'sleep 22; date -u +%H:%M:%SZ; alive M-worker-6; omega runs list --run-store g2m/runs.sqlite; grep midrun-3 g2/standin/attempts.log; cat g2m/M-worker-6.log | cut -c1-400'
note '## M6. How late may a `durable-task due-run` schedule be? (simulated clock: `--now` is passed by hand, nothing waits)'
r 'D="--spec call-placer.agent.json --schedule-id late-test --task-id call-brindlemere --cadence interval --interval-ms 600000 --last-run-at 2026-12-31T07:00:00Z --run-store g2m/late.sqlite"; for now in 2026-12-31T07:09:59Z 2026-12-31T07:10:00Z 2026-12-31T07:11:30Z 2026-12-31T10:10:00Z 2027-01-07T07:10:00Z; do echo "now=$now: $(omega durable-task due-run $D --now $now --input-template "PLACE CALL key={scheduleId}-{epochId}" | grep "^- ")"; done; omega runs list --run-store g2m/late.sqlite'
note '## Cleanup for all of Goal 2'
r 'kill -9 $(cat g2m/M-worker-6.pid) 2>/dev/null; kill $(cat g2/standin.pid); sleep 1; for f in g2/*.pid g2m/*.pid; do kill -0 $(cat $f) 2>/dev/null && echo "$f STILL ALIVE"; done; for p in 18941 18942 18943; do lsof -nP -iTCP:$p -sTCP:LISTEN; done; echo "[nothing listed above means every process and listener from this log is gone]"'
echo GOAL2-PART2-DONE
