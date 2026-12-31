# case/restart: the call is due at a set minute and the machine restarts

The case agent decides "call back at 06:49". These scripts kill the scheduler, the worker or the server just before that minute, start them again after it, and count how many times the call was placed.

**No real call is placed.** The step "place the call" is `standin_model.py`, a fake model endpoint on 127.0.0.1:18941. Each time an Omega worker really executes a run it asks its model, so each execution leaves one `ATTEMPT-START` line. The stand-in then writes one `CALL-PLACED` line per idempotency key, and `DUPLICATE-NOT-PLACED` for a repeat.

| File | What it is |
| --- | --- |
| `call-placer.agent.json` | The agent spec whose model is the stand-in. |
| `standin_model.py` | The stand-in dialer. Python standard library only. |
| `scheduler-tick.sh` | The "scheduler": every 5 s it asks `omega durable-task due-run` whether the call is due. |
| `goal2-run.sh` | Exact-minute test. Picks the next whole minute as T. About 5 minutes. |
| `goal2b-run.sh` | Kills a worker in the middle of a run. About 4 minutes. |
| `goal2c-run.sh` | A schedule looked at 3 hours and 7 days late (simulated clock). A few seconds. |
| `lib.sh` | Helper that writes each command and its real output to the log. |

## What you need

Omega 1.17.2 on your `PATH` (`npm install @future-agi/omega@1.17.2`), plus `bash`, `curl`, `python3`, `lsof` and `pgrep`. Written and run on macOS (`date -r` is the macOS form). No key.

## Run it

```bash
cd case/restart
rm -rf g2  && bash goal2-run.sh     # exact minute
rm -rf g2m && bash goal2b-run.sh    # kill in the middle of a run
bash goal2c-run.sh                  # late first look
```

The scripts open loopback listeners on 18941 (stand-in), 18942 and 18943 (`omega serve`) and close them. They write `run-logs/goal2-exact-minute.md`; `goal2-run.sh` starts that file again, the other two add to it. `g2/`, `g2m/` and `run-logs/` are not committed. `goal2-run.sh` leaves the stand-in running for `goal2b-run.sh`, which stops it at the end. `goal2b-run.sh` starts the stand-in itself if it is not running.

## What you should see

In `run-logs/goal2-exact-minute.md`:

- Scheduler and worker both dead across T (case A): the first tick after the restart says `due=yes queued=yes`, the next says `alreadyQueued=yes`, and the run is `succeeded`.
- Worker dead, scheduler alive (case B): the run is `queued` at T and `succeeded` after the restart.
- 40 seconds later: `grep -c ATTEMPT-START` prints `2` (one for A, one for B), `calls-placed.log` has 2 lines, and there is no `duplicates-suppressed.log`.
- Server cron, server down about 90 s (case C): `did not run at ...: the server was stopped or busy for more than a minute`, and `last skipped` is set.
- Server cron, server down about 30 s (case D): `last run` is T, `last skipped none`.
- Kill in the middle of a run: the run stays `running`. A new worker says `No run was available to drain.` A worker with `--recover-stale-after-ms 10000` says `Recovered stale running job for redispatch.` and runs it again from the start: two `ATTEMPT-START key=midrun-1` lines, one `CALL-PLACED key=midrun-1`, one `DUPLICATE-NOT-PLACED key=midrun-1`.

Logs of the first runs: [docs/test-logs/goal2-exact-minute.md](../../docs/test-logs/goal2-exact-minute.md), and the earlier, simpler restart test [docs/test-logs/restart-test-log.md](../../docs/test-logs/restart-test-log.md) (its scripts are not in this repo).

## Limits

- The stand-in dialer places no call. An Omega tool that places a real call was not built.
- **"Exactly once" comes from the idempotency key check in the stand-in, not from Omega.** After a recovery the run is executed twice, and `omega runs get` still prints `attempts used: 1`. A real dialer must check the key where the call is placed, or the call is placed twice.
- Recovery is opt-in. Without `--recover-stale-after-ms` a run whose worker died stays `running`.
- "More than a minute late is skipped" is true for server crons only. The local `durable-task due-run` schedule and a delayed run (`omega runs create --after-seconds`) did not skip.
- There is no local scheduler daemon. Something must call `omega durable-task due-run` on a timer; here it is a 5 s shell loop.
- Lateness beyond 85 s for the local schedule used `--now`, not real waiting.
- The mid-run kill was tested on the local worker only, not on a run inside `omega serve`.
- Workers used the stand-in or the echo model, never a real model.
