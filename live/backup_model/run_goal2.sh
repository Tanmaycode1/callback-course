#!/bin/bash
# Goal 2: one 6-turn "call" through Omega's endpoint pool; the MAIN endpoint is killed while it answers turn 3. Writes ../run-logs/log-goal2-backup-model.txt
source "$(dirname "$0")/../lib.sh"
D=$P5/backup_model
cd "$D"
MAINURL=http://127.0.0.1:18801/v1
BACKURL=http://127.0.0.1:18802/v1
EVAL="$OMEGA eval --spec omega.agent.json --suite call.eval.json --provider chat-completions --provider-id call-model --model stub-model"

start_stub() { # name port
  printf '\n$ %s\n' "$PY ../stubs/model_stub.py --port $2 --name $1 --delay-ms 500 > $1.out 2>&1 &"
  $PY "$P5/stubs/model_stub.py" --port $2 --name $1 --delay-ms 500 > "$D/$1.out" 2>&1 &
  eval "PID_$1=$!"; wait_port $2; echo "$1 stub pid $! is up on port $2 (each answer takes 500 ms on purpose)"
}
# run_call <label> <when to kill MAIN: never | STUBNAME:N (when that stub logs "REQUEST N received")> <base-url flags...>
run_call() {
  local label=$1 when=$2; shift 2
  local cmd="$EVAL $* --trace-out $label.trace.json --json > $label.result.json 2> $label.stderr.txt"
  printf '\n$ %s &\n' "$cmd"
  local t0=$(python3 -c 'import time;print(time.time())')
  eval "$cmd" &
  local EP=$!
  if [ "$when" != never ]; then
    local stub=${when%%:*} n=${when##*:}
    for i in $(seq 1 400); do grep -q "$stub REQUEST $n received" "$D/$stub.out" && break; sleep 0.02; done
    kill -9 $PID_MAIN
    printf '$ kill -9 %s   # MAIN, sent at %s, right after %s logged "REQUEST %s received"\n' "$PID_MAIN" "$(date '+%H:%M:%S')" "$stub" "$n"
  fi
  for i in $(seq 1 3000); do kill -0 $EP 2>/dev/null || break; sleep 0.1; done
  if kill -0 $EP 2>/dev/null; then kill $EP; echo "omega eval still running after 300 s, stopped it"; fi
  wait $EP; local code=$?
  local t1=$(python3 -c 'import time;print(time.time())')
  printf '[exit %s] wall time %s s\n' "$code" "$(python3 -c "print(round($t1-$t0,2))")"
  run "cat $label.stderr.txt"
  run "python3 summarize.py $label.result.json $label.trace.json"
}
{
note "Goal 2 log, started $(date '+%Y-%m-%d %H:%M:%S %Z'). cwd: live/backup_model"
run "$OMEGA --version"
note "0. What Omega documents: the flag text this demo relies on"
run "$OMEGA eval --help | grep -n -B1 -A2 'load-balance'"
run "$OMEGA run --spec omega.agent.json --input hi --provider chat-completions --base-url $MAINURL"
run "$OMEGA chat --help | grep -n -A2 -E 'max-retries|allow-metered-failover|retry-window'"
run "$OMEGA auth status"
run "cat omega.agent.json"
run "cat call.eval.json"

note "1. NORMAL CALL: main and backup both up, pool of two endpoints"
start_stub MAIN 18801; start_stub BACKUP 18802
run_call normal never --base-url $MAINURL --base-url $BACKURL
run "cat MAIN.out BACKUP.out"
kill $PID_MAIN $PID_BACKUP; wait $PID_MAIN $PID_BACKUP 2>/dev/null

note "2a. WITH A BACKUP, MAIN killed BETWEEN its answers (while BACKUP is answering turn 2, MAIN idle)"
start_stub MAIN 18801; start_stub BACKUP 18802
run_call with_backup_idle_kill BACKUP:1 --base-url $MAINURL --base-url $BACKURL
run "cat MAIN.out BACKUP.out"
kill $PID_BACKUP; wait $PID_MAIN $PID_BACKUP 2>/dev/null

note "2b. WITH A BACKUP, MAIN killed IN THE MIDDLE of an answer (it has received turn 3 and is still writing)"
start_stub MAIN 18801; start_stub BACKUP 18802
run_call with_backup_midanswer_kill MAIN:2 --base-url $MAINURL --base-url $BACKURL
run "cat MAIN.out BACKUP.out"
kill $PID_BACKUP; wait $PID_MAIN $PID_BACKUP 2>/dev/null

note "2c. WITH A BACKUP, MAIN already dead before the call starts (nothing listens on 18801)"
start_stub BACKUP 18802
run "lsof -nP -iTCP:18801 -sTCP:LISTEN; echo '(nothing listed = MAIN is down)'"
run_call with_backup_main_down never --base-url $MAINURL --base-url $BACKURL
run "cat BACKUP.out"
kill $PID_BACKUP; wait $PID_BACKUP 2>/dev/null

note "3a. WITHOUT A BACKUP: only the MAIN endpoint, killed in the middle of answering turn 3"
start_stub MAIN 18801
run_call no_backup_midanswer_kill MAIN:3 --base-url $MAINURL
run "cat MAIN.out"
wait $PID_MAIN 2>/dev/null

note "3b. WITHOUT A BACKUP: only the MAIN endpoint, and it is already down"
run_call no_backup_main_down never --base-url $MAINURL

note "4. Cleanup"
run "lsof -nP -iTCP:18801 -iTCP:18802 -sTCP:LISTEN; echo '(no listeners listed above = both ports are free)'"
note "Goal 2 log ended $(date '+%H:%M:%S')"
} > "$P5/run-logs/log-goal2-backup-model.txt" 2>&1
