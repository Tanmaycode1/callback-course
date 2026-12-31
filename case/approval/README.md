# case/approval: pause for a person when an offer comes in

The caller may not accept an offer. When a call ends with an offer, this workflow stops and waits until a person approves or rejects it. Any other event passes through with no pause.

`call_result` (input) -> `offer_check` (decision) -> if `event` is `offer_received`: `patient_decides` (approval) -> approved: `act_on_yes` -> `accepted`; rejected: `declined`. Anything else goes to `no_offer`.

| File | What it is |
| --- | --- |
| `case-offer-gate.workflow.json` | The workflow, with the agent for `act_on_yes` written inline. |
| `case-offer-gate.byref.workflow.json` | The same workflow, naming the agent by id. |
| `decision-recorder.agent.json` | That agent. It uses the echo model, so its output shows what reached the step. |
| `inputs/offer-event.json`, `inputs/no-offer-event.json` | Two invented call results: one with an offer, one without. |
| `goal3-run.sh`, `goal3b-run.sh` | Run the whole test and write a log. They use `../restart/lib.sh`. |

## What you need

Omega 1.17.2 on your `PATH` (`npm install @future-agi/omega@1.17.2`), plus `bash`, `curl`, `python3` and `lsof`. No key and no model: every step uses the echo model.

## Run it

```bash
cd case/approval
omega workflow validate case-offer-gate.workflow.json     # Validation: ready, 0 error(s)

# by hand, with no server
omega workflow run case-offer-gate.workflow.json --input-json "$(cat inputs/offer-event.json)" --run-store g3/wf.sqlite   # Status: waiting
omega workflow approvals --run-store g3/wf.sqlite                                                                        # lists the run id
omega workflow approve <run id> --approval offer-decision --reason "Mira Vance said yes by phone" --run-store g3/wf.sqlite   # Status: succeeded
# to reject: add --reject --reason "..."

# the whole test, about 1 minute
rm -rf g3 && bash goal3-run.sh && bash goal3b-run.sh
```

The scripts start `omega serve` on 127.0.0.1:18952, stop it again, and write `run-logs/goal3-approval.md`. `g3/` and `run-logs/` are not committed.

## What you should see

In `run-logs/goal3-approval.md`:

- the event with no offer finishes at once, `0 pending on the server`
- the offer leaves the run at `waiting_approval`, `1 pending on the server`
- the approval is still pending after the server is killed and started again
- `Decided approval:v1:...: approve`, then `Approved by operator key`
- the same decision a second time: `Already decided ... nothing changed`; the opposite decision: `APPROVAL_ALREADY_DECIDED ... (HTTP 409)`
- the second offer: `Denied by operator key: Mira Vance wants the claim paid in full`
- with no server: `Status: waiting`, then `Status: succeeded` and `Continuations: 1`

The log of the first run is [docs/test-logs/goal3-approval.md](../../docs/test-logs/goal3-approval.md).

## Limits

- `omega approvals list|get|decide` needs a running server (`--server` and `--token-file`). With no server, use `omega workflow approvals` and `omega workflow approve`.
- An approval belongs to a workflow. A plain `omega run --durable` agent run has none.
- `omega workflow approve` continues the run in the approver's own process, with the echo provider. For the by-id workflow, pass `--spec decision-recorder.agent.json` again on approve. Without it the run fails with `references unknown agent: decision-recorder` and the approval is used up.
- A rejection needs `--reason`.
- `omega runs get` on a server needs the full run id. The 8-character id from `omega runs list` gets HTTP 404.
- The "second terminal" in the scripts is a separate shell process, not a second window.
- Nothing here acts on the decision. `act_on_yes` only echoes its input.
