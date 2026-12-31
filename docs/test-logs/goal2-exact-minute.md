# Goal 2: restart at the exact minute

Real commands and real output, in order. Run in `~/callback-omega/part2b` on macOS by `goal2-run.sh` (bash), which sends every step through `r()` in `lib.sh`; `[exit N]` lines are added by that wrapper. `@future-agi/omega` 1.17.2, `OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off`. Times are UTC.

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

## 1. Setup

```console
$ omega --version
1.17.2
[exit 0]
```

```console
$ cat scheduler-tick.sh
#!/bin/bash
# The "scheduler": every 5 s ask Omega whether the call is due, and queue it if so.
# usage: scheduler-tick.sh <schedule-id> <run-store> <last-run-at-iso>
# The call is due at <last-run-at> + 10 minutes. Omega names that epoch after the due time, and the
# run's input carries "key=<schedule-id>-<epoch-id>" as the idempotency key for the stand-in dialer.
. ~/callback-omega/part2b/lib.sh
while true; do
  line=$(omega durable-task due-run --spec call-placer.agent.json --schedule-id "$1" --task-id call-brindlemere \
      --cadence interval --interval-ms 600000 --last-run-at "$3" \
      --input-template 'PLACE CALL key={scheduleId}-{epochId}' --run-store "$2" 2>&1 | grep '^- ')
  echo "$(date -u +%H:%M:%SZ) tick $line"
  sleep 5
done
[exit 0]
```

```console
$ python3 standin_model.py 18941 g2/standin > g2/standin.out 2>&1 & echo $! > g2/standin.pid; sleep 1; alive standin
standin alive
[exit 0]
```

```console
$ cd g2 && OMEGA_OFFLINE=1 omega init srv-C --model echo | head -1 && OMEGA_OFFLINE=1 omega init srv-D --model echo | head -1
Created srv-c in ~/callback-omega/part2b/g2/srv-C (6 files, echo model).
Created srv-d in ~/callback-omega/part2b/g2/srv-D (6 files, echo model).
[exit 0]
```

```console
$ start_srv C 18942
srv-C pid 43590 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:47:38Z
[exit 0]
```

```console
$ start_srv D 18943
srv-D pid 43629 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:47:39Z
[exit 0]
```

## 2. The set minute

T = `2026-12-31T06:49:00Z` (epoch 1798699740). For A and B the schedule's last run is set to T minus 10 minutes (`2026-12-31T06:39:00Z`) with a 10 minute interval, so the call comes due at T. For C and D the cron is `49 6 * * *` (UTC) and the delayed run is created with `--after-seconds` = seconds left until T.

```console
$ date -u +%H:%M:%SZ; echo T=2026-12-31T06:49:00Z LAST=2026-12-31T06:39:00Z cron="49 6 * * *"
06:47:39Z
T=2026-12-31T06:49:00Z LAST=2026-12-31T06:39:00Z cron=49 6 * * *
[exit 0]
```

```console
$ omega deploy cron create --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token --schedule "49 6 * * *" --input '"PLACE CALL key=cron-C-2026-12-31T06:49:00Z"'
Created cron cron_891f44c3-628b-40f2-9275-b4a3faae144b on http://127.0.0.1:18942.
  Schedule        49 6 * * * (UTC)
  Next run        2026-12-31T06:49:00.000Z
  Runs            a new stateless run of entry agent
  Made by         sha256:9b8e8eaeb985 (this token)
[exit 0]
```

```console
$ omega runs create --entry agent --input '"PLACE CALL key=delayed-C-2026-12-31T06:49:00Z"' --after-seconds $(( 1798699740 - $(date +%s) )) --idempotency-key delayed-C-2026-12-31T06:49:00Z --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token | sed 's/  ·.*//'
created workflow_run_e82084ec-85ec-437c-b459-e1d297f25735  queued
[exit 0]
```

```console
$ omega runs create --entry agent --input '"PLACE CALL key=delayed-C-2026-12-31T06:49:00Z"' --after-seconds $(( 1798699740 - $(date +%s) )) --idempotency-key delayed-C-2026-12-31T06:49:00Z --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token | sed 's/  ·.*//'   # same key again: must be the same run
error: Run create failed: the server answered HTTP 422.
[exit 0]
```

```console
$ omega deploy cron create --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token --schedule "49 6 * * *" --input '"PLACE CALL key=cron-D-2026-12-31T06:49:00Z"'
Created cron cron_eb0c4717-b297-4cea-8967-1d5acb0c9466 on http://127.0.0.1:18943.
  Schedule        49 6 * * * (UTC)
  Next run        2026-12-31T06:49:00.000Z
  Runs            a new stateless run of entry agent
  Made by         sha256:2a47fd65c6fb (this token)
[exit 0]
```

```console
$ omega runs create --entry agent --input '"PLACE CALL key=delayed-D-2026-12-31T06:49:00Z"' --after-seconds $(( 1798699740 - $(date +%s) )) --idempotency-key delayed-D-2026-12-31T06:49:00Z --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token | sed 's/  ·.*//'
created workflow_run_ace65ec5-dd55-489a-b1a1-9b78ea03dd62  queued
[exit 0]
```

```console
$ omega runs create --entry agent --input '"PLACE CALL key=delayed-D-2026-12-31T06:49:00Z"' --after-seconds $(( 1798699740 - $(date +%s) )) --idempotency-key delayed-D-2026-12-31T06:49:00Z --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token | sed 's/  ·.*//'   # same key again: must be the same run
created workflow_run_ace65ec5-dd55-489a-b1a1-9b78ea03dd62  queued
[exit 0]
```

```console
$ start_tick A 1; start_worker A A-worker-1; start_tick B 1; start_worker B B-worker-1
started scheduler A #1 pid 43676
started A-worker-1 pid 43679
started scheduler B #1 pid 43682
started B-worker-1 pid 43685
[exit 0]
```

## 3. Before the minute: nothing is due, everything is alive

```console
$ until_ts 1798699715   # T-25 s
06:48:35Z
[exit 0]
```

```console
$ alive A-tick-1 A-worker-1 B-tick-1 B-worker-1 srv-C srv-D standin
A-tick-1 alive
A-worker-1 alive
B-tick-1 alive
B-worker-1 alive
srv-C alive
srv-D alive
standin alive
[exit 0]
```

```console
$ tail -2 g2/A-ticks.log; tail -2 g2/B-ticks.log
06:48:29Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064829Z due=no queued=no alreadyQueued=no
06:48:35Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064835Z due=no queued=no alreadyQueued=no
06:48:29Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064829Z due=no queued=no alreadyQueued=no
06:48:35Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064835Z due=no queued=no alreadyQueued=no
[exit 0]
```

```console
$ runline g2/A.sqlite; runline g2/B.sqlite
runs in store: 0
runs in store: 0
[exit 0]
```

```console
$ omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token
1 cron on http://127.0.0.1:18942 (at most 50):
  cron_891f44c3-628b-40f2-9275-b4a3faae144b  49 6 * * * (UTC)  next 2026-12-31T06:49:00.000Z  last run none  last skipped none  stateless  made 2026-12-31T06:47:39.762Z by sha256:9b8e8eaeb985 (this token)
ID        STATUS  AGENT  STARTED  STEPS  COST
e82084ec  queued  srv-c  56s ago  0      unknown
[exit 0]
```

```console
$ omega deploy cron list --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token
1 cron on http://127.0.0.1:18943 (at most 50):
  cron_eb0c4717-b297-4cea-8967-1d5acb0c9466  49 6 * * * (UTC)  next 2026-12-31T06:49:00.000Z  last run none  last skipped none  stateless  made 2026-12-31T06:47:40.568Z by sha256:2a47fd65c6fb (this token)
ID        STATUS  AGENT  STARTED  STEPS  COST
ace65ec5  queued  srv-d  56s ago  0      unknown
[exit 0]
```

```console
$ cat g2/standin/calls-placed.log 2>&1
cat: g2/standin/calls-placed.log: No such file or directory
[exit 1]
```

## 4. Kill at T-5 s (SIGKILL): A scheduler + A worker, B worker only, server C, server D

```console
$ until_ts 1798699735   # T-5 s
06:48:55Z
[exit 0]
```

```console
$ kill -9 $(cat g2/A-tick-1.pid) $(cat g2/A-worker-1.pid) $(cat g2/B-worker-1.pid); killtree $(cat g2/srv-C.pid); killtree $(cat g2/srv-D.pid); date -u +%H:%M:%SZ; sleep 1; alive A-tick-1 A-worker-1 B-tick-1 B-worker-1 srv-C srv-D standin
06:48:55Z
A-tick-1 DEAD
A-worker-1 DEAD
B-tick-1 alive
B-worker-1 DEAD
srv-C DEAD
srv-D DEAD
standin alive
[exit 0]
```

```console
$ lsof -nP -iTCP:18942 -sTCP:LISTEN; lsof -nP -iTCP:18943 -sTCP:LISTEN; echo "listeners on 18942/18943: none shown above means none"
listeners on 18942/18943: none shown above means none
[exit 0]
```

## 5. T+20 s: the minute has passed while they were dead

```console
$ until_ts 1798699760   # T+20 s
06:49:20Z
[exit 0]
```

```console
$ alive A-tick-1 A-worker-1 B-tick-1 B-worker-1 srv-C srv-D
A-tick-1 DEAD
A-worker-1 DEAD
B-tick-1 alive
B-worker-1 DEAD
srv-C DEAD
srv-D DEAD
[exit 0]
```

```console
$ tail -2 g2/A-ticks.log; echo ---; tail -5 g2/B-ticks.log
06:48:45Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064845Z due=no queued=no alreadyQueued=no
06:48:51Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064851Z due=no queued=no alreadyQueued=no
---
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b queued agent=call-placer
06:49:12Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b queued agent=call-placer
06:49:17Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b queued agent=call-placer
[exit 0]
```

```console
$ runline g2/A.sqlite; runline g2/B.sqlite
runs in store: 0
runs in store: 1
durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b queued worker=None epoch=call-brindlemere-20261231T064900Z started=None output=None
[exit 0]
```

```console
$ cat g2/standin/calls-placed.log 2>&1
cat: g2/standin/calls-placed.log: No such file or directory
[exit 1]
```

## 6. T+25 s: restart server D only (under a minute late)

```console
$ until_ts 1798699765   # T+25 s
06:49:25Z
[exit 0]
```

```console
$ start_srv D 18943
srv-D pid 44543 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:49:26Z
[exit 0]
```

```console
$ sleep 12; date -u +%H:%M:%SZ; omega deploy cron list --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token
06:49:38Z
1 cron on http://127.0.0.1:18943 (at most 50):
  cron_eb0c4717-b297-4cea-8967-1d5acb0c9466  49 6 * * * (UTC)  next 2027-01-01T06:49:00.000Z  last run 2026-12-31T06:49:00.000Z  last skipped none  stateless  made 2026-12-31T06:47:40.568Z by sha256:2a47fd65c6fb (this token)
ID        STATUS  AGENT  STARTED  STEPS  COST
c8f80dc3  done    srv-d  11s ago  0      unknown
ace65ec5  done    srv-d  13s ago  0      unknown
[exit 0]
```

```console
$ grep -i "did not run" g2/srv-D.log; echo "[grep exit $?]"
[grep exit 1]
[exit 0]
```

## 7. T+85 s: restart A scheduler + A worker, B worker, server C (about 90 s after the kill)

```console
$ until_ts 1798699825   # T+85 s
06:50:25Z
[exit 0]
```

```console
$ start_tick A 2; start_worker A A-worker-2; start_worker B B-worker-2
started scheduler A #2 pid 44971
started A-worker-2 pid 44974
started B-worker-2 pid 44980
[exit 0]
```

```console
$ start_srv C 18942
srv-C pid 44985 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:50:26Z
[exit 0]
```

```console
$ sleep 12; date -u +%H:%M:%SZ; alive A-tick-2 A-worker-2 B-tick-1 B-worker-2 srv-C
06:50:38Z
A-tick-2 alive
A-worker-2 alive
B-tick-1 alive
B-worker-2 alive
srv-C alive
[exit 0]
```

## 8. Result for A and B (local due-run + worker)

```console
$ tail -6 g2/A-ticks.log
06:50:25Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=yes alreadyQueued=no
- durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 queued agent=call-placer
06:50:30Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 succeeded agent=call-placer
06:50:36Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 succeeded agent=call-placer
[exit 0]
```

```console
$ tail -4 g2/B-ticks.log
06:50:31Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b succeeded agent=call-placer
06:50:36Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b succeeded agent=call-placer
[exit 0]
```

```console
$ runline g2/A.sqlite; runline g2/B.sqlite
runs in store: 1
durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 succeeded worker=A-worker-2 epoch=call-brindlemere-20261231T064900Z started=2026-12-31T06:50:25.589Z output='STAND-IN DIALER: call for key=callback-A-call-brindlemere-20261231T064900Z placed.'
runs in store: 1
durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b succeeded worker=B-worker-2 epoch=call-brindlemere-20261231T064900Z started=2026-12-31T06:50:25.582Z output='STAND-IN DIALER: call for key=callback-B-call-brindlemere-20261231T064900Z placed.'
[exit 0]
```

```console
$ for s in A B; do id=$(omega runs list --run-store g2/$s.sqlite | awk "NR==2{print \$1}"); omega runs get $id --run-store g2/$s.sqlite; done
durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21  succeeded          call-placer  updated 2026-12-31T06:50:25.631Z
retry policy: none
attempts used: 1
durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b  succeeded          call-placer  updated 2026-12-31T06:50:25.627Z
retry policy: none
attempts used: 1
[exit 0]
```

```console
$ cat g2/standin/attempts.log
2026-12-31T06:50:25.613Z ATTEMPT-START key=callback-B-call-brindlemere-20261231T064900Z slow=0
2026-12-31T06:50:25.613Z ATTEMPT-END key=callback-B-call-brindlemere-20261231T064900Z
2026-12-31T06:50:25.618Z ATTEMPT-START key=callback-A-call-brindlemere-20261231T064900Z slow=0
2026-12-31T06:50:25.618Z ATTEMPT-END key=callback-A-call-brindlemere-20261231T064900Z
[exit 0]
```

```console
$ cat g2/standin/calls-placed.log
2026-12-31T06:50:25.613Z CALL-PLACED key=callback-B-call-brindlemere-20261231T064900Z
2026-12-31T06:50:25.618Z CALL-PLACED key=callback-A-call-brindlemere-20261231T064900Z
[exit 0]
```

```console
$ cat g2/standin/duplicates-suppressed.log 2>&1
cat: g2/standin/duplicates-suppressed.log: No such file or directory
[exit 1]
```

## 9. Result for C (server down 90 s) and D (server down 30 s)

```console
$ omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token
1 cron on http://127.0.0.1:18942 (at most 50):
  cron_891f44c3-628b-40f2-9275-b4a3faae144b  49 6 * * * (UTC)  next 2027-01-01T06:49:00.000Z  last run none  last skipped 2026-12-31T06:49:00.000Z  stateless  made 2026-12-31T06:47:39.762Z by sha256:9b8e8eaeb985 (this token)
ID        STATUS  AGENT  STARTED  STEPS  COST
e82084ec  done    srv-c  14s ago  0      unknown
[exit 0]
```

```console
$ grep -i "did not run" g2/srv-C.log; echo "[grep exit $?]"
omega serve: cron cron_891f44c3-628b-40f2-9275-b4a3faae144b (agent) did not run at 2026-12-31T06:49:00.000Z: the server was stopped or busy for more than a minute. Next run: 2027-01-01T06:49:00.000Z. To run it now: POST /studio/v1/crons/cron_891f44c3-628b-40f2-9275-b4a3faae144b/run
[grep exit 0]
[exit 0]
```

```console
$ omega deploy cron list --url http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token
1 cron on http://127.0.0.1:18943 (at most 50):
  cron_eb0c4717-b297-4cea-8967-1d5acb0c9466  49 6 * * * (UTC)  next 2027-01-01T06:49:00.000Z  last run 2026-12-31T06:49:00.000Z  last skipped none  stateless  made 2026-12-31T06:47:40.568Z by sha256:2a47fd65c6fb (this token)
ID        STATUS  AGENT  STARTED  STEPS  COST
c8f80dc3  done    srv-d  1m ago   0      unknown
ace65ec5  done    srv-d  1m ago   0      unknown
[exit 0]
```

## 10. 40 s later: still exactly one of each

```console
$ sleep 40; date -u +%H:%M:%SZ; tail -3 g2/A-ticks.log; tail -3 g2/B-ticks.log
06:51:21Z
- durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 succeeded agent=call-placer
06:51:18Z tick - callback-A task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 succeeded agent=call-placer
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b succeeded agent=call-placer
06:51:19Z tick - callback-B task=call-brindlemere epoch=call-brindlemere-20261231T064900Z due=yes queued=no alreadyQueued=yes
- durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b succeeded agent=call-placer
[exit 0]
```

```console
$ runline g2/A.sqlite; runline g2/B.sqlite
runs in store: 1
durable_run_072b5fce-29df-40b2-9f2c-8e30c8960a21 succeeded worker=A-worker-2 epoch=call-brindlemere-20261231T064900Z started=2026-12-31T06:50:25.589Z output='STAND-IN DIALER: call for key=callback-A-call-brindlemere-20261231T064900Z placed.'
runs in store: 1
durable_run_32fed102-b6cf-403f-b1b9-c6e6f762860b succeeded worker=B-worker-2 epoch=call-brindlemere-20261231T064900Z started=2026-12-31T06:50:25.582Z output='STAND-IN DIALER: call for key=callback-B-call-brindlemere-20261231T064900Z placed.'
[exit 0]
```

```console
$ grep -c ATTEMPT-START g2/standin/attempts.log; wc -l < g2/standin/calls-placed.log; cat g2/standin/calls-placed.log; ls g2/standin
2
       2
2026-12-31T06:50:25.613Z CALL-PLACED key=callback-B-call-brindlemere-20261231T064900Z
2026-12-31T06:50:25.618Z CALL-PLACED key=callback-A-call-brindlemere-20261231T064900Z
attempts.log
calls-placed.log
[exit 0]
```

```console
$ omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega runs list --server http://127.0.0.1:18943 --token-file g2/srv-D/.omega/serve/token
ID        STATUS  AGENT  STARTED  STEPS  COST
e82084ec  done    srv-c  55s ago  0      unknown
ID        STATUS  AGENT  STARTED  STEPS  COST
c8f80dc3  done    srv-d  1m ago   0      unknown
ace65ec5  done    srv-d  1m ago   0      unknown
[exit 0]
```

## 11. Server C: catch the skipped cron up by hand

```console
$ CID=$(omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token | awk "/cron_/{print \$1}"); omega deploy cron run $CID --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token
Started run workflow_run_f6751e1f-951b-4332-ae9f-b068215bed29 on http://127.0.0.1:18942.
[exit 0]
```

```console
$ sleep 3; omega runs list --server http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token; omega deploy cron list --url http://127.0.0.1:18942 --token-file g2/srv-C/.omega/serve/token
ID        STATUS  AGENT  STARTED  STEPS  COST
f6751e1f  done    srv-c  3s ago   0      unknown
e82084ec  done    srv-c  1m ago   0      unknown
1 cron on http://127.0.0.1:18942 (at most 50):
  cron_891f44c3-628b-40f2-9275-b4a3faae144b  49 6 * * * (UTC)  next 2027-01-01T06:49:00.000Z  last run none  last skipped 2026-12-31T06:49:00.000Z  stateless  made 2026-12-31T06:47:39.762Z by sha256:9b8e8eaeb985 (this token)
[exit 0]
```

## 12. Stop everything from this part (the stand-in stays up for the next part)

```console
$ kill -9 $(cat g2/A-tick-2.pid) $(cat g2/A-worker-2.pid) $(cat g2/B-tick-1.pid) $(cat g2/B-worker-2.pid); killtree $(cat g2/srv-C.pid); killtree $(cat g2/srv-D.pid); sleep 1; alive A-tick-1 A-tick-2 A-worker-1 A-worker-2 B-tick-1 B-worker-1 B-worker-2 srv-C srv-D standin
A-tick-1 DEAD
A-tick-2 DEAD
A-worker-1 DEAD
A-worker-2 DEAD
B-tick-1 DEAD
B-worker-1 DEAD
B-worker-2 DEAD
srv-C DEAD
srv-D DEAD
standin alive
[exit 0]
```

---

# Goal 2, second part: kill a worker in the MIDDLE of a run

Same stand-in dialer (still running from the first part), new run store `g2m/runs.sqlite`, new stand-in log lines only for keys starting `midrun-`. The run input carries `slow=N`, which makes the stand-in hold the "call" open for N seconds, so the run takes long enough to kill.

Helpers (defined in `goal2b-run.sh`):

```sh
WF="--run-store g2m/runs.sqlite --provider chat-completions --provider-id standin-dialer --base-url http://127.0.0.1:18941/v1 --model standin-dialer --api-key-env STANDIN_KEY"
bgworker <id>   # omega worker $WF --watch --poll-ms 1000 --worker-id <id> > g2m/<id>.log 2>&1 &   (PID saved)
alive <id>...   # kill -0 on each saved PID
runs            # omega runs list --run-store g2m/runs.sqlite --json, one line per run
```

## M1. SIGKILL the worker 8 s into a 40 s run

```console
$ kill -0 $(cat g2/standin.pid) && echo "standin alive"
standin alive
[exit 0]
```

```console
$ omega run --spec call-placer.agent.json --input "PLACE CALL key=midrun-1 slow=40" --durable --queued --run-store g2m/runs.sqlite 2>&1 | tail -2
Durable run: durable_run_95e9f788-1717-4998-8650-62e7d6cae55a
Run store: g2m/runs.sqlite
[exit 0]
```

```console
$ bgworker M-worker-1; sleep 8; date -u +%H:%M:%SZ; runs; grep midrun-1 g2/standin/attempts.log
started M-worker-1 pid 45362
06:51:43Z
durable_run_95e9f788 running worker=M-worker-1 recoveredBy=None started=2026-12-31T06:51:35.896Z ended=None output=None
2026-12-31T06:51:35.925Z ATTEMPT-START key=midrun-1 slow=40
[exit 0]
```

```console
$ kill -9 $(cat g2m/M-worker-1.pid); sleep 1; alive M-worker-1; date -u +%H:%M:%SZ; runs
M-worker-1 DEAD
06:51:44Z
durable_run_95e9f788 running worker=M-worker-1 recoveredBy=None started=2026-12-31T06:51:35.896Z ended=None output=None
[exit 0]
```

```console
$ sleep 36; date -u +%H:%M:%SZ; grep midrun-1 g2/standin/attempts.log; runs
06:52:21Z
2026-12-31T06:51:35.925Z ATTEMPT-START key=midrun-1 slow=40
2026-12-31T06:52:15.926Z ATTEMPT-END key=midrun-1
2026-12-31T06:52:15.929Z CLIENT-GONE key=midrun-1 (the worker that asked is no longer listening)
durable_run_95e9f788 running worker=M-worker-1 recoveredBy=None started=2026-12-31T06:51:35.896Z ended=None output=None
[exit 0]
```

## M2. A new worker with no recovery option does not touch the stuck run

```console
$ omega worker $WF --worker-id M-worker-2 --json | grep -E "\"dispatched\"|\"stoppedReason\"|\"reason\": \"No|\"reason\": \"Drained"; runs
    "dispatched": 0,
    "stoppedReason": "idle",
    "reason": "No run was available to drain.",
durable_run_95e9f788 running worker=M-worker-1 recoveredBy=None started=2026-12-31T06:51:35.896Z ended=None output=None
[exit 0]
```

```console
$ bgworker M-worker-2b; sleep 15; runs; kill -9 $(cat g2m/M-worker-2b.pid); sleep 1; alive M-worker-2b
started M-worker-2b pid 45436
durable_run_95e9f788 running worker=M-worker-1 recoveredBy=None started=2026-12-31T06:51:35.896Z ended=None output=None
M-worker-2b DEAD
[exit 0]
```

## M3. A worker with `--recover-stale-after-ms 10000` takes the stuck run and runs it again from the start

```console
$ date -u +%H:%M:%SZ; omega worker $WF --worker-id M-worker-3 --recover-stale-after-ms 10000 --json | grep -E "\"dispatched\"|\"stoppedReason\"|Recovered|recoveredAt|recoveredByWorkerId|\"reason\": \"Drained" | sort -u; date -u +%H:%M:%SZ
06:52:38Z
              "recoveredAt": "2026-12-31T06:52:38.746Z",
              "recoveredByWorkerId": "M-worker-3"
            "reason": "Recovered stale running job for redispatch.",
          "recoveredAt": "2026-12-31T06:52:38.746Z",
          "recoveredByWorkerId": "M-worker-3"
    "dispatched": 1,
    "reason": "Drained 1 run; none failed.",
    "stoppedReason": "max-runs",
06:53:18Z
[exit 0]
```

```console
$ runs; omega runs get $(omega runs list --run-store g2m/runs.sqlite | awk "NR==2{print \$1}") --run-store g2m/runs.sqlite
durable_run_95e9f788 succeeded worker=M-worker-3 recoveredBy=M-worker-3 started=2026-12-31T06:52:38.747Z ended=2026-12-31T06:53:18.820Z output='STAND-IN DIALER: call for key=midrun-1 already placed earlier, not placed again.'
durable_run_95e9f788-1717-4998-8650-62e7d6cae55a  succeeded          call-placer  updated 2026-12-31T06:53:18.820Z
retry policy: none
attempts used: 1
[exit 0]
```

```console
$ grep midrun-1 g2/standin/attempts.log; echo ---; grep midrun-1 g2/standin/calls-placed.log; echo ---; grep midrun-1 g2/standin/duplicates-suppressed.log
2026-12-31T06:51:35.925Z ATTEMPT-START key=midrun-1 slow=40
2026-12-31T06:52:15.926Z ATTEMPT-END key=midrun-1
2026-12-31T06:52:15.929Z CLIENT-GONE key=midrun-1 (the worker that asked is no longer listening)
2026-12-31T06:52:38.774Z ATTEMPT-START key=midrun-1 slow=40
2026-12-31T06:53:18.779Z ATTEMPT-END key=midrun-1
---
2026-12-31T06:51:35.925Z CALL-PLACED key=midrun-1
---
2026-12-31T06:52:38.774Z DUPLICATE-NOT-PLACED key=midrun-1
[exit 0]
```

## M4. Does a short `--recover-stale-after-ms` steal a run from a worker that is still alive?

```console
$ omega run --spec call-placer.agent.json --input "PLACE CALL key=midrun-2 slow=30" --durable --queued --run-store g2m/runs.sqlite 2>&1 | tail -2
Durable run: durable_run_675d62cf-e2de-431c-9dcd-7006613cd9d5
Run store: g2m/runs.sqlite
[exit 0]
```

```console
$ bgworker M-worker-4; sleep 12; date -u +%H:%M:%SZ; alive M-worker-4; runs | grep -v M-worker-3
started M-worker-4 pid 45503
06:53:32Z
M-worker-4 alive
durable_run_675d62cf running worker=M-worker-4 recoveredBy=None started=2026-12-31T06:53:20.260Z ended=None output=None
[exit 0]
```

```console
$ date -u +%H:%M:%SZ; omega worker $WF --worker-id M-worker-5 --recover-stale-after-ms 5000 --json | grep -E "\"dispatched\"|\"stoppedReason\"|Recovered|recoveredByWorkerId|\"reason\": \"No|\"reason\": \"Drained" | sort -u; date -u +%H:%M:%SZ; alive M-worker-4
06:53:32Z
    "dispatched": 0,
    "reason": "No run was available to drain.",
    "stoppedReason": "idle",
06:53:32Z
M-worker-4 alive
[exit 0]
```

```console
$ sleep 25; date -u +%H:%M:%SZ; runs | grep -v M-worker-3; grep midrun-2 g2/standin/attempts.log; echo ---; grep midrun-2 g2/standin/calls-placed.log; echo ---; grep midrun-2 g2/standin/duplicates-suppressed.log; echo "[grep exit $?]"
06:53:57Z
durable_run_675d62cf succeeded worker=M-worker-4 recoveredBy=None started=2026-12-31T06:53:20.260Z ended=2026-12-31T06:53:50.333Z output='STAND-IN DIALER: call for key=midrun-2 placed.'
2026-12-31T06:53:20.288Z ATTEMPT-START key=midrun-2 slow=30
2026-12-31T06:53:50.294Z ATTEMPT-END key=midrun-2
---
2026-12-31T06:53:20.288Z CALL-PLACED key=midrun-2
---
[grep exit 1]
[exit 0]
```

```console
$ kill -9 $(cat g2m/M-worker-4.pid); sleep 1; alive M-worker-4
M-worker-4 DEAD
[exit 0]
```

## M5. SIGTERM (a polite stop) 5 s into a 20 s run

```console
$ omega run --spec call-placer.agent.json --input "PLACE CALL key=midrun-3 slow=20" --durable --queued --run-store g2m/runs.sqlite 2>&1 | tail -2
Durable run: durable_run_99ca8ce5-8498-44d5-a883-17b68c5b98b6
Run store: g2m/runs.sqlite
[exit 0]
```

```console
$ bgworker M-worker-6; sleep 5; date -u +%H:%M:%SZ; runs | grep -E "running|queued"; kill -TERM $(cat g2m/M-worker-6.pid); sleep 2; alive M-worker-6; runs | grep -v -E "M-worker-3|midrun-2"
started M-worker-6 pid 45563
06:54:04Z
durable_run_99ca8ce5 running worker=M-worker-6 recoveredBy=None started=2026-12-31T06:53:59.628Z ended=None output=None
M-worker-6 DEAD
durable_run_99ca8ce5 running worker=M-worker-6 recoveredBy=None started=2026-12-31T06:53:59.628Z ended=None output=None
[exit 0]
```

```console
$ sleep 22; date -u +%H:%M:%SZ; alive M-worker-6; omega runs list --run-store g2m/runs.sqlite; grep midrun-3 g2/standin/attempts.log; cat g2m/M-worker-6.log | cut -c1-400
06:54:29Z
M-worker-6 DEAD
ID        STATUS     AGENT        STARTED  STEPS    COST
99ca8ce5  running    call-placer  29s ago  unknown  unknown
675d62cf  succeeded  call-placer  1m ago   unknown  unknown
95e9f788  succeeded  call-placer  1m ago   unknown  unknown
2026-12-31T06:53:59.656Z ATTEMPT-START key=midrun-3 slow=20
2026-12-31T06:54:19.659Z ATTEMPT-END key=midrun-3
2026-12-31T06:54:19.660Z CLIENT-GONE key=midrun-3 (the worker that asked is no longer listening)
[exit 0]
```

## M6. How late may a `durable-task due-run` schedule be? (simulated clock: `--now` is passed by hand, nothing waits)

```console
$ D="--spec call-placer.agent.json --schedule-id late-test --task-id call-brindlemere --cadence interval --interval-ms 600000 --last-run-at 2026-12-31T07:00:00Z --run-store g2m/late.sqlite"; for now in 2026-12-31T07:09:59Z 2026-12-31T07:10:00Z 2026-12-31T07:11:30Z 2026-12-31T10:10:00Z 2027-01-07T07:10:00Z; do echo "now=$now: $(omega durable-task due-run $D --now $now --input-template "PLACE CALL key={scheduleId}-{epochId}" | grep "^- ")"; done; omega runs list --run-store g2m/late.sqlite
now=2026-12-31T07:09:59Z: - late-test task=call-brindlemere epoch=call-brindlemere-20261231T070959Z due=no queued=no alreadyQueued=no
now=2026-12-31T07:10:00Z: - late-test task=call-brindlemere epoch=call-brindlemere-20261231T071000Z due=yes queued=yes alreadyQueued=no
- durable_run_10d06245-32eb-46b7-904d-bac73084fb9a queued agent=call-placer
now=2026-12-31T07:11:30Z: - late-test task=call-brindlemere epoch=call-brindlemere-20261231T071000Z due=yes queued=no alreadyQueued=yes
- durable_run_10d06245-32eb-46b7-904d-bac73084fb9a queued agent=call-placer
now=2026-12-31T10:10:00Z: - late-test task=call-brindlemere epoch=call-brindlemere-20261231T071000Z due=yes queued=no alreadyQueued=yes
- durable_run_10d06245-32eb-46b7-904d-bac73084fb9a queued agent=call-placer
now=2027-01-07T07:10:00Z: - late-test task=call-brindlemere epoch=call-brindlemere-20261231T071000Z due=yes queued=no alreadyQueued=yes
- durable_run_10d06245-32eb-46b7-904d-bac73084fb9a queued agent=call-placer
ID        STATUS  AGENT        STARTED  STEPS    COST
10d06245  queued  call-placer  1s ago   unknown  unknown
[exit 0]
```

## Cleanup for all of Goal 2

```console
$ kill -9 $(cat g2m/M-worker-6.pid) 2>/dev/null; kill $(cat g2/standin.pid); sleep 1; for f in g2/*.pid g2m/*.pid; do kill -0 $(cat $f) 2>/dev/null && echo "$f STILL ALIVE"; done; for p in 18941 18942 18943; do lsof -nP -iTCP:$p -sTCP:LISTEN; done; echo "[nothing listed above means every process and listener from this log is gone]"
[nothing listed above means every process and listener from this log is gone]
[exit 0]
```

## M7. Addendum to M6 (run by `goal2c-run.sh`): first look happens 3 hours late, and 7 days late, each on a fresh store (simulated clock again)

```console
$ for pair in 3h:2026-12-31T10:10:00Z 7d:2027-01-07T07:10:00Z; do n=${pair%%:*}; now=${pair#*:}; echo "first tick $n late (now=$now): $(omega durable-task due-run --spec call-placer.agent.json --schedule-id late-$n --task-id call-brindlemere --cadence interval --interval-ms 600000 --last-run-at 2026-12-31T07:00:00Z --run-store g2m/late-$n.sqlite --now $now --input-template "PLACE CALL key={scheduleId}-{epochId}" | grep "^- " | head -1)"; omega runs list --run-store g2m/late-$n.sqlite | tail -1; done
first tick 3h late (now=2026-12-31T10:10:00Z): - late-3h task=call-brindlemere epoch=call-brindlemere-20261231T071000Z due=yes queued=yes alreadyQueued=no
ac4635e1  queued  call-placer  0s ago   unknown  unknown
first tick 7d late (now=2027-01-07T07:10:00Z): - late-7d task=call-brindlemere epoch=call-brindlemere-20261231T071000Z due=yes queued=yes alreadyQueued=no
bd6618e1  queued  call-placer  0s ago   unknown  unknown
[exit 0]
```

```console
$ pgrep -fl "standin_model|scheduler-tick|omega" | grep -v -E "pgrep|zsh -c|goal2c" | cut -c1-100; for p in 18941 18942 18943 18951 18952; do lsof -nP -iTCP:$p -sTCP:LISTEN; done; echo "[nothing listed above: no test process or listener is left]"
: && setopt NO_EXTENDED_GLOB NO_BARE_GLOB_QUAL 2>/dev/null || true && { \builtin unalias -- 'unseten
[nothing listed above: no test process or listener is left]
[exit 0]
```

## What this log shows

- T was 06:49:00Z. Everything was killed at 06:48:55Z and restarted at 06:50:25Z (90 s later), except server D (restarted 06:49:26Z).
- A (scheduler and worker both dead across T): the first tick after restart, 06:50:25Z, reported `due=yes queued=yes` for epoch `...T064900Z`; A-worker-2 ran it at 06:50:25.589Z. Not skipped. One run in the store, one `ATTEMPT-START`, one `CALL-PLACED` for its key. Every later tick said `alreadyQueued=yes`.
- B (scheduler alive, worker dead at T): the run was queued at T and sat `queued`; B-worker-2 ran it at 06:50:25.582Z. One run, one `ATTEMPT-START`, one `CALL-PLACED`.
- C (server down 90 s): the cron was skipped. `last skipped 2026-12-31T06:49:00.000Z`, next run a day later, and the server logged `did not run at 2026-12-31T06:49:00.000Z: the server was stopped or busy for more than a minute`. The delayed run on the same server (`--after-seconds`) was not skipped: it ran once after the restart. `omega deploy cron run` started the skipped cron by hand.
- D (server down 30 s): the cron fired late, once (`last run 2026-12-31T06:49:00.000Z`, `last skipped none`), and the delayed run ran once.
- Same `--idempotency-key` on `omega runs create`: on D the second call returned the same run id; on C the second call had a different `--after-seconds` value (one second had passed) and the server answered HTTP 422.
- Mid-run SIGKILL (M1 to M3): the run stayed `running` for good; a plain worker never took it (`"dispatched": 0`). A worker with `--recover-stale-after-ms 10000` re-ran it from the start: two `ATTEMPT-START` lines for `key=midrun-1`. Only the stand-in's key check kept it to one `CALL-PLACED`. `omega runs get` still printed `attempts used: 1`.
- M4: a second worker with `--recover-stale-after-ms 5000` did not take a 12-second-old run from a worker that was alive (`"dispatched": 0`); that run finished once.
- M5: SIGTERM stopped the worker within 2 s and left its run `running`, same as SIGKILL. It was not recovered in this log.
- M6 and M7 use `--now`, a clock passed by hand, not real waiting.

Note on the last process check in M7: the one line it printed (`: && setopt NO_EXTENDED_GLOB ...`) is the second line of the shell wrapper that was running the check itself, not a test process.
