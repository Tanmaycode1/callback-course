# Omega durable run: worker restart test

Real commands and real output, in order, run in `~/callback-omega/part2` on macOS with `../node_modules/.bin` on PATH (`@future-agi/omega` 1.17.2). `[exit N]` lines are added by the logging wrapper (`lib.sh`). Offline `echo` model, no API key, no network.

Setup before logging: `OMEGA_OFFLINE=1 omega init case-agent --model echo` (printed `Created case-agent in .../part2/case-agent (6 files, echo model). Declared agent: omega.agent.json, with no npm packages to install (OMEGA_OFFLINE=1).`), then `cp case-agent/omega.agent.json case.agent.json`.

A first attempt was discarded: the worker was launched through a shell function, so `kill $!` hit a wrapper subshell and the real worker kept running. This log is the clean rerun on a fresh `runs.sqlite`, with worker liveness checked by PID (`kill -0`).

## 1. Version and validate

```console
$ omega --version
1.17.2
[exit 0]
```

```console
$ omega validate --spec case.agent.json
AgentSpec valid: case.agent.json
[exit 0]
```

## 2. Blog command as written (no --input)

```console
$ omega run --spec case.agent.json --durable --queued --run-store runs.sqlite
omega run: Stored skills: none loaded (1 admitted). a --durable run is stored, and omega worker, which runs a queued, paused or recovered run in another process, does not load them.
omega run: no --input given; using the default input "hello"

Durable run: durable_run_bbb50a72-ffcf-440d-b9bd-215f69d51fb9
Run store: runs.sqlite
[exit 0]
```

```console
$ ls -la runs.sqlite* 2>&1
-rw-r--r--@ 1 user  staff  36864 31 Dec 11:34 runs.sqlite
[exit 0]
```

## 3. Queue durable run A with no worker running

```console
$ omega run --spec case.agent.json --input 'Summarise case 4411' --durable --queued --run-store runs.sqlite
omega run: Stored skills: none loaded (1 admitted). a --durable run is stored, and omega worker, which runs a queued, paused or recovered run in another process, does not load them.

Durable run: durable_run_0e1439c6-5e2d-461a-bf4a-cb4130ed8576
Run store: runs.sqlite
[exit 0]
```

```console
$ ls -la runs.sqlite*
-rw-r--r--@ 1 user  staff  45056 31 Dec 11:34 runs.sqlite
[exit 0]
```

```console
$ omega runs list --run-store runs.sqlite
ID        STATUS  AGENT       STARTED  STEPS    COST
0e1439c6  queued  case-agent  0s ago   unknown  unknown
bbb50a72  queued  case-agent  0s ago   unknown  unknown
[exit 0]
```

## 4. No worker exists: runs wait on disk. Pause one so it must outlive several workers

```console
$ omega runs pause bbb50a72 --reason 'hold for restart test' --run-store runs.sqlite
paused: durable_run_bbb50a72-ffcf-440d-b9bd-215f69d51fb9  paused             case-agent  updated 2026-12-31T06:05:05.364Z
Paused by you: hold for restart test
[exit 0]
```

```console
$ date -u +%H:%M:%SZ; omega runs list --run-store runs.sqlite
06:05:09Z
ID        STATUS  AGENT       STARTED  STEPS    COST
0e1439c6  queued  case-agent  13s ago  unknown  unknown
bbb50a72  paused  case-agent  13s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

## 5. Start worker-1 (blog's worker command plus --worker-id), let it take run A, then SIGKILL it

```console
$ omega worker --run-store runs.sqlite --watch --worker-id worker-1 > worker1.log 2>&1 & echo $! > worker1.pid; echo started worker-1 pid $(cat worker1.pid)
started worker-1 pid 32975
[exit 0]
```

```console
$ kill -0 $(cat worker1.pid) && echo worker-1 alive; omega runs list --run-store runs.sqlite
worker-1 alive
ID        STATUS     AGENT       STARTED  STEPS    COST
0e1439c6  succeeded  case-agent  3s ago   unknown  unknown
bbb50a72  paused     case-agent  17s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

```console
$ kill -9 $(cat worker1.pid); sleep 1; kill -0 $(cat worker1.pid) 2>&1 || echo worker-1 is dead
(eval):kill:1: kill 32975 failed: no such process
worker-1 is dead
[exit 0]
```

```console
$ cat worker1.log

[exit 0]
```

```console
$ omega runs list --run-store runs.sqlite
ID        STATUS     AGENT       STARTED  STEPS    COST
0e1439c6  succeeded  case-agent  4s ago   unknown  unknown
bbb50a72  paused     case-agent  18s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

```console
$ omega runs get 0e1439c6 --run-store runs.sqlite
durable_run_0e1439c6-5e2d-461a-bf4a-cb4130ed8576  succeeded          case-agent  updated 2026-12-31T06:05:09.974Z
retry policy: none
attempts used: 1
[exit 0]
```

## 6. Worker is dead. Queue run B; it stays queued with no worker

```console
$ omega run --spec case.agent.json --input 'Summarise case 4412' --durable --queued --run-store runs.sqlite
omega run: Stored skills: none loaded (1 admitted). a --durable run is stored, and omega worker, which runs a queued, paused or recovered run in another process, does not load them.

Durable run: durable_run_99e7f059-7649-44b4-ab7a-39573d3e02a7
Run store: runs.sqlite
[exit 0]
```

```console
$ date -u +%H:%M:%SZ; kill -0 $(cat worker1.pid) 2>/dev/null || echo worker-1 still dead; omega runs list --run-store runs.sqlite
06:05:27Z
worker-1 still dead
ID        STATUS     AGENT       STARTED  STEPS    COST
99e7f059  queued     case-agent  4s ago   unknown  unknown
0e1439c6  succeeded  case-agent  18s ago  unknown  unknown
bbb50a72  paused     case-agent  32s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

## 7. Restart #1: start worker-2. Run B is picked up; run A is not re-run; paused run still waits

```console
$ omega worker --run-store runs.sqlite --watch --worker-id worker-2 > worker2.log 2>&1 & echo $! > worker2.pid; echo started worker-2 pid $(cat worker2.pid)
started worker-2 pid 33021
[exit 0]
```

```console
$ kill -0 $(cat worker2.pid) && echo worker-2 alive; omega runs list --run-store runs.sqlite
worker-2 alive
ID        STATUS     AGENT       STARTED  STEPS    COST
99e7f059  succeeded  case-agent  3s ago   unknown  unknown
0e1439c6  succeeded  case-agent  21s ago  unknown  unknown
bbb50a72  paused     case-agent  35s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

```console
$ kill -TERM $(cat worker2.pid); sleep 1; kill -0 $(cat worker2.pid) 2>/dev/null || echo worker-2 is dead; cat worker2.log
worker-2 is dead
[exit 0]
```

## 8. Restart #2: start worker-3, then resume the paused run

```console
$ omega runs list --run-store runs.sqlite
ID        STATUS     AGENT       STARTED  STEPS    COST
99e7f059  succeeded  case-agent  4s ago   unknown  unknown
0e1439c6  succeeded  case-agent  22s ago  unknown  unknown
bbb50a72  paused     case-agent  37s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

```console
$ omega worker --run-store runs.sqlite --watch --worker-id worker-3 > worker3.log 2>&1 & echo $! > worker3.pid; echo started worker-3 pid $(cat worker3.pid)
started worker-3 pid 33046
[exit 0]
```

```console
$ kill -0 $(cat worker3.pid) && echo worker-3 alive; omega runs list --run-store runs.sqlite
worker-3 alive
ID        STATUS     AGENT       STARTED  STEPS    COST
99e7f059  succeeded  case-agent  7s ago   unknown  unknown
0e1439c6  succeeded  case-agent  26s ago  unknown  unknown
bbb50a72  paused     case-agent  40s ago  unknown  unknown
  reason PAUSED
[exit 0]
```

```console
$ omega runs resume bbb50a72 --reason 'restart test done' --run-store runs.sqlite
re-queued: durable_run_bbb50a72-ffcf-440d-b9bd-215f69d51fb9  queued             case-agent  updated 2026-12-31T06:05:36.365Z
Resumed by you.
[exit 0]
```

```console
$ omega runs list --run-store runs.sqlite
ID        STATUS     AGENT       STARTED  STEPS    COST
99e7f059  succeeded  case-agent  11s ago  unknown  unknown
0e1439c6  succeeded  case-agent  29s ago  unknown  unknown
bbb50a72  succeeded  case-agent  2s ago   unknown  unknown
[exit 0]
```

## 9. Exactly-once check: attempts, assigned worker, output per run

```console
$ omega runs get bbb50a72 --run-store runs.sqlite
durable_run_bbb50a72-ffcf-440d-b9bd-215f69d51fb9  succeeded          case-agent  updated 2026-12-31T06:05:37.110Z
retry policy: none
attempts used: 1
[exit 0]
```

```console
$ omega runs get 0e1439c6 --run-store runs.sqlite
durable_run_0e1439c6-5e2d-461a-bf4a-cb4130ed8576  succeeded          case-agent  updated 2026-12-31T06:05:09.974Z
retry policy: none
attempts used: 1
[exit 0]
```

```console
$ omega runs get 99e7f059 --run-store runs.sqlite
durable_run_99e7f059-7649-44b4-ab7a-39573d3e02a7  succeeded          case-agent  updated 2026-12-31T06:05:28.468Z
retry policy: none
attempts used: 1
[exit 0]
```

```console
$ for id in bbb50a72 0e1439c6 99e7f059; do omega runs get $id --run-store runs.sqlite --json | python3 -c 'import sys,json; r=json.load(sys.stdin)["run"]; print(r["id"], r["status"], "worker="+r["metadata"]["assignedWorkerId"], "started="+r["startedAt"], "ended="+r["endedAt"], "output="+repr(r["output"]["content"]))'; done
durable_run_bbb50a72-ffcf-440d-b9bd-215f69d51fb9 succeeded worker=worker-3 started=2026-12-31T06:05:37.068Z ended=2026-12-31T06:05:37.110Z output='Echo: hello'
durable_run_0e1439c6-5e2d-461a-bf4a-cb4130ed8576 succeeded worker=worker-1 started=2026-12-31T06:05:09.951Z ended=2026-12-31T06:05:09.974Z output='Echo: Summarise case 4411'
durable_run_99e7f059-7649-44b4-ab7a-39573d3e02a7 succeeded worker=worker-2 started=2026-12-31T06:05:28.444Z ended=2026-12-31T06:05:28.468Z output='Echo: Summarise case 4412'
[exit 0]
```

## 10. Restart #3: kill worker-3, start worker-4 (--json, not --watch). Nothing left to run; finished runs unchanged

```console
$ kill -9 $(cat worker3.pid); sleep 1; kill -0 $(cat worker3.pid) 2>/dev/null || echo worker-3 is dead; cat worker3.log
worker-3 is dead
[exit 0]
```

```console
$ omega worker --run-store runs.sqlite --worker-id worker-4 --json
{
  "runStore": "runs.sqlite",
  "provider": "echo",
  "traceEvents": 0,
  "worker": {
    "workerId": "worker-4",
    "dispatched": 0,
    "idlePolls": 1,
    "startedAt": "2026-12-31T06:05:51.427Z",
    "endedAt": "2026-12-31T06:05:51.428Z",
    "durationMs": 1,
    "stoppedReason": "idle",
    "runs": []
  },
  "exit": {
    "code": 0,
    "reason": "No run was available to drain.",
    "failedRunIds": []
  }
}
[exit 0]
```

```console
$ omega runs list --run-store runs.sqlite
ID        STATUS     AGENT       STARTED  STEPS    COST
99e7f059  succeeded  case-agent  23s ago  unknown  unknown
0e1439c6  succeeded  case-agent  41s ago  unknown  unknown
bbb50a72  succeeded  case-agent  14s ago  unknown  unknown
[exit 0]
```

```console
$ for id in bbb50a72 0e1439c6 99e7f059; do omega runs get $id --run-store runs.sqlite --json | python3 -c 'import sys,json; r=json.load(sys.stdin)["run"]; print(r["id"], r["status"], "worker="+r["metadata"]["assignedWorkerId"], "ended="+r["endedAt"])'; done
durable_run_bbb50a72-ffcf-440d-b9bd-215f69d51fb9 succeeded worker=worker-3 ended=2026-12-31T06:05:37.110Z
durable_run_0e1439c6-5e2d-461a-bf4a-cb4130ed8576 succeeded worker=worker-1 ended=2026-12-31T06:05:09.974Z
durable_run_99e7f059-7649-44b4-ab7a-39573d3e02a7 succeeded worker=worker-2 ended=2026-12-31T06:05:28.468Z
[exit 0]
```

```console
$ omega runs stats --run-store runs.sqlite
error: Unknown option --run-store for omega runs stats.
[exit 2]
```

```console
$ kill -0 $(cat worker1.pid) 2>/dev/null; kill -0 $(cat worker2.pid) 2>/dev/null; kill -0 $(cat worker3.pid) 2>/dev/null; echo 'no test worker left running'; ls -la
no test worker left running
total 176
drwxr-xr-x@ 14 user  staff    448 31 Dec 11:35 .
drwxr-xr-x@ 12 user  staff    384 31 Dec 11:35 ..
drwx------@  3 user  staff     96 31 Dec 11:34 .omega
drwxr-xr-x@  7 user  staff    224 31 Dec 11:33 case-agent
-rw-r--r--@  1 user  staff   1723 31 Dec 11:34 case.agent.json
-rw-r--r--@  1 user  staff    458 31 Dec 11:34 lib.sh
-rw-r--r--@  1 user  staff  11286 31 Dec 11:35 restart-test-log.md
-rw-r--r--@  1 user  staff  57344 31 Dec 11:35 runs.sqlite
-rw-r--r--@  1 user  staff      0 31 Dec 11:35 worker1.log
-rw-r--r--@  1 user  staff      6 31 Dec 11:35 worker1.pid
-rw-r--r--@  1 user  staff      0 31 Dec 11:35 worker2.log
-rw-r--r--@  1 user  staff      6 31 Dec 11:35 worker2.pid
-rw-r--r--@  1 user  staff      0 31 Dec 11:35 worker3.log
-rw-r--r--@  1 user  staff      6 31 Dec 11:35 worker3.pid
[exit 0]
```

## Summary of what this log shows

- The store is a file on disk (`runs.sqlite`); runs were queued and listed while no worker process existed.
- Run `bbb50a72` (paused) stayed listed through worker-1 (SIGKILL) and worker-2 (SIGTERM), was resumed under worker-3, and ran once (`attempts used: 1`, `worker=worker-3`).
- Run `99e7f059` was queued while every worker was dead, stayed `queued`, and was run by worker-2 after the restart.
- After each restart, finished runs kept the same worker id and end time; worker-4 reported `"dispatched": 0`.
- Not shown: a kill in the middle of a run. The echo model finishes a run in about 25 ms, so no worker was killed mid-execution; `--recover-stale-after-ms` was not exercised.
- The watching worker printed nothing to its log file in any of the three runs (killed before any summary).
- `omega runs stats --run-store` is not a valid option in 1.17.2 (`error: Unknown option --run-store for omega runs stats.`).
