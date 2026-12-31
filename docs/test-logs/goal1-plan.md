# Goal 1: case agent that plans the call

Real commands and real output, in order, run in `~/callback-omega/part2b` on macOS, with `../node_modules/.bin` on PATH and `OMEGA_TELEMETRY=0 OMEGA_FI_TRACING=off` exported (`lib.sh`). `[exit N]` lines are added by the logging wrapper.

Setup before logging: `OMEGA_OFFLINE=1 omega init case-agent --model echo`, then `case-planner.agent.json` was made from `case-agent/omega.agent.json` by changing `id`, `name`, `description`, `instructions` and `model` (`claude-code`). The input files in `inputs/` are invented: `refusal-letter.txt` (Brindlemere Health to Mira Vance), `earlier-call-notes.txt`, and `claim-001.patient-side.json`, which is the course claim file with the `rep_notes` key removed (that key is the insurer rep's private script, which the patient side would not have).

```console
$ omega --version
1.17.2
[exit 0]
```

```console
$ omega validate --spec case-planner.agent.json
AgentSpec valid: case-planner.agent.json
[exit 0]
```

```console
$ python3 -c "import json;s=json.load(open(\"case-planner.agent.json\"));print(\"model:\",s[\"model\"]);print(\"tools:\",s[\"tools\"]);print(\"instructions:\",s[\"instructions\"])"
model: claude-code
tools: []
instructions: You are the case agent in a training course. Everything in the input is invented (fictional insurer Brindlemere Health, fictional patient Mira Vance). The input has three parts: REFUSAL LETTER, CLAIM FILE (JSON) and NOTES FROM EARLIER CALL. Write a short plan for the NEXT phone call that a separate voice agent will make. Use only facts found in the input; do not invent names, dates, amounts or reference numbers. Output plain text, at most 220 words, with exactly these four headings in this order: GOAL OF THIS CALL, FACTS TO USE, WHAT TO ASK FOR, LIMITS. Under LIMITS state plainly that the caller may not accept, agree to or decline any offer or settlement on the patient's behalf: it must write the offer down, say it will be passed to Mira Vance, and stop there. Do not use tools. Do not ask questions back. Output only the plan.
[exit 0]
```

```console
$ cat build-input.sh
#!/bin/sh
# Prints the case planner's input: letter + claim file (patient side) + notes from the earlier call.
d=~/callback-omega/part2b/inputs
printf '=== REFUSAL LETTER ===\n'; cat "$d/refusal-letter.txt"
printf '\n=== CLAIM FILE (JSON) ===\n'; cat "$d/claim-001.patient-side.json"
printf '\n\n=== NOTES FROM EARLIER CALL ===\n'; cat "$d/earlier-call-notes.txt"
[exit 0]
```

```console
$ ./build-input.sh | wc -c
    4368
[exit 0]
```

## Run with the real model backend (claude-code: the local Claude Code login, no API key)

```console
$ date -u +%FT%TZ; omega run --spec case-planner.agent.json --backend claude-code --input "$(./build-input.sh)" > out/call-plan.txt 2> out/call-plan.stderr.txt; echo "omega exit: $?"; date -u +%FT%TZ
2026-12-31T06:37:41Z
omega exit: 0
2026-12-31T06:37:50Z
[exit 0]
```

```console
$ cat out/call-plan.stderr.txt
omega run: Stored skills: none loaded. this directory runs reduced (or its trust log does not verify), so no stored skill, runbook or project skill file is loaded. Skill files: 1 loaded for load_skill (demo-video); not loaded: product-demo (description must be 1-500 characters).
ran case-planner (case-planner.agent.json, model claude-code:claude-opus-5-5) · to run it in Studio and see each step: omega serve --token-file .omega/serve/token --create-token-file
[exit 0]
```

```console
$ cat out/call-plan.txt
GOAL OF THIS CALL
Get claim CLM-2026-118734 reprocessed as an emergency admission. Leave with a reprocessing reference number, a decision date and a named contact.

FACTS TO USE
- Mira Vance, member ID 40718263, DOB 1988-07-14, policy BH-PPO-5520917 (Harbor Plus PPO).
- Larkfield General Hospital, admitted 2026-10-03 through the emergency room with acute appendicitis. Surgery the same day, discharged 2026-10-05. Billed USD 18,450.00.
- Refusal dated 2026-11-12 under code PA-01 (no prior authorization), with the admission recorded as "inpatient, elective".
- Section 7.3, Emergency Care: emergency care needs no prior authorization if the plan is notified within 48 hours.
- The hospital's notification on 2026-10-04 is logged, as Dana confirmed on call 1 (reference BRM-CALL-77120).
- On call 1, Dana did not dispute Section 7.3 and said the claim could be "reprocessed as an emergency admission" in about 10 business days.

WHAT TO ASK FOR
1. Correct the admission type from elective to emergency.
2. Start reprocessing now, and give a reference number for it.
3. Give a decision date.
4. Give the name of the representative, and of any supervisor involved.
5. Confirm whether a written appeal is still needed. The deadline is 180 days from 2026-11-12.

LIMITS
The caller may not accept, agree to or decline any offer or settlement on Mira Vance's behalf, including the 40 percent goodwill payment. It must write any offer down exactly, say it will be passed to Mira Vance, and stop there. It must not agree to close the claim. It uses only the facts above and must not guess.
[exit 0]
```
