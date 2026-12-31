#!/bin/bash
# Goal 3 orchestrator. Every step goes through r(), which writes the command and its real output to the log.
cd "$(dirname "$0")" || exit 1
export LOG="$PWD/run-logs/goal3-approval.md" HERE="$PWD"
. ../restart/lib.sh
mkdir -p g3
SRV="--server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token"
killtree() { for p in $(pgrep -P "$1") "$1"; do kill -9 "$p"; done; }
start_srv() { ( cd g3/case-server || exit 1; omega serve --host 127.0.0.1 --port 18952 --token-file .omega/serve/token --create-token-file --no-studio >> ../case-server.log 2>&1 & echo $! > ../case-server.pid )
  for i in $(seq 1 30); do curl -s http://127.0.0.1:18952/health | grep -q '"status":"ok"' && break; sleep 1; done
  echo "case-server pid $(cat g3/case-server.pid) health: $(curl -s http://127.0.0.1:18952/health) at $(date -u +%H:%M:%SZ)"; }
pending_id() { omega approvals list $SRV | awk '/^approval:/{print $1; exit}'; }
last_run() { omega runs list $SRV | awk 'NR==2{print $1}'; }
export -f killtree start_srv pending_id last_run; export SRV

cat > "$LOG" <<'HDR'
# Goal 3: pause for a person

Real commands and real output, in order. Run in `case/approval` on macOS by `goal3-run.sh` (bash), which sends every step through `r()` in `lib.sh`; `[exit N]` lines are added by that wrapper. `@future-agi/omega` 1.17.2, `OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off`, echo model, times UTC.

The case is the workflow `case-offer-gate.workflow.json`: `call_result` (input) -> `offer_check` (decision) -> if `event` is `offer_received`: `patient_decides` (approval) -> approved: `act_on_yes` (an echo agent, the only step that calls a model) -> `accepted`; rejected: `declined`. Anything else goes to `no_offer` without pausing. The events in `inputs/` are invented.

`omega approvals list|get|decide` talks to an Omega server, so part A runs the workflow under `omega serve` on 127.0.0.1:18952. Part B is the same case with no server (`omega workflow run|approvals|approve`).

"Second terminal" here means a separate shell process started with `bash -c` that is given only the server address and the token file path; a literal second terminal window was not opened.

Shell helpers (defined in `goal3-run.sh`):

```sh
SRV="--server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token"
start_srv     # omega serve --host 127.0.0.1 --port 18952 --token-file .omega/serve/token --create-token-file --no-studio, in g3/case-server, then wait for /health
killtree PID  # kill -9 the server and its child process
pending_id    # omega approvals list $SRV | awk '/^approval:/{print $1; exit}'
last_run      # omega runs list $SRV | awk 'NR==2{print $1}'
```
HDR

note '## A. With a server: `omega approvals`'
note '### A1. Setup'
r 'omega --version; omega workflow validate case-offer-gate.workflow.json'
r 'python3 -c "import json;w=json.load(open(\"case-offer-gate.workflow.json\"));[print(n[\"id\"],n[\"kind\"],(n.get(\"config\") or {}).get(\"reason\",\"\")) for n in w[\"nodes\"]];[print(e[\"source\"],\"->\",e[\"target\"],e[\"kind\"],json.dumps(e.get(\"condition\",\"\"))) for e in w[\"edges\"]]"'
r 'cat inputs/offer-event.json; cat inputs/no-offer-event.json'
r 'cd g3 && OMEGA_OFFLINE=1 omega init case-server --model echo | head -1 && cp ../case-offer-gate.workflow.json case-server/omega.workflow.json && ls case-server'
r 'start_srv; grep "Omega agent server" g3/case-server.log'
r 'omega approvals list   # no server named: what the bare command does'

note '### A2. An event with no offer does not pause'
r 'omega runs create --entry workflow --input "$(cat inputs/no-offer-event.json)" $SRV | sed "s/  ·.*//"; sleep 2; omega runs list $SRV; omega approvals list $SRV'

note '### A3. An offer comes in: the run pauses and an approval is pending'
r 'omega runs create --entry workflow --input "$(cat inputs/offer-event.json)" $SRV | sed "s/  ·.*//"; sleep 2; omega runs list $SRV'
r 'omega approvals list $SRV'
r 'omega approvals get $(pending_id) $SRV'
r 'omega interrupts list $SRV'

note '### A4. Kill the server while the approval is pending, restart it: the approval is still there'
r 'killtree $(cat g3/case-server.pid); sleep 1; kill -0 $(cat g3/case-server.pid) 2>/dev/null || echo "case-server is dead"; omega approvals list $SRV'
r 'start_srv'
r 'omega approvals list $SRV; omega runs list $SRV'

note '### A5. Approve from a second shell process'
AID=$(pending_id); RID1=$(last_run); export AID RID1
r "echo \"first shell pid \$\$\"; bash -c 'echo \"second shell pid \$\$\"; export OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off; cd \"\$HERE\"; omega approvals decide $AID --approve --reason \"Mira Vance said yes by phone\" --server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token'"
r 'sleep 2; omega runs list $SRV'
r "omega runs get $RID1 \$SRV | cut -c1-700"
r 'omega approvals list --status all $SRV'
r "omega approvals get $AID \$SRV"

note '### A6. Decide the same approval again: it does not run a second time'
r "omega approvals decide $AID --approve --reason \"Mira Vance said yes by phone\" \$SRV"
r "omega approvals decide $AID --deny --reason \"changed my mind\" \$SRV"
r "sleep 1; omega runs list \$SRV; omega runs get $RID1 \$SRV | sed -n 1,3p | cut -c1-200"

note '### A7. A second offer, rejected'
r 'omega runs create --entry workflow --input "$(cat inputs/offer-event.json)" $SRV | sed "s/  ·.*//"; sleep 2; omega runs list $SRV; omega approvals list $SRV'
AID2=$(pending_id); RID2=$(last_run); export AID2 RID2
r "omega approvals decide $AID2 --deny \$SRV   # a rejection needs a reason"
r "bash -c 'echo \"second shell pid \$\$\"; export OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off; cd \"\$HERE\"; omega approvals decide $AID2 --deny --reason \"Mira Vance wants the claim paid in full\" --server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token'"
r "sleep 2; omega runs list \$SRV; omega runs get $RID2 \$SRV | cut -c1-700"
r "omega approvals get $AID2 \$SRV"
r 'omega approvals list --status all $SRV'
r 'killtree $(cat g3/case-server.pid); sleep 1; kill -0 $(cat g3/case-server.pid) 2>/dev/null || echo "case-server is dead"; lsof -nP -iTCP:18952 -sTCP:LISTEN; echo "[no listener on 18952 if nothing is shown above]"'

note '## B. Without a server: `omega workflow run`, `omega workflow approvals`, `omega workflow approve`'
WRS="--run-store g3/wf-runs.sqlite"; export WRS
note '### B1. An offer comes in: the local run stops at the approval'
r 'omega workflow run case-offer-gate.workflow.json --input-json "$(cat inputs/offer-event.json)" $WRS 2>&1 | grep -v -E "Warning|trace-warnings"'
r 'omega workflow approvals $WRS'
r 'omega workflow list $WRS'
WID=$(omega workflow approvals $WRS | awk '/^- /{print $2; exit}'); export WID
note '### B2. Approve from a second shell process'
r "bash -c 'echo \"second shell pid \$\$\"; export OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off; cd \"\$HERE\"; omega workflow approve $WID --approval offer-decision --reason \"Mira Vance said yes by phone\" --run-store g3/wf-runs.sqlite 2>&1 | grep -v -E \"Warning|trace-warnings\"'"
r 'omega workflow approvals $WRS; omega workflow list $WRS'
r "omega workflow get $WID \$WRS | cut -c1-900"
note '### B3. Approve the same run again'
r "omega workflow approve $WID --approval offer-decision --reason \"again\" \$WRS 2>&1 | grep -v -E \"Warning|trace-warnings\" | cut -c1-600"
r 'omega workflow list $WRS'
note '### B4. A second offer, rejected'
r 'omega workflow run case-offer-gate.workflow.json --input-json "$(cat inputs/offer-event.json)" $WRS 2>&1 | grep -E "^Run:|^Status|^Waiting" | cut -c1-200'
WID2=$(omega workflow approvals $WRS | awk '/^- /{print $2; exit}'); export WID2
r "omega workflow approve $WID2 --approval offer-decision --reject --reason \"Mira Vance wants the claim paid in full\" \$WRS 2>&1 | grep -v -E \"Warning|trace-warnings\" | cut -c1-900"
r 'omega workflow approvals $WRS; omega workflow list $WRS'
note '### B5. Limit found: `omega workflow approve` cannot load an agent from `--spec`'
note 'Same workflow, but `act_on_yes` names the agent by id (`agentId`) and the agent comes from `--spec decision-recorder.agent.json`. `omega workflow approve` has no `--spec` option.'
r 'omega workflow run case-offer-gate.byref.workflow.json --spec decision-recorder.agent.json --input-json "$(cat inputs/offer-event.json)" --run-store g3/wf-byref.sqlite 2>&1 | grep -E "^Run:|^Status" '
r 'omega workflow approve $(omega workflow approvals --run-store g3/wf-byref.sqlite | awk "/^- /{print \$2; exit}") --approval offer-decision --run-store g3/wf-byref.sqlite 2>&1 | grep -E "^Provider|^Status|^Failed|^Continuations"'
r 'omega workflow approve $(omega workflow list --run-store g3/wf-byref.sqlite | awk "/^- /{print \$2; exit}") --approval offer-decision --spec decision-recorder.agent.json --run-store g3/wf-byref.sqlite 2>&1 | head -3 | cut -c1-300'
note '## Cleanup'
r 'pgrep -fl "omega serve" | cut -c1-80; lsof -nP -iTCP:18952 -sTCP:LISTEN; echo "[nothing listed above means no server from this log is running]"'
echo GOAL3-DONE
