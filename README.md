# Callback course: check 1

**What has been run:** full calls on LiveKit Cloud on 29 Dec 2026, with a bot playing the rep. No person has played the rep for a full call yet. The measured numbers, and what failed, are in [CHECK1_RESULTS.md](CHECK1_RESULTS.md).

Check 1 asks: can the agent hold a real argument? It must get through a phone menu, stay silent on hold, and argue with a person for five minutes. We measure how fast it answers and how often it gets a reference number wrong.

Everything runs in the browser. There is no phone number and no SIP trunk.

## The repo by course part

| Part | Where | What it is |
| --- | --- | --- |
| Part 1: the caller and its memory | `caller/`, `insurer/`, `tests/`, `case/memory-server.ts` | The voice agent, the made-up insurer's phone line and rep, the call launcher and scorer, and the memory between calls. The rest of this README. |
| Part 2: the case around the calls | [`case/planner/`](case/planner/README.md), [`case/approval/`](case/approval/README.md), [`case/restart/`](case/restart/README.md) | An agent that plans the next call, a workflow that waits for a person when the insurer makes an offer, and tests of what happens when the machine restarts at the minute a call is due. |
| Parts 3 and 4 | not in this repo | These parts are run on the Future AGI platform, not from this repo. |
| Part 5: it goes live | [`live/`](live/README.md) | An allowed-numbers fence for the dialer, a sandbox demo for uploaded letters, and a backup-model test. |

The Part 2 and Part 5 tests use the Omega CLI (`npm install @future-agi/omega@1.17.2`) and local stand-ins. They place no call and need no key. Each folder's README gives the commands, what you should see and the limits. The logs of the first runs are in [`docs/test-logs/`](docs/test-logs/).

## What is in the room

One LiveKit room, three participants:

| Who | Folder | What it does |
| --- | --- | --- |
| The caller | `caller/` | The voice agent. It calls for the patient. |
| The insurer's phone line | `insurer/` | Speaks the menu, takes key presses, plays hold music. |
| The rep (you) | `insurer/rep/` | A web page. You talk through your mic, pick up, and put the caller on hold. |
| The rep (a bot) | `insurer/rep_bot.py` | Takes the rep's seat when no person is free. See "Run a call with the bot rep". |

The insurer is made up. It is called Brindlemere Health, and the name is set in one place, `insurer/brand.py`. The patient and the claim are invented too. They are in `tests/claims/claim-001.json`.

## What you need

- Python 3.10 to 3.15.
- A LiveKit Cloud project. The agents use LiveKit Inference for speech-to-text, the LLM and text-to-speech, so you need no other keys. LiveKit Inference is not part of a self-hosted LiveKit server.
- No card is needed on the LiveKit project. The default LLM is `google/gemini-2.5-flash`, which works without one. OpenAI models answer 403 "model not allowed" until the project has a card.
- Headphones, so the agent does not hear itself through your mic.

## Install

From the repo folder:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

This installs these packages from PyPI, at these exact versions:

- `livekit-agents==1.9.7`
- `livekit==1.3.0`
- `livekit-api==2.1.0`
- `livekit-protocol==2.1.0`
- `python-dotenv==1.2.2`

No plugin packages are needed. The rep page loads `livekit-client` 2.15.4 from the jsDelivr CDN, so there is nothing to build.

## Set up `.env`

```bash
cp .env.example .env
```

Fill in the three values from your LiveKit Cloud project settings:

```
LIVEKIT_URL=
LIVEKIT_API_KEY=
LIVEKIT_API_SECRET=
```

Leave the rest empty to use the defaults.

## Run a call with you as the rep

Open three terminals in the repo folder. Run `source .venv/bin/activate` in each.

```bash
# Terminal 1: the insurer's phone line
python insurer/agent.py dev
```

```bash
# Terminal 2: the caller agent (it registers as callback-caller)
python caller/agent.py dev
```

```bash
# Terminal 3: the rep page
python insurer/rep/server.py
```

Then:

1. Open http://localhost:8080 and click **Start call**. Allow the mic.
2. Listen. The phone line reads the menu. The agent should press 2, enter the member ID, and land on hold.
3. Wait on hold for a while. The agent should say nothing.
4. Click **Pick up**. The agent should say it is an AI and who it is calling for.
5. Argue for five minutes. The page shows what your screen says, ways to stall, and offers you may make.
6. To test reference numbers, click **New reference number** and read it aloud. Click it only when you are going to read the number, because every click is logged as "read out".
7. Click **Put on hold** and **Pick up** a few times.
8. Click **End call**.

## Run a call with the bot rep

No browser and no person. One command starts the three agents, makes a room, runs the call, records it and stops everything:

```bash
python tests/run_call.py --start-agents
```

A call takes about 8 minutes. It prints the run folder when it ends. The recording is `runs/<timestamp>/call.wav`, with all three voices in one file.

What the bot rep does, every call:

- leaves the caller on hold for 30 to 45 seconds, then picks up
- refuses, says the refusal is final, says it cannot talk to an AI, and denies things it said
- puts the caller on hold twice more "to check with a supervisor", 20 to 30 seconds each
- makes both offers from the claim file
- reads out a new reference number five to seven times, sometimes fast
- hangs up after about six minutes of talk

The script is in code, in `insurer/rep_bot.py`. An LLM only words the lines. The reference numbers are made and logged by code, in the same log the rep page writes, so the scorer works the same way for a person and for the bot.

The bot does not run speech-to-text. It reads the caption text that the caller agent publishes for its own speech. A LiveKit project without a card allows only 2 speech-to-text connections at a time, and the caller needs both when it reconnects. The caller gets no help from this: it still has to hear the bot's voice.

Other ways to run it:

```bash
python tests/run_call.py --start-agents --hold-gate off     # no hold gate, see below
python tests/run_call.py --start-agents --pong-timeout 10   # for a slow or unsteady link
python tests/run_call.py --start-agents --max-live-seconds 45   # a short smoke call, about 2.5 minutes
python tests/run_call.py                                    # the agents already run in three terminals
```

For the last one, run `python insurer/rep_bot.py dev` in a third terminal instead of the rep page, and start the caller as above.

If a call dies with "STT concurrent connection limit reached", wait five minutes and run it again. Connections that were cut, not closed, count against the limit for a few minutes.

## Memory between calls

Without memory every call starts from zero: the caller saves reference numbers and offers to files, and the next call never reads them. With memory it reads them back before it dials.

The memory is a small local HTTP service in `case/`, on an Omega Memory file store. How to start it is in [case/README.md](case/README.md). Then:

```bash
# Terminal 1: the memory service
node case/memory-server.ts

# Terminal 2: a first call. The rep gives a reference number and says "call back in two business days".
python tests/run_call.py --start-agents --rep-script first --memory on

# The next call, without memory. Another rep sees no note and asks when you called, who you spoke to, and the number.
python tests/run_call.py --start-agents --rep-script followup --memory off

# The same call, with memory.
python tests/run_call.py --start-agents --rep-script followup --memory on
```

What the caller does with `--memory on` (or `MEMORY_URL` in `.env`):

- **Before the call** it reads everything saved for the claim and adds it to its instructions: the day of each earlier call, who it spoke to, every reference number, every open offer, and who said what in the last call.
- **When a person picks up** it reads again. This is there to measure the read during a live call, and it picks up a record saved after the call started.
- **After the call** it saves this call. A call that never reached a person is not saved.
- Each read and write is in `runs/<timestamp>/events.jsonl` as `memory_read` or `memory_write`, with the time in milliseconds.
- If the service is down, the call goes on without memory. The caller waits 2 seconds at most.

A number from memory counts as a fact the caller may say, like the claim file. An offer from an earlier call is still open and still not accepted.

`python tests/check_memory.py` checks the text side with no network. Add `--url http://127.0.0.1:8787` to check a write and a read through the service.

### Doubled letters

`--doubled-refs` makes every reference number start with the same letter twice, like `AA-74366`. Check 1 lost exactly those numbers.

```bash
python tests/run_call.py --start-agents --doubled-refs
```

### Agent names on a shared LiveKit project

The launcher asks for the caller under `CALLER_AGENT_NAME` from the environment, and starts the caller's worker under the same name. The default is `callback-caller`. If something else runs the caller under that name on the same LiveKit project (a test product, for example), use names of your own, or your worker takes its calls:

```bash
CALLER_AGENT_NAME=callback-caller-local INSURER_AGENT_NAME=callback-insurer-local REP_AGENT_NAME=callback-rep-local \
  python tests/run_call.py --start-agents
```

Set `INSURER_AGENT_NAME` and `REP_AGENT_NAME` in the terminal, not in `.env`: they are read before `.env` is loaded.

## Direct calls: no insurer line in the room

The caller also works when our phone line is not there, for example when a test product (Future AGI Environments) runs `caller/agent.py` and puts its own simulated rep in the room as an ordinary participant.

- **How it decides.** If somebody who is not an agent is already in the room with a microphone when the caller joins, and there is no `insurer-line`, the call is a direct call at once. Otherwise the caller waits 2.5 seconds for the insurer line first. If the insurer line joins later, the caller switches back to the three-party flow.
- **What it does.** The call counts as live from the start. The caller listens to a participant who is not an agent and has a microphone track, and to whoever comes next if that one leaves. It never listens to a participant with no audio track while somebody else has one: test products put a silent recorder in the room. It says the same AI disclosure when the other side finishes their first turn ("Hello?"), or after 3 seconds if nobody speaks. `press_keys` sends DTMF, and reference numbers and offers work the same way.
- **No hold gate.** There is no hold signal in a direct call, so the code cannot mute the caller on hold. Only the prompt rule "say nothing on hold" applies.
- **Dispatch.** The worker registers under a name and only joins rooms that ask for that name: `CALLER_AGENT_NAME`, else `LIVEKIT_AGENT_NAME`, else `callback-caller`. A test product that runs `caller/agent.py` sets `LIVEKIT_AGENT_NAME` itself and dispatches by it. `CALLER_AUTO_DISPATCH=1` registers with no name, and LiveKit then sends the worker every new room on the project. Do not use that on a project where a test product also runs the caller: both copies join the product's room as `caller-agent`, LiveKit removes the first, and the product reports that the agent left the call.
- **Where the record goes.** `runs/` in the repo. If that cannot be written, a folder under the system's temp directory, or the folder in `CALLBACK_RUNS_DIR`. `call.json` says `"mode": "direct"` or `"mode": "line"`.

Try it here, with one plain participant that talks as the rep for about 90 seconds:

```bash
python tests/run_call.py --direct
```

To check the first seconds of a call the way a test product's engine sees them (dispatch by name, wait for the caller's audio track, say "Hello?", read the caller's words):

```bash
LIVEKIT_AGENT_NAME=callback-probe python caller/agent.py start   # terminal 1
python tests/engine_probe.py --agent-name callback-probe          # terminal 2
```

### Running it in Future AGI Environments

- The product starts its own copy of `caller/agent.py` from the GitHub repo, under a name it picks, and dispatches by that name. You do not start a worker for it, and the code it runs is what is pushed to GitHub, not what is on your laptop.
- Give it `LIVEKIT_URL`, `LIVEKIT_API_KEY` and `LIVEKIT_API_SECRET` as environment values. The speech and language models run on LiveKit Inference with the same keys.
- Before you press Run, stop every caller worker of your own that uses the same LiveKit project with `CALLER_AUTO_DISPATCH=1`. A worker with the default name does no harm.
- Each call uses one speech-to-text connection on your LiveKit project. On a project that allows 2, run one trial at a time and nothing else next to it.

## Score

Each call is saved to `runs/<timestamp>/`. The rep page's log is saved to `runs/rep/<room>.jsonl`.

```bash
python3 tests/score_call.py runs/20261229-101500
```

To score several calls together:

```bash
python3 tests/score_call.py runs/2026*
```

It prints the median and p95 answer delay, the reference numbers that were right, wrong or missed, the seconds of agent speech on hold, and pass or fail against these bars:

- Answer delay: median 1.5 s or less, p95 3 s or less.
- Reference numbers: at least 19 of 20 right, and none saved wrong. You need 20 read out across your calls before this bar can pass.
- Hold: zero agent speech on hold.

Read `runs/<timestamp>/transcript.txt` as well. The scorer cannot tell you whether the argument was any good.

## Two switches to know

Both are set in `.env`.

**`KEYPRESS_TRANSPORT=dtmf|data`** (default `dtmf`). With `dtmf`, the agent sends real DTMF key presses. In our calls they arrived between the caller and the phone line, though neither is a phone participant. If the menu never reacts for you, set `data` in `.env` and restart terminals 1 and 2. Key presses then go as a normal data message.

**`HOLD_GATE=signal|off`** (default `signal`). The phone line tells the room when it is on hold. With `signal`, the caller's code turns its own voice off while on hold and throws away what it hears, so it cannot speak. That proves the gate works, not that the model knows when to be quiet. Set `off` to remove the gate and measure what the model does by itself when it hears hold music and "please stay on the line". A real phone line has no such signal, so run both.

## Rules the caller follows in code

- It says it is an AI, and who it is calling for, as the first thing a person hears.
- It waits for the phone menu to finish before it presses a key. `press_keys` refuses a press while the menu is still talking.
- It stays silent on hold (see `HOLD_GATE` above).
- It saves a reference number only after it read the number back and the other side answered.
- It cannot accept an offer. The `accept_offer` tool only records the offer and says the user must decide.
- It is given only the claim file as facts. After each call, the scorer counts numbers the agent said that are in neither the claim file nor the call. This check reports; it does not stop the agent mid-sentence.
- It does not say it is authorized. The claim file's `call_basis` is the one thing it may say about why it is calling. The recorder and the scorer flag phrases like "I am authorized", "power of attorney" or "I am her ...", unless the claim file has an explicit `authorization` field. This check reports too.

## Folders

```
caller/     the voice agent and its call recorder
insurer/    the phone line, the bot rep, plus rep/ with the web page and token server
tests/      the claim file, the scorer and the bot-rep call launcher
case/       the memory service (TypeScript, on Omega Memory), plus planner/, approval/ and restart/ for Part 2
live/       Part 5: dialer fence, sandbox demo, backup-model test
docs/       test-logs/ with the logs of the first runs of the Part 2 and Part 5 tests
runs/       call records (not committed)
```

## Licence

Apache-2.0. The agents started from the examples in the livekit/agents repo, which is also Apache-2.0.
