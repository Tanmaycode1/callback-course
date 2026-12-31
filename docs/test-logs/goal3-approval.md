# Goal 3: pause for a person

Real commands and real output, in order. Run in `~/callback-omega/part2b` on macOS by `goal3-run.sh` (bash), which sends every step through `r()` in `lib.sh`; `[exit N]` lines are added by that wrapper. `@future-agi/omega` 1.17.2, `OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off`, echo model, times UTC.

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

## A. With a server: `omega approvals`

### A1. Setup

```console
$ omega --version; omega workflow validate case-offer-gate.workflow.json
1.17.2
Workflow: case-offer-gate.workflow.json
Validation: ready
Issues: 0 error(s), 0 warning(s), 0 info
[exit 0]
```

```console
$ python3 -c "import json;w=json.load(open(\"case-offer-gate.workflow.json\"));[print(n[\"id\"],n[\"kind\"],(n.get(\"config\") or {}).get(\"reason\",\"\")) for n in w[\"nodes\"]];[print(e[\"source\"],\"->\",e[\"target\"],e[\"kind\"],json.dumps(e.get(\"condition\",\"\"))) for e in w[\"edges\"]]"
call_result input 
offer_check decision 
patient_decides approval The insurer made an offer. The agent may not accept it. Mira Vance must decide.
act_on_yes agent 
accepted output 
declined output 
no_offer output 
call_result -> offer_check next ""
offer_check -> patient_decides branch {"path": "output.event", "equals": "offer_received"}
offer_check -> no_offer fallback ""
patient_decides -> act_on_yes branch {"path": "output.approved", "equals": true}
patient_decides -> declined branch {"path": "output.approved", "equals": false}
act_on_yes -> accepted next ""
[exit 0]
```

```console
$ cat inputs/offer-event.json; cat inputs/no-offer-event.json
{
  "event": "offer_received",
  "claim": "CLM-2026-118734",
  "call": "call 2",
  "offer": "Goodwill payment of 40 percent of the billed amount if the claim is closed today.",
  "agent_said": "I cannot accept offers. I will pass this to Ms Vance."
}{
  "event": "on_hold",
  "claim": "CLM-2026-118734",
  "call": "call 2",
  "note": "Rep put the call on hold. No offer was made."
}
[exit 0]
```

```console
$ cd g3 && OMEGA_OFFLINE=1 omega init case-server --model echo | head -1 && cp ../case-offer-gate.workflow.json case-server/omega.workflow.json && ls case-server
Created case-server in ~/callback-omega/part2b/g3/case-server (6 files, echo model).
omega.agent.json
omega.workflow.json
README.md
[exit 0]
```

```console
$ start_srv; grep "Omega agent server" g3/case-server.log
case-server pid 44346 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:49:11Z
Omega agent server: case-server, 2 entries (workflow, agent)
[exit 0]
```

```console
$ omega approvals list   # no server named: what the bare command does
error: invalid_request: Use matched pairs: --server and --token-file, or OMEGA_APPROVALS_SERVER and OMEGA_APPROVALS_TOKEN_FILE, or the active profile server and token. Do not mix sources.
[exit 2]
```

### A2. An event with no offer does not pause

```console
$ omega runs create --entry workflow --input "$(cat inputs/no-offer-event.json)" $SRV | sed "s/  ·.*//"; sleep 2; omega runs list $SRV; omega approvals list $SRV
created workflow_run_619d1384-af53-40a1-92e2-4a59f9f53773  running
ID        STATUS  AGENT            STARTED  STEPS  COST
619d1384  done    case-offer-gate  2s ago   0      unknown
(no approvals)
0 pending on the server
[exit 0]
```

### A3. An offer comes in: the run pauses and an approval is pending

```console
$ omega runs create --entry workflow --input "$(cat inputs/offer-event.json)" $SRV | sed "s/  ·.*//"; sleep 2; omega runs list $SRV
created workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  running
ID        STATUS            AGENT            STARTED  STEPS  COST
91c29192  waiting_approval  case-offer-gate  2s ago   0      unknown
619d1384  done              case-offer-gate  5s ago   0      unknown
[exit 0]
```

```console
$ omega approvals list $SRV
ID  RUN  KIND  STATUS  RISK  TITLE  REQUESTED
approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed  workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  interrupt  pending  -  Approve patient_decides  2026-12-31T06:49:14.846Z
1 pending on the server
[exit 0]
```

```console
$ omega approvals get $(pending_id) $SRV
Approval   approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed
Title      Approve patient_decides
Status     pending
Kind       interrupt (source studio)
Run        workflow_run_91c29192-dc6b-4801-9578-3312eb60015b
Thread     -
Detail     The insurer made an offer. The agent may not accept it. Mira Vance must decide. Deny takes the step's reject branch.
Subject    44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a
Node       patient_decides
Allowed    approve, deny
On deny    branch
Who        roles runs:update
Requested  2026-12-31T06:49:14.846Z
Links      run /studio/v1/runs/workflow_run_91c29192-dc6b-4801-9578-3312eb60015b
[exit 0]
```

```console
$ omega interrupts list $SRV
ID  RUN  THREAD  KIND  STATUS  SUMMARY  CREATED
approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed  workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  -  approval  pending  The insurer made an offer. The agent may not accept it. Mira Vance must decide.  2026-12-31T06:49:14.846Z
1 pending on the server
[exit 0]
```

### A4. Kill the server while the approval is pending, restart it: the approval is still there

```console
$ killtree $(cat g3/case-server.pid); sleep 1; kill -0 $(cat g3/case-server.pid) 2>/dev/null || echo "case-server is dead"; omega approvals list $SRV
case-server is dead
error: request_failed: Approval request failed, timed out, or returned invalid JSON; check the connection and token file.
[exit 1]
```

```console
$ start_srv
case-server pid 44446 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:49:20Z
[exit 0]
```

```console
$ omega approvals list $SRV; omega runs list $SRV
ID  RUN  KIND  STATUS  RISK  TITLE  REQUESTED
approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed  workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  interrupt  pending  -  Approve patient_decides  2026-12-31T06:49:14.846Z
1 pending on the server
ID        STATUS            AGENT            STARTED  STEPS  COST
91c29192  waiting_approval  case-offer-gate  6s ago   1      unknown
619d1384  done              case-offer-gate  9s ago   0      unknown
[exit 0]
```

### A5. Approve from a second shell process

```console
$ echo "first shell pid $$"; bash -c 'echo "second shell pid $$"; export PATH=~/callback-omega/node_modules/.bin:$PATH OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off; cd ~/callback-omega/part2b; omega approvals decide approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed --approve --reason "Mira Vance said yes by phone" --server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token'
first shell pid 44325
second shell pid 44502
Decided approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed: approve (receipt receipt_796689e0-322b-4a76-8f46-6a76343523af)
Approved by operator key
[exit 0]
```

```console
$ sleep 2; omega runs list $SRV
ID        STATUS  AGENT            STARTED  STEPS  COST
91c29192  done    case-offer-gate  9s ago   0      unknown
619d1384  done    case-offer-gate  12s ago  0      unknown
[exit 0]
```

```console
$ omega runs get 91c29192 $SRV | cut -c1-700
error: Run 91c29192 was not found on this server (HTTP 404). If you copied an internal agent run ID from a trace file, use the enclosing workflow run ID instead. On the same server and token, omega runs list --json lists workflow run IDs in runs[].id. To list a workflow's recorded agent run IDs, run omega runs get <workflow-run-id> --json and check run.agentRuns.
[exit 0]
```

```console
$ omega approvals list --status all $SRV
ID  RUN  KIND  STATUS  RISK  TITLE  REQUESTED
approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed  workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  interrupt  resolved  -  Approve patient_decides  2026-12-31T06:49:14.846Z
0 pending on the server
[exit 0]
```

```console
$ omega approvals get approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed $SRV
Approval   approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed
Title      Approve patient_decides
Status     resolved
Kind       interrupt (source studio)
Run        workflow_run_91c29192-dc6b-4801-9578-3312eb60015b
Thread     -
Detail     The insurer made an offer. The agent may not accept it. Mira Vance must decide. Deny takes the step's reject branch.
Subject    44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a
Node       patient_decides
Allowed    approve, deny
On deny    branch
Who        roles runs:update
Requested  2026-12-31T06:49:14.846Z
Decided    2026-12-31T06:49:21.833Z
Outcome    Approved by operator key
Reason     Mira Vance said yes by phone
Receipt    receipt_796689e0-322b-4a76-8f46-6a76343523af
Links      run /studio/v1/runs/workflow_run_91c29192-dc6b-4801-9578-3312eb60015b
[exit 0]
```

### A6. Decide the same approval again: it does not run a second time

```console
$ omega approvals decide approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed --approve --reason "Mira Vance said yes by phone" $SRV
Already decided approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed the same way: approve (receipt receipt_796689e0-322b-4a76-8f46-6a76343523af); nothing changed
Approved by operator key
[exit 0]
```

```console
$ omega approvals decide approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed --deny --reason "changed my mind" $SRV
error: request_failed: APPROVAL_ALREADY_DECIDED: This approval was decided with a different decision. Next: Read the approval to see its resolution. (HTTP 409)
[exit 1]
```

```console
$ sleep 1; omega runs list $SRV; omega runs get 91c29192 $SRV | sed -n 1,3p | cut -c1-200
ID        STATUS  AGENT            STARTED  STEPS  COST
91c29192  done    case-offer-gate  11s ago  0      unknown
619d1384  done    case-offer-gate  14s ago  0      unknown
error: Run 91c29192 was not found on this server (HTTP 404). If you copied an internal agent run ID from a trace file, use the enclosing workflow run ID instead. On the same server and token, omega runs list --json lists workflow run IDs in runs[].id. To list a workflow's recorded agent run IDs, run omega runs get <workflow-run-id> --json and check run.agentRuns.
[exit 0]
```

### A7. A second offer, rejected

```console
$ omega runs create --entry workflow --input "$(cat inputs/offer-event.json)" $SRV | sed "s/  ·.*//"; sleep 2; omega runs list $SRV; omega approvals list $SRV
created workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618  running
ID        STATUS            AGENT            STARTED  STEPS  COST
ac249940  waiting_approval  case-offer-gate  2s ago   0      unknown
91c29192  done              case-offer-gate  14s ago  0      unknown
619d1384  done              case-offer-gate  17s ago  0      unknown
ID  RUN  KIND  STATUS  RISK  TITLE  REQUESTED
approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9  workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618  interrupt  pending  -  Approve patient_decides  2026-12-31T06:49:27.285Z
1 pending on the server
[exit 0]
```

```console
$ omega approvals decide approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9 --deny $SRV   # a rejection needs a reason
error: invalid_request: --deny needs --reason <text>: the server keeps it on the receipt and shows it to the run.
[exit 2]
```

```console
$ bash -c 'echo "second shell pid $$"; export PATH=~/callback-omega/node_modules/.bin:$PATH OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off; cd ~/callback-omega/part2b; omega approvals decide approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9 --deny --reason "Mira Vance wants the claim paid in full" --server http://127.0.0.1:18952 --token-file g3/case-server/.omega/serve/token'
second shell pid 44590
Decided approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9: deny (receipt receipt_a2677f22-4292-495a-b467-fc7f06204d21)
Denied by operator key: Mira Vance wants the claim paid in full
[exit 0]
```

```console
$ sleep 2; omega runs list $SRV; omega runs get ac249940 $SRV | cut -c1-700
ID        STATUS  AGENT            STARTED  STEPS  COST
ac249940  done    case-offer-gate  5s ago   0      unknown
91c29192  done    case-offer-gate  18s ago  0      unknown
619d1384  done    case-offer-gate  21s ago  0      unknown
error: Run ac249940 was not found on this server (HTTP 404). If you copied an internal agent run ID from a trace file, use the enclosing workflow run ID instead. On the same server and token, omega runs list --json lists workflow run IDs in runs[].id. To list a workflow's recorded agent run IDs, run omega runs get <workflow-run-id> --json and check run.agentRuns.
[exit 0]
```

```console
$ omega approvals get approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9 $SRV
Approval   approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9
Title      Approve patient_decides
Status     resolved
Kind       interrupt (source studio)
Run        workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618
Thread     -
Detail     The insurer made an offer. The agent may not accept it. Mira Vance must decide. Deny takes the step's reject branch.
Subject    44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a
Node       patient_decides
Allowed    approve, deny
On deny    branch
Who        roles runs:update
Requested  2026-12-31T06:49:27.285Z
Decided    2026-12-31T06:49:30.888Z
Outcome    Denied by operator key: Mira Vance wants the claim paid in full
Receipt    receipt_a2677f22-4292-495a-b467-fc7f06204d21
Links      run /studio/v1/runs/workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618
[exit 0]
```

```console
$ omega approvals list --status all $SRV
ID  RUN  KIND  STATUS  RISK  TITLE  REQUESTED
approval:v1:178a63c71183d820845d93252f6c9c13d41364de3f89e8bc7583bd272a3e86ed  workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  interrupt  resolved  -  Approve patient_decides  2026-12-31T06:49:14.846Z
approval:v1:b9fa8b70161b1c0b48ddf740b0033d93faaef8d5241a60013680f9dfa000d2f9  workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618  interrupt  resolved  -  Approve patient_decides  2026-12-31T06:49:27.285Z
0 pending on the server
[exit 0]
```

```console
$ killtree $(cat g3/case-server.pid); sleep 1; kill -0 $(cat g3/case-server.pid) 2>/dev/null || echo "case-server is dead"; lsof -nP -iTCP:18952 -sTCP:LISTEN; echo "[no listener on 18952 if nothing is shown above]"
case-server is dead
[no listener on 18952 if nothing is shown above]
[exit 0]
```

## B. Without a server: `omega workflow run`, `omega workflow approvals`, `omega workflow approve`

### B1. An offer comes in: the local run stops at the approval

```console
$ omega workflow run case-offer-gate.workflow.json --input-json "$(cat inputs/offer-event.json)" $WRS 2>&1 | grep -v -E "Warning|trace-warnings"
Workflow: case-offer-gate.workflow.json
Provider: echo
Run: workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9
Trace: trace_1aaf563f-f7cb-4f9d-a237-d7e7451ef6d3
Status: waiting
Waiting for approval offer-decision at node patient_decides. Approve: omega workflow approve workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 --approval offer-decision --run-store g3/wf-runs.sqlite   Reject: add --reject --reason "<why>"
Supersteps: 3
Steps: 3
Checkpoints: 3
Trace events: 11
Run store: g3/wf-runs.sqlite

Output: {"waiting":{"kind":"approval","nodeId":"patient_decides","reason":"The insurer made an offer. The agent may not accept it. Mira Vance must decide.","approvalId":"offer-decision","input":{"event":"offer_received","claim":"CLM-2026-118734","call":"call 2","offer":"Goodwill payment of 40 percent of the billed amount if the claim is closed today.","agent_said":"I cannot accept offers. I will pass this to Ms Vance."}}}
[exit 0]
```

```console
$ omega workflow approvals $WRS
Workflow approval queue: g3/wf-runs.sqlite
Approvals: 1

- workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 approval=offer-decision workflow=case-offer-gate node=patient_decides checkpoint=workflow_checkpoint_ee93f872-14d9-4286-9383-2fcdadff78c9
  The insurer made an offer. The agent may not accept it. Mira Vance must decide.
[exit 0]
```

```console
$ omega workflow list $WRS
Workflow run store: g3/wf-runs.sqlite
Runs: 1

- workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 waiting workflow=case-offer-gate steps=3 checkpoints=3 events=14
[exit 0]
```

### B2. Approve from a second shell process

```console
$ bash -c 'echo "second shell pid $$"; export PATH=~/callback-omega/node_modules/.bin:$PATH OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off; cd ~/callback-omega/part2b; omega workflow approve workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 --approval offer-decision --reason "Mira Vance said yes by phone" --run-store g3/wf-runs.sqlite 2>&1 | grep -v -E "Warning|trace-warnings"'
second shell pid 44631
Workflow: g3/wf-runs.sqlite:workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9:offer-decision
Provider: echo
Run: workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9
Trace: trace_64173045-79f3-471f-ae19-f541610dd99e
Status: succeeded
Supersteps: 6
Steps: 6
Checkpoints: 7
Trace events: 27
Run store: g3/wf-runs.sqlite
Continuations: 1

Output: {"id":"run_a2b9cc4e-d74d-4b0c-8f8b-4e0401177c8e","agentId":"decision-recorder","sessionId":"session_4a11e5ad-2583-4b65-bcc7-6e88af6c9dc2","traceId":"trace_47c27e01-8ec1-42ec-acfa-b39003017c1a","content":"Echo: {\"kind\":\"approval\",\"nodeId\":\"patient_decides\",\"approvalId\":\"offer-decision\",\"approved\":true,\"input\":{\"event\":\"offer_received\",\"claim\":\"CLM-2026-118734\",\"call\":\"call 2\",\"offer\":\"Goodwill payment of 40 percent of the billed amount if the claim is closed today.\",\"agent_said\":\"I cannot accept offers. I will pass this to Ms Vance.\"},\"reason\":\"Mira Vance said yes by phone\",\"approvedBy\":\"user\"}","toolResults":[],"learningItems":0,"memoriesWritten":0,"guardrails":[{"guardrailId":"approval-for-external-actions","stage":"input","severity":"warn","action":"unenforced","reason":"No check enforces the \"approval-for-external-actions\" guardrail: attach one by id or set builtin."}]}
[exit 0]
```

```console
$ omega workflow approvals $WRS; omega workflow list $WRS
Workflow approval queue: g3/wf-runs.sqlite
Approvals: 0

Workflow run store: g3/wf-runs.sqlite
Runs: 1

- workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 succeeded workflow=case-offer-gate steps=6 checkpoints=7 events=32
[exit 0]
```

```console
$ omega workflow get workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 $WRS | cut -c1-900
Workflow run: workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9
Store: g3/wf-runs.sqlite
Workflow: case-offer-gate
Trace: trace_64173045-79f3-471f-ae19-f541610dd99e
Status: succeeded
Steps: 6
Checkpoints: 7
Stream events: 32

Output: {"id":"run_a2b9cc4e-d74d-4b0c-8f8b-4e0401177c8e","agentId":"decision-recorder","sessionId":"session_4a11e5ad-2583-4b65-bcc7-6e88af6c9dc2","traceId":"trace_47c27e01-8ec1-42ec-acfa-b39003017c1a","content":"Echo: {\"kind\":\"approval\",\"nodeId\":\"patient_decides\",\"approvalId\":\"offer-decision\",\"approved\":true,\"input\":{\"event\":\"offer_received\",\"claim\":\"CLM-2026-118734\",\"call\":\"call 2\",\"offer\":\"Goodwill payment of 40 percent of the billed amount if the claim is closed today.\",\"agent_said\":\"I cannot accept offers. I will pass this to Ms Vance.\"},\"reason\":\"Mira Vance said yes by phone\",\"approvedBy\":\"user\"}","toolResults":[],"learningItems":0,"memoriesWritten":0,"guardrails":[{"guardrailId":"approval-for-external-actions","stage":"input","severity":"warn","action":"unenforced","reason":"No check enforces the \"approval-for-external-actions\" g
[exit 0]
```

### B3. Approve the same run again

```console
$ omega workflow approve workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 --approval offer-decision --reason "again" $WRS 2>&1 | grep -v -E "Warning|trace-warnings" | cut -c1-600
Workflow approval not found: workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 approval=offer-decision
Store: g3/wf-runs.sqlite
No pending approval offer-decision on this run (status succeeded): it was already decided, or the run moved on. Nothing changed. See: omega workflow get workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 --run-store g3/wf-runs.sqlite
[exit 0]
```

```console
$ omega workflow list $WRS
Workflow run store: g3/wf-runs.sqlite
Runs: 1

- workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 succeeded workflow=case-offer-gate steps=6 checkpoints=7 events=32
[exit 0]
```

### B4. A second offer, rejected

```console
$ omega workflow run case-offer-gate.workflow.json --input-json "$(cat inputs/offer-event.json)" $WRS 2>&1 | grep -E "^Run:|^Status|^Waiting" | cut -c1-200
Run: workflow_run_ec33bcce-9569-4361-8958-ee1c2b35ee52
Status: waiting
Waiting for approval offer-decision at node patient_decides. Approve: omega workflow approve workflow_run_ec33bcce-9569-4361-8958-ee1c2b35ee52 --approval offer-decision --run-store g3/wf-runs.sqlite  
[exit 0]
```

```console
$ omega workflow approve workflow_run_ec33bcce-9569-4361-8958-ee1c2b35ee52 --approval offer-decision --reject --reason "Mira Vance wants the claim paid in full" $WRS 2>&1 | grep -v -E "Warning|trace-warnings" | cut -c1-900
Workflow: g3/wf-runs.sqlite:workflow_run_ec33bcce-9569-4361-8958-ee1c2b35ee52:offer-decision
Provider: echo
Run: workflow_run_ec33bcce-9569-4361-8958-ee1c2b35ee52
Trace: trace_41e9bb22-2336-4ae9-8303-2e6ec9307a13
Status: succeeded
Supersteps: 5
Steps: 5
Checkpoints: 6
Trace events: 9
Run store: g3/wf-runs.sqlite
Continuations: 1

Output: {"kind":"approval","nodeId":"patient_decides","approvalId":"offer-decision","approved":false,"input":{"event":"offer_received","claim":"CLM-2026-118734","call":"call 2","offer":"Goodwill payment of 40 percent of the billed amount if the claim is closed today.","agent_said":"I cannot accept offers. I will pass this to Ms Vance."},"reason":"Mira Vance wants the claim paid in full","approvedBy":"user"}
[exit 0]
```

```console
$ omega workflow approvals $WRS; omega workflow list $WRS
Workflow approval queue: g3/wf-runs.sqlite
Approvals: 0

Workflow run store: g3/wf-runs.sqlite
Runs: 2

- workflow_run_7d21341c-2fed-4d5e-bbfa-7de9e4ca91c9 succeeded workflow=case-offer-gate steps=6 checkpoints=7 events=32
- workflow_run_ec33bcce-9569-4361-8958-ee1c2b35ee52 succeeded workflow=case-offer-gate steps=5 checkpoints=6 events=25
[exit 0]
```

### B5. Gotcha: `omega workflow approve` must be given `--spec` again when the agent is named by id

Same workflow, but `act_on_yes` names the agent by id (`agentId`) and the agent comes from `--spec decision-recorder.agent.json`. The usage line of `omega workflow approve` lists no `--spec` option. Without it the continuation fails (below) and the approval is used up; B6 in the addendum shows that passing `--spec` works.

```console
$ omega workflow run case-offer-gate.byref.workflow.json --spec decision-recorder.agent.json --input-json "$(cat inputs/offer-event.json)" --run-store g3/wf-byref.sqlite 2>&1 | grep -E "^Run:|^Status" 
Run: workflow_run_d2193371-bf9e-4b36-8a75-4d21317c490a
Status: waiting
[exit 0]
```

```console
$ omega workflow approve $(omega workflow approvals --run-store g3/wf-byref.sqlite | awk "/^- /{print \$2; exit}") --approval offer-decision --run-store g3/wf-byref.sqlite 2>&1 | grep -E "^Provider|^Status|^Failed|^Continuations"
Provider: echo
Status: failed
Continuations: 1
Failed node: act_on_yes Workflow node act_on_yes references unknown agent: decision-recorder
[exit 0]
```

```console
$ omega workflow approve $(omega workflow list --run-store g3/wf-byref.sqlite | awk "/^- /{print \$2; exit}") --approval offer-decision --spec decision-recorder.agent.json --run-store g3/wf-byref.sqlite 2>&1 | head -3 | cut -c1-300
Workflow approval not found: workflow_run_d2193371-bf9e-4b36-8a75-4d21317c490a approval=offer-decision
Store: g3/wf-byref.sqlite
No pending approval offer-decision on this run (status failed): it was already decided, or the run moved on. Nothing changed. See: omega workflow get workflow_run_d2193371-bf9e-4b36-8a75-4d21317c490a --run-store g3/wf-byref.sqlite
[exit 0]
```

## Cleanup

```console
$ pgrep -fl "omega serve" | cut -c1-80; lsof -nP -iTCP:18952 -sTCP:LISTEN; echo "[nothing listed above means no server from this log is running]"
[nothing listed above means no server from this log is running]
[exit 0]
```

## Addendum (run afterwards by `goal3b-run.sh`)

### A8. The three `omega runs get <short id>` calls above failed with HTTP 404: the server wants the full run id. Same store, server started again, full ids

```console
$ start_srv
case-server pid 44782 health: {"status":"ok","worker":"ready","deployment":null,"stopped":null} at 06:49:57Z
[exit 0]
```

```console
$ omega runs list $SRV
ID        STATUS  AGENT            STARTED  STEPS  COST
ac249940  done    case-offer-gate  30s ago  0      unknown
91c29192  done    case-offer-gate  43s ago  0      unknown
619d1384  done    case-offer-gate  46s ago  0      unknown
[exit 0]
```

```console
$ for id in workflow_run_91c29192-dc6b-4801-9578-3312eb60015b workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618 workflow_run_619d1384-af53-40a1-92e2-4a59f9f53773; do omega runs get $id $SRV | cut -c1-420; echo; done
workflow_run_91c29192-dc6b-4801-9578-3312eb60015b  done               case-offer-gate  updated 2026-12-31T06:49:21.878Z  steps 0  tokens unknown  cost unknown
record: done  steps 0  tokens unknown  cost unknown
totals: no token counts reported  cost unknown (no call reported tokens)  calls 1 model, 0 tool
answer: {"id":"run_e86cd788-38b9-4873-bede-62dba5ceb1c2","agentId":"decision-recorder","sessionId":"session_3ab49f85-442f-48d1-9729-bcea0a93eb75","traceId":"trace_06c34ae2-58bc-48a6-a567-a0ad3425e747…

workflow_run_ac249940-2ef1-43b0-8e07-8228addb9618  done               case-offer-gate  updated 2026-12-31T06:49:30.907Z  steps 0  tokens unknown  cost unknown
record: done  steps 0  tokens unknown  cost unknown
totals: cost unpriced  calls 0 model, 0 tool
answer: {"kind":"approval","nodeId":"patient_decides","approvalId":"offer-decision","approved":false,"input":{"event":"offer_received","claim":"CLM-2026-118734","call":"call 2","offer":"Goodwill paym…

workflow_run_619d1384-af53-40a1-92e2-4a59f9f53773  done               case-offer-gate  updated 2026-12-31T06:49:11.988Z  steps 0  tokens unknown  cost unknown
record: done  steps 0  tokens unknown  cost unknown
totals: cost unpriced  calls 0 model, 0 tool
answer: {"event":"on_hold","claim":"CLM-2026-118734","call":"call 2","note":"Rep put the call on hold. No offer was made."}
[exit 0]
```

```console
$ killtree $(cat g3/case-server.pid); sleep 1; kill -0 $(cat g3/case-server.pid) 2>/dev/null || echo "case-server is dead"; lsof -nP -iTCP:18952 -sTCP:LISTEN; echo "[no listener on 18952 if nothing is shown above]"
case-server is dead
[no listener on 18952 if nothing is shown above]
[exit 0]
```

### B6. B5 again on a fresh waiting run, passing `--spec` to `omega workflow approve`

```console
$ omega workflow run case-offer-gate.byref.workflow.json --spec decision-recorder.agent.json --input-json "$(cat inputs/offer-event.json)" --run-store g3/wf-byref2.sqlite 2>&1 | grep -E "^Run:|^Status" 
Run: workflow_run_eeda3cee-60b8-429f-907f-e2eaca3d0589
Status: waiting
[exit 0]
```

```console
$ omega workflow approve $(omega workflow approvals --run-store g3/wf-byref2.sqlite | awk "/^- /{print \$2; exit}") --approval offer-decision --spec decision-recorder.agent.json --run-store g3/wf-byref2.sqlite 2>&1 | grep -v -E "Warning|trace-warnings" | head -8 | cut -c1-300
Workflow: g3/wf-byref2.sqlite:workflow_run_eeda3cee-60b8-429f-907f-e2eaca3d0589:offer-decision
Provider: echo
Run: workflow_run_eeda3cee-60b8-429f-907f-e2eaca3d0589
Trace: trace_7cd0b50e-3648-4514-a3c8-7ccc16e8aec9
Status: succeeded
Supersteps: 6
Steps: 6
Checkpoints: 7
[exit 0]
```

```console
$ omega workflow list --run-store g3/wf-byref2.sqlite; omega workflow approvals --run-store g3/wf-byref2.sqlite
Workflow run store: g3/wf-byref2.sqlite
Runs: 1

- workflow_run_eeda3cee-60b8-429f-907f-e2eaca3d0589 succeeded workflow=case-offer-gate-byref steps=6 checkpoints=7 events=32
Workflow approval queue: g3/wf-byref2.sqlite
Approvals: 0
[exit 0]
```
