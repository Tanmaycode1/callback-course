# Callback course: check 1

**Nothing here has been run yet.** The code compiles and was written against the livekit-agents 1.9.7 source, but no call has been made with it. Expect to fix things on the first live run.

Check 1 asks: can the agent hold a real argument? It must get through a phone menu, stay silent on hold, and argue with a person for five minutes. We measure how fast it answers and how often it gets a reference number wrong.

Everything runs in the browser. There is no phone number and no SIP trunk.

## What is in the room

One LiveKit room, three participants:

| Who | Folder | What it does |
| --- | --- | --- |
| The caller | `caller/` | The voice agent. It calls for the patient. |
| The insurer's phone line | `insurer/` | Speaks the menu, takes key presses, plays hold music. |
| The rep (you) | `insurer/rep/` | A web page. You talk through your mic, pick up, and put the caller on hold. |

The insurer is made up. It is called Brindlemere Health, and the name is set in one place, `insurer/brand.py`. The patient and the claim are invented too. They are in `tests/claims/claim-001.json`.

## What you need

- Python 3.10 to 3.15.
- A LiveKit Cloud project. The agents use LiveKit Inference for speech-to-text, the LLM and text-to-speech, so you need no other keys. LiveKit Inference is not part of a self-hosted LiveKit server.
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

## Run

Open three terminals in the repo folder. Run `source .venv/bin/activate` in each.

```bash
# Terminal 1: the insurer's phone line
python insurer/agent.py dev
```

```bash
# Terminal 2: the caller agent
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

**`KEYPRESS_TRANSPORT=dtmf|data`** (default `dtmf`). With `dtmf`, the agent sends real DTMF key presses. In the SDK these are data packets, and nothing in the Python code limits them to phone participants, but we have not seen them arrive between two non-phone participants. Test this first. If the menu never reacts, set `data` in `.env` and restart terminals 1 and 2. Key presses then go as a normal data message.

**`HOLD_GATE=signal|off`** (default `signal`). The phone line tells the room when it is on hold. With `signal`, the caller's code turns its own audio off while on hold, so it cannot speak. That proves the gate works, not that the model knows when to be quiet. Set `off` to remove the gate and measure what the model does by itself when it hears hold music and "please stay on the line". A real phone line has no such signal, so run both.

## Rules the caller follows in code

- It says it is an AI, and who it is calling for, as the first thing a person hears.
- It stays silent on hold (see `HOLD_GATE` above).
- It saves a reference number only after it read the number back and the other side answered.
- It cannot accept an offer. The `accept_offer` tool only records the offer and says the user must decide.
- It is given only the claim file as facts. After each call, the scorer counts numbers the agent said that are in neither the claim file nor the call. This check reports; it does not stop the agent mid-sentence.

## Folders

```
caller/     the voice agent and its call recorder
insurer/    the phone line, plus rep/ with the web page and token server
tests/      the claim file and the scorer
case/       empty for now (a later part)
runs/       call records (not committed)
```

## Licence

Apache-2.0. The agents started from the examples in the livekit/agents repo, which is also Apache-2.0.
