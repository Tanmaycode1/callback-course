# case/planner: the case agent plans the next call

An Omega agent spec that reads the refusal letter, the patient's side of the claim file and the notes from an earlier call, and writes a short plan for the next phone call. Everything in `inputs/` is invented: Brindlemere Health, Mira Vance and the claim do not exist.

| File | What it is |
| --- | --- |
| `case-planner.agent.json` | The planner's spec (instructions, model `claude-code`, no tools). |
| `build-input.sh` | Prints the three inputs as one text, with a heading before each. |
| `inputs/refusal-letter.txt` | The invented refusal letter. |
| `inputs/claim-001.patient-side.json` | The claim file without `rep_notes`. That key is the insurer rep's private script, so the planner does not get it. |
| `inputs/earlier-call-notes.txt` | Notes from an earlier call. |
| `out/call-plan.txt` | The plan a real model wrote on 31 Dec 2026. |

## What you need

Omega 1.17.2: `npm install @future-agi/omega@1.17.2`, then put `node_modules/.bin` on your `PATH` so that `omega` runs. (`npm install` in `case/` installs the same package.)

## Run it

```bash
cd case/planner
omega validate --spec case-planner.agent.json      # prints: AgentSpec valid: case-planner.agent.json
./build-input.sh                                   # prints the input: 89 lines, three "=== ... ===" headings
omega run --spec case-planner.agent.json --backend claude-code --input "$(./build-input.sh)"
```

The last command calls a real model through your local Claude Code login. It takes about 10 seconds. Add `> out/call-plan.txt` to save the plan; that overwrites the sample.

## What you should see

A plain-text plan with four headings, in this order: `GOAL OF THIS CALL`, `FACTS TO USE`, `WHAT TO ASK FOR`, `LIMITS`. Under `LIMITS` it says the caller may not accept, agree to or decline any offer for Mira Vance. The wording changes from run to run. The full log of the first run is [docs/test-logs/goal1-plan.md](../../docs/test-logs/goal1-plan.md).

## Limits

- `omega run` takes `--backend claude-code`. It does not take `--provider`, `--base-url` or `--api-key-env`.
- The plan was produced once. It was not fed into a call or into a second planning round.
- `claude-code` needs a Claude Code login on your machine. Without one, the first two commands still work.
