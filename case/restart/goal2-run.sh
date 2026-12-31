#!/bin/bash
# Goal 2 orchestrator. Every step goes through r(), which writes the command and its real output to the log.
cd "$(dirname "$0")" || exit 1
export LOG="$PWD/run-logs/goal2-exact-minute.md"
. ./lib.sh
export STANDIN_KEY=unused
mkdir -p g2
WORKER_FLAGS="--provider chat-completions --provider-id standin-dialer --base-url http://127.0.0.1:18941/v1 --model standin-dialer --api-key-env STANDIN_KEY"
until_ts() { while [ "$(date +%s)" -lt "$1" ]; do sleep 1; done; date -u +%H:%M:%SZ; }
killtree() { for p in $(pgrep -P "$1") "$1"; do kill -9 "$p"; done; }
start_srv() { # start_srv <name> <port>: omega serve on loopback, wait for /health
  ( cd g2/srv-$1 || exit 1; omega serve --host 127.0.0.1 --port $2 --token-file .omega/serve/token --create-token-file --no-studio >> ../srv-$1.log 2>&1 & echo $! > ../srv-$1.pid )
  for i in $(seq 1 30); do curl -s http://127.0.0.1:$2/health | grep -q '"status":"ok"' && break; sleep 1; done
  echo "srv-$1 pid $(cat g2/srv-$1.pid) health: $(curl -s http://127.0.0.1:$2/health) at $(date -u +%H:%M:%SZ)"; }
start_worker() { # start_worker <store-letter> <worker-id>
  omega worker --run-store g2/$1.sqlite --watch --poll-ms 1000 --worker-id $2 $WORKER_FLAGS > g2/$2.log 2>&1 & echo $! > g2/$2.pid; echo "started $2 pid $(cat g2/$2.pid)"; }
start_tick() { # start_tick <store-letter> <n>
  ./scheduler-tick.sh callback-$1 g2/$1.sqlite $LAST >> g2/$1-ticks.log 2>&1 & echo $! > g2/$1-tick-$2.pid; echo "started scheduler $1 #$2 pid $(cat g2/$1-tick-$2.pid)"; }
alive() { for f in "$@"; do if kill -0 $(cat g2/$f.pid) 2>/dev/null; then echo "$f alive"; else echo "$f DEAD"; fi; done; }
runline() { # one line per run in a local store: id, status, worker, key, started
  omega runs list --run-store $1 --json 2>/dev/null | python3 -c '
import sys,json
d=json.load(sys.stdin); rs=d.get("runs",d) if isinstance(d,dict) else d
print("runs in store:",len(rs))
for r in rs:
    m=r.get("metadata") or {}
    print(r["id"],r["status"],"worker="+str(m.get("assignedWorkerId")),"epoch="+str(m.get("durableTaskEpochId")),"started="+str(r.get("startedAt")),"output="+repr((r.get("output") or {}).get("content")))'; }

cat > "$LOG" <<'HDR'
# Goal 2: restart at the exact minute

Real commands and real output, in order. Run in `case/restart` on macOS by `goal2-run.sh` (bash), which sends every step through `r()` in `lib.sh`; `[exit N]` lines are added by that wrapper. `@future-agi/omega` 1.17.2, `OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off`. Times are UTC.

No real call is placed. "Place the call" is `standin_model.py`: a loopback-only (127.0.0.1:18941) fake model endpoint. Each time an Omega worker really executes a run it must ask its model, so each execution appends `ATTEMPT-START` to `g2/standin/attempts.log`. The stand-in then "places the call" once per idempotency key (`calls-placed.log`) and records repeats in `duplicates-suppressed.log`.

Four things are due at the same minute T and face the same outage:

| | mechanism | what is killed at T-5 s | restarted |
|---|---|---|---|
| A | local `omega durable-task due-run` (5 s loop, `scheduler-tick.sh`) + `omega worker` | scheduler loop and worker | T+85 s |
| B | same as A | worker only (scheduler stays, so the run is queued at T) | T+85 s |
| C | `omega serve` on 127.0.0.1:18942: a cron (`omega deploy cron create`) and a delayed run (`omega runs create --after-seconds`) | the server and its child | T+85 s |
| D | same as C on 127.0.0.1:18943 | the server and its child | T+25 s |

Shell helpers used below (defined in `goal2-run.sh`):

```sh
until_ts() { while [ "$(date +%s)" -lt "$1" ]; do sleep 1; done; date -u +%H:%M:%SZ; }
killtree() { for p in $(pgrep -P "$1") "$1"; do kill -9 "$p"; done; }
start_srv <name> <port>    # omega serve --host 127.0.0.1 --port <port> --token-file .omega/serve/token --create-token-file --no-studio, in g2/srv-<name>, then wait for /health
start_worker <store> <id>  # omega worker --run-store g2/<store>.sqlite --watch --poll-ms 1000 --worker-id <id> --provider chat-completions --provider-id standin-dialer --base-url http://127.0.0.1:18941/v1 --model standin-dialer --api-key-env STANDIN_KEY
start_tick <store> <n>     # ./scheduler-tick.sh callback-<store> g2/<store>.sqlite $LAST >> g2/<store>-ticks.log
alive <pidfile-name>...    # kill -0 on each recorded PID
runline <store>            # omega runs list --run-store <store> --json, one line per run
```
HDR

note '## 1. Setup'
r 'omega --version'
r 'cat scheduler-tick.sh'
r 'python3 standin_model.py 18941 g2/standin > g2/standin.out 2>&1 & echo $! > g2/standin.pid; sleep 1; alive standin'
r 'cd g2 && OMEGA_OFFLINE=1 omega init srv-C --model echo | head -1 && OMEGA_OFFLINE=1 omega init srv-D --model echo | head -1'
r 'start_srv C 18942'
r 'start_srv D 18943'

NOW=$(date +%s); TS=$(( (NOW + 75 + 59) / 60 * 60 ))
T_ISO=$(date -u -r $TS +%Y-%m-%dT%H:%M:%SZ); LAST=$(date -u -r $((TS-600)) +%Y-%m-%dT%H:%M:%SZ)
MM=$((10#$(date -u -r $TS +%M))); HH=$((10#$(date -u -r $TS +%H)))
export TS T_ISO LAST MM HH
note "## 2. The set minute"
note "T = \`$T_ISO\` (epoch $TS). For A and B the schedule's last run is set to T minus 10 minutes (\`$LAST\`) with a 10 minute interval, so the call comes due at T. For C and D the cron is \`$MM $HH * * *\` (UTC) and the delayed run is created with \`--after-seconds\` = seconds left until T."
r "date -u +%H:%M:%SZ; echo T=$T_ISO LAST=$LAST cron=\"$MM $HH * * *\""
for S in C:18942 D:18943; do N=${S%%:*}; P=${S##*:}
  r "omega deploy cron create --url http://127.0.0.1:$P --token-file g2/srv-$N/.omega/serve/token --schedule \"$MM $HH * * *\" --input '\"PLACE CALL key=cron-$N-$T_ISO\"'"
  r "omega runs create --entry agent --input '\"PLACE CALL key=delayed-$N-$T_ISO\"' --after-seconds \$(( $TS - \$(date +%s) )) --idempotency-key delayed-$N-$T_ISO --server http://127.0.0.1:$P --token-file g2/srv-$N/.omega/serve/token | sed 's/  ·.*//'"
  r "omega runs create --entry agent --input '\"PLACE CALL key=delayed-$N-$T_ISO\"' --after-seconds \$(( $TS - \$(date +%s) )) --idempotency-key delayed-$N-$T_ISO --server http://127.0.0.1:$P --token-file g2/srv-$N/.omega/serve/token | sed 's/  ·.*//'   # same key again: must be the same run"
done
r 'start_tick A 1; start_worker A A-worker-1; start_tick B 1; start_worker B B-worker-1'

note '## 3. Before the minute: nothing is due, everything is alive'
r "until_ts $((TS-25))   # T-25 s"
r 'alive A-tick-1 A-worker-1 B-tick-1 B-worker-1 srv-C srv-D standin'
r 'tail -2 g2/A-ticks.log; tail -2 g2/B-ticks.log'
r 'runline g2/A.sqlite; runline g2/B.sqlite'
r 'omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token'
r 'omega deploy cron list --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token'
r 'cat g2/standin/calls-placed.log 2>&1'

note '## 4. Kill at T-5 s (SIGKILL): A scheduler + A worker, B worker only, server C, server D'
r "until_ts $((TS-5))   # T-5 s"
r 'kill -9 $(cat g2/A-tick-1.pid) $(cat g2/A-worker-1.pid) $(cat g2/B-worker-1.pid); killtree $(cat g2/srv-C.pid); killtree $(cat g2/srv-D.pid); date -u +%H:%M:%SZ; sleep 1; alive A-tick-1 A-worker-1 B-tick-1 B-worker-1 srv-C srv-D standin'
r 'lsof -nP -iTCP:18942 -sTCP:LISTEN; lsof -nP -iTCP:18943 -sTCP:LISTEN; echo "listeners on 18942/18943: none shown above means none"'

note '## 5. T+20 s: the minute has passed while they were dead'
r "until_ts $((TS+20))   # T+20 s"
r 'alive A-tick-1 A-worker-1 B-tick-1 B-worker-1 srv-C srv-D'
r 'tail -2 g2/A-ticks.log; echo ---; tail -5 g2/B-ticks.log'
r 'runline g2/A.sqlite; runline g2/B.sqlite'
r 'cat g2/standin/calls-placed.log 2>&1'

note '## 6. T+25 s: restart server D only (under a minute late)'
r "until_ts $((TS+25))   # T+25 s"
r 'start_srv D 18943'
r 'sleep 12; date -u +%H:%M:%SZ; omega deploy cron list --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token'
r 'grep -i "did not run" g2/srv-D.log; echo "[grep exit $?]"'

note '## 7. T+85 s: restart A scheduler + A worker, B worker, server C (about 90 s after the kill)'
r "until_ts $((TS+85))   # T+85 s"
r 'start_tick A 2; start_worker A A-worker-2; start_worker B B-worker-2'
r 'start_srv C 18942'
r 'sleep 12; date -u +%H:%M:%SZ; alive A-tick-2 A-worker-2 B-tick-1 B-worker-2 srv-C'

note '## 8. Result for A and B (local due-run + worker)'
r 'tail -6 g2/A-ticks.log'
r 'tail -4 g2/B-ticks.log'
r 'runline g2/A.sqlite; runline g2/B.sqlite'
r 'for s in A B; do id=$(omega runs list --run-store g2/$s.sqlite | awk "NR==2{print \$1}"); omega runs get $id --run-store g2/$s.sqlite; done'
r 'cat g2/standin/attempts.log'
r 'cat g2/standin/calls-placed.log'
r 'cat g2/standin/duplicates-suppressed.log 2>&1'

note '## 9. Result for C (server down 90 s) and D (server down 30 s)'
r 'omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token'
r 'grep -i "did not run" g2/srv-C.log; echo "[grep exit $?]"'
r 'omega deploy cron list --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token'

note '## 10. 40 s later: still exactly one of each'
r 'sleep 40; date -u +%H:%M:%SZ; tail -3 g2/A-ticks.log; tail -3 g2/B-ticks.log'
r 'runline g2/A.sqlite; runline g2/B.sqlite'
r 'grep -c ATTEMPT-START g2/standin/attempts.log; wc -l < g2/standin/calls-placed.log; cat g2/standin/calls-placed.log; ls g2/standin'
r 'omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token'

note '## 11. Server C: catch the skipped cron up by hand'
r 'CID=$(omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token | awk "/cron_/{print \$1}"); omega deploy cron run $CID --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token'
r 'sleep 3; omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token'

note '## 12. Stop everything from this part (the stand-in stays up for the next part)'
r 'kill -9 $(cat g2/A-tick-2.pid) $(cat g2/A-worker-2.pid) $(cat g2/B-tick-1.pid) $(cat g2/B-worker-2.pid); killtree $(cat g2/srv-C.pid); killtree $(cat g2/srv-D.pid); sleep 1; alive A-tick-1 A-tick-2 A-worker-1 A-worker-2 B-tick-1 B-worker-1 B-worker-2 srv-C srv-D standin'
echo GOAL2-PART1-DONE
