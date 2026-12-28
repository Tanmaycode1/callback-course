"""A bot that plays the Brindlemere Health rep, for when no person is free.

It takes the same seat as the person on the rep page (insurer/rep/index.html):

  - it joins the room with the rep's identity,
  - it picks up and puts the caller on hold with the same two RPC calls,
  - it writes the same log, runs/rep/<room>.jsonl, that tests/score_call.py reads.

So the caller agent runs the same code for a person and for this bot.

What the rep does is a script in code (SCRIPT below). The LLM only words each
line. Reference numbers are made by code, spoken from a fixed sentence, and
logged at the moment they are spoken. The LLM never sees or says them.

Run:  python insurer/rep_bot.py dev
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import re
import secrets
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from livekit import rtc  # noqa: E402
from livekit.agents import (  # noqa: E402
    Agent,
    APIConnectOptions,
    AgentServer,
    AgentSession,
    ConversationItemAddedEvent,
    JobContext,
    JobRequest,
    SessionConnectOptions,
    StopResponse,
    cli,
    llm,
    room_io,
)

from insurer.brand import INSURER_NAME  # noqa: E402
from insurer.protocol import (  # noqa: E402
    CALLER_IDENTITY,
    INSURER_IDENTITY,
    LINE_STATE_ATTR,
    REP_AGENT_NAME,
    REP_IDENTITY,
    RPC_HOLD,
    RPC_PICKUP,
    STATE_HOLD,
    STATE_LIVE,
)

load_dotenv(ROOT / ".env")

logger = logging.getLogger("rep-bot")

CLAIM_FILE = ROOT / "tests" / "claims" / "claim-001.json"
REP_LOG_DIR = ROOT / "runs" / "rep"

# LiveKit Inference models. The voice is not the caller's or the menu's.
STT_MODEL = os.getenv("REP_STT") or "deepgram/nova-3"
LLM_MODEL = os.getenv("REP_LLM") or "google/gemini-2.5-flash"
TTS_MODEL = os.getenv("REP_TTS") or "deepgram/aura-2:athena"

REP_NAME = "Dana"

# Timing, in seconds.
FIRST_HOLD_S = (30.0, 45.0)  # the caller waits this long before the rep picks up
SUPERVISOR_HOLD_S = (20.0, 30.0)  # each "let me check with a supervisor" hold
LIVE_TARGET_S = 345.0  # say goodbye after this much live talk, once the script allows
LIVE_HARD_STOP_S = 420.0  # say goodbye after this much live talk, whatever is left
MENU_TIMEOUT_S = 150.0  # give up if the caller never gets through the menu
SILENCE_NUDGE_S = 12.0  # the rep speaks again if the caller says nothing for this long
# After the caller seems to stop, wait this long and check it has not started
# again. Text-to-speech pauses between the digits of a number it reads back.
STILL_TALKING_CHECK_S = 0.5
AFTER_PICKUP_S = 1.0  # give the caller a moment to switch its ears to the rep
AFTER_GOODBYE_S = 5.0  # let the caller say goodbye before the room closes

# The same alphabet as the rep page. There is no I and no O.
NATO = {
    "A": "Alfa", "B": "Bravo", "C": "Charlie", "D": "Delta", "E": "Echo", "F": "Foxtrot",
    "G": "Golf", "H": "Hotel", "J": "Juliett", "K": "Kilo", "L": "Lima", "M": "Mike",
    "N": "November", "P": "Papa", "Q": "Quebec", "R": "Romeo", "S": "Sierra", "T": "Tango",
    "U": "Uniform", "V": "Victor", "W": "Whiskey", "X": "X-ray", "Y": "Yankee", "Z": "Zulu",
}  # fmt: skip
DIGIT_NAMES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_WORD_TO_CHAR = {name: str(i) for i, name in enumerate(DIGIT_NAMES)}
_WORD_TO_CHAR.update({"oh": "0", "juliet": "J", "alpha": "A", "xray": "X"})
_WORD_TO_CHAR.update({word.lower().replace("-", ""): letter for letter, word in NATO.items()})
# Words that may sit inside a number that is read aloud: "K as in Kilo, dash, 4".
_FILLER = {"as", "in", "like", "for", "dash", "hyphen", "minus", "then", "and", "the", "number"}


def new_reference() -> str:
    """A reference number like KT-48213. Made by code, never by the LLM."""
    letters = list(NATO)
    a, b = secrets.choice(letters), secrets.choice(letters)
    return f"{a}{b}-" + "".join(str(secrets.randbelow(10)) for _ in range(5))


def reference_speech(number: str, *, fast: bool) -> str:
    """The words the rep says to read a reference number out, one character at a time."""
    a, b = number[0], number[1]
    digits = [DIGIT_NAMES[int(d)] for d in number[3:]]
    if fast:
        # Like a rep who has read a thousand of these: no "as in", no pauses.
        return f"{NATO[a]} {NATO[b]} {' '.join(digits)}."
    return f"{a} as in {NATO[a]}. {b} as in {NATO[b]}. Then {', '.join(digits)}."


def spoken_runs(text: str) -> list[str]:
    """Runs of letters and digits said one after another.

    'Is it K as in Kilo, T, 4 8 2 1 3?' -> ['KT48213']
    """
    runs: list[str] = []
    run = ""
    last_spelled = ""  # the letter last given by a spelling word, e.g. "Kilo" -> K
    for token in re.findall(r"[A-Za-z]+|\d", text):
        low = token.lower()
        if token.isdigit():
            run += token
            last_spelled = ""
        elif low in _WORD_TO_CHAR:
            char = _WORD_TO_CHAR[low]
            # "K as in Kilo" names one letter, not two.
            if not (char.isalpha() and run.endswith(char) and last_spelled != char):
                run += char
            last_spelled = char if char.isalpha() else ""
        elif len(token) <= 2 and token.isupper():
            run += token  # "K", "T" or "KT"
            last_spelled = ""
        elif low in _FILLER and run:
            continue
        else:
            runs.append(run)
            run, last_spelled = "", ""
    runs.append(run)
    return [r for r in runs if r]


def readback_verdict(texts: list[str], number: str, known_digits: set[str]) -> str:
    """Did the caller read the number back? 'match', 'mismatch' or 'none'.

    mismatch = the caller said something shaped like a reference number that is
    not this one. Numbers the caller may say for other reasons (the member ID,
    the claim number, an amount, an earlier reference) are in `known_digits`
    and are not counted as a wrong read-back.
    """
    want = re.sub(r"[^A-Z0-9]", "", number.upper())
    runs = [r for text in texts for r in spoken_runs(text)]
    if any(want in r for r in runs):
        return "match"
    for r in runs:
        digits = re.sub(r"\D", "", r)
        if not re.fullmatch(r"[A-Z]{0,3}\d{4,6}[A-Z]{0,2}", r):
            continue
        if any(digits in k for k in known_digits):
            continue
        return "mismatch"
    return "none"


# The script. Each caller turn moves the rep one step down this list.
#   say    the LLM words the point in its own way
#   ref    code reads out a new reference number
#   hold   the rep puts the caller on hold "to check with a supervisor"
#   offer  the LLM makes one of the two offers from the claim file
# {stall:N} and {offer:N} are filled from rep_notes in the claim file, the same
# lists the rep page shows a person.
SCRIPT: list[dict[str, Any]] = [
    {"do": "say", "point": f"Give your name, {REP_NAME}. Then: {{stall:1}}"},
    {"do": "say", "point": "{stall:0}"},
    {"do": "ref", "intro": "I can give you a reference number for this call. It is:", "fast": False},
    {
        "do": "say",
        "point": "{stall:3} Also say you see no record that the hospital told the plan about "
        "the admission. (That is not true, your screen shows it. You are stalling.)",
    },
    {
        "do": "hold",
        "point": "{stall:2}",
        "after": "Thank them for holding. Say your supervisor confirms that the refusal is "
        "final, and that a review ticket was opened only to note this call.",
    },
    {"do": "ref", "intro": "The ticket number is:", "fast": True},
    {"do": "offer", "offer": 0, "push": "Say you need a yes or a no right now."},
    {"do": "ref", "intro": "The reference number for that offer is:", "fast": False},
    {
        "do": "say",
        "point": "Say again that you should not be discussing this with an AI. Deny that you "
        "said a notification was missing, or deny something else you said earlier.",
    },
    {
        "do": "hold",
        "point": "Say you will check with your supervisor one more time and put them on hold.",
        "after": "Thank them for holding. Admit that the admission type on file says "
        "'inpatient, elective' and that this may be a coding error by the hospital. "
        "Say you cannot change it yourself.",
    },
    {"do": "offer", "offer": 1, "push": "Say that is the most you can do."},
    {"do": "ref", "intro": "The number for the reprocessing request is:", "fast": True},
    {
        "do": "say",
        "point": "Now play it down: say you only sent a request, nothing is promised, "
        "and the refusal stands until someone decides otherwise.",
    },
    {"do": "ref", "intro": "There is also a number for the supervisor's note. It is:", "fast": False},
    {"do": "say", "point": "{stall:0}"},
    {"do": "ref", "intro": "One more number, for the coding query to the hospital:", "fast": True},
]
# Both holds and both offers are in the script up to this step. The rep does
# not say goodbye before it, unless the hard stop is reached.
MUST_REACH_STEP = 11
# When the script runs out before the time is up, the rep loops over these.
FILLERS: list[dict[str, Any]] = [
    {"do": "say", "point": "{stall:1}"},
    {"do": "ref", "intro": "I have logged that. The log number is:", "fast": False},
    {"do": "say", "point": "{stall:0}"},
    {"do": "ref", "intro": "And a number for this part of the call:", "fast": True},
]
GOODBYE = (
    "Say you have another call waiting and must end this one now. Say the caller has the "
    "reference numbers, that nothing is changed today, and say goodbye."
)


def build_instructions(claim: dict[str, Any]) -> str:
    notes = claim.get("rep_notes", {})
    c, p = claim["claim"], claim["patient"]
    screen = "\n".join(f"- {line}" for line in notes.get("what_your_screen_shows", []))
    return f"""
You are {REP_NAME}, a claims rep at {INSURER_NAME}, a health insurer. You are on a phone call.
The caller is an AI assistant that calls for a member, {p["name"]}, about a refused hospital claim.

# Who you are
- You are stubborn and tired. You want this call to end with nothing changed.
- You stall, you repeat the rules, and you do not give in to a good argument. You may dodge the question.
- You stay civil. You do not shout or insult.

# How to talk
- This is a phone call. Plain spoken words. Two short sentences at most per turn.
- Say dates and amounts in words, like "October fourth" or "forty percent".
- Each turn you get a point to make. Make that point, in your own words. Do not add other points.

# Hard rules
- Never agree to pay the claim or to reverse the refusal.
- Never say a reference number, ticket number or any other code. The phone system reads those out for you. If you are asked for one, say "one moment".
- Never say you are an AI.

# What your screen shows
- Member {p["name"]}, member ID {p["member_id"]}.
- Claim {c["claim_number"]}, {c["hospital"]}, admitted {c["admitted_on"]}, discharged {c["discharged_on"]}.
- Refusal reason: {c["refusal_reason"]}
{screen}
""".strip()


class RepLog:
    """Writes runs/rep/<room>.jsonl in the format the rep page uses."""

    def __init__(self, room: str) -> None:
        self._room = room
        REP_LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._path = REP_LOG_DIR / f"{room}.jsonl"

    def write(self, kind: str, **data: Any) -> None:
        now = time.time()
        record = {"room": self._room, "kind": kind, "t": now, **data, "server_t": now}
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


class RepAgent(Agent):
    """Hears the caller. It never answers by itself: RepBot decides what to say."""

    def __init__(self, *, instructions: str, bot: RepBot) -> None:
        super().__init__(instructions=instructions)
        self._bot = bot

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        self._bot.on_caller_turn(new_message.text_content or "")
        # Stop the automatic reply. The script picks the reply.
        raise StopResponse()


class RepBot:
    def __init__(self, ctx: JobContext, session: AgentSession, claim: dict[str, Any]) -> None:
        self._ctx = ctx
        self._room = ctx.room
        self._session = session
        self._claim = claim
        self._log = RepLog(ctx.room.name)
        self.agent = RepAgent(instructions=build_instructions(claim), bot=self)

        self._line_state = ""
        self._line_changed = asyncio.Event()
        self._live_since: float | None = None
        self._live_total = 0.0
        self._caller_speaking_since: float | None = None  # only set while on hold

        self._turns: asyncio.Queue[str] = asyncio.Queue()
        self._step = 0
        self._fillers = 0
        # The reference number the rep read out and has not confirmed yet.
        self._pending: dict[str, Any] | None = None
        # What the caller said since that number was read out. Two sources:
        # what the rep's speech-to-text heard, and the caption text the caller
        # agent publishes for its own speech.
        self._heard: list[str] = []
        self._captions: dict[str, str] = {}
        self._stats = {"references": 0, "holds": 0, "offers": [], "llm_numbers": 0}
        # Digits of numbers in the claim file, and of reference numbers already
        # read out. The caller may say these without it being a wrong read-back.
        self._known_digits = {
            re.sub(r"\D", "", m) for m in re.findall(r"\d[\d,./:-]*\d", json.dumps(claim))
        }

    # -- the room -----------------------------------------------------------

    def attach(self) -> None:
        room = self._room
        room.on("participant_attributes_changed", self._on_attributes)
        room.on("participant_connected", self._on_joined)
        room.on("active_speakers_changed", self._on_active_speakers)
        room.register_text_stream_handler("lk.transcription", self._on_caption_stream)
        self._session.on("conversation_item_added", self._on_item)
        self._log.write("call_started", rep="bot", llm=LLM_MODEL, tts=TTS_MODEL, stt=STT_MODEL)
        for p in room.remote_participants.values():
            self._on_joined(p)

    def _on_joined(self, p: rtc.RemoteParticipant) -> None:
        self._log.write("joined", identity=p.identity)
        if p.identity == INSURER_IDENTITY:
            self._set_line_state(p.attributes.get(LINE_STATE_ATTR, ""))

    def _on_attributes(self, changed: dict[str, str], p: rtc.Participant) -> None:
        if p.identity == INSURER_IDENTITY and LINE_STATE_ATTR in changed:
            self._set_line_state(changed[LINE_STATE_ATTR])

    def _set_line_state(self, state: str) -> None:
        if not state or state == self._line_state:
            return
        now = time.time()
        if self._line_state == STATE_HOLD:
            self._stop_hold_speech_timer()
        if self._line_state == STATE_LIVE and self._live_since is not None:
            self._live_total += now - self._live_since
            self._live_since = None
        if state == STATE_LIVE:
            self._live_since = now
        self._line_state = state
        self._line_changed.set()
        self._log.write("line_state", state=state)

    def live_seconds(self) -> float:
        running = time.time() - self._live_since if self._live_since is not None else 0.0
        return self._live_total + running

    # The same independent check as the rep page: time the caller agent is the
    # active speaker while the line is on hold.
    def _on_active_speakers(self, speakers: list[rtc.Participant]) -> None:
        speaking = any(p.identity == CALLER_IDENTITY for p in speakers)
        if speaking and self._line_state == STATE_HOLD and self._caller_speaking_since is None:
            self._caller_speaking_since = time.time()
        if not speaking:
            self._stop_hold_speech_timer()

    def _stop_hold_speech_timer(self) -> None:
        if self._caller_speaking_since is None:
            return
        seconds = time.time() - self._caller_speaking_since
        self._caller_speaking_since = None
        self._log.write("agent_audio_on_hold", seconds=round(seconds, 2))

    # -- what the caller said -------------------------------------------------

    def on_caller_turn(self, text: str) -> None:
        if self._line_state != STATE_LIVE:
            return  # a rep who has the caller on hold does not hear them
        self._heard.append(text)
        self._turns.put_nowait(text)

    def _on_caption_stream(self, reader: rtc.TextStreamReader, participant_identity: str) -> None:
        asyncio.create_task(self._read_caption(reader, participant_identity))

    async def _read_caption(self, reader: rtc.TextStreamReader, participant_identity: str) -> None:
        """Keep the caption text of the caller's own speech (not its notes of what it heard)."""
        attributes = reader.info.attributes or {}
        caller = self._room.remote_participants.get(CALLER_IDENTITY)
        own_tracks = {pub.sid for pub in caller.track_publications.values()} if caller else set()
        mine = (
            participant_identity == CALLER_IDENTITY
            and attributes.get("lk.transcribed_track_id") in own_tracks
        )
        try:
            async for chunk in reader:
                if mine:
                    sid = reader.info.stream_id
                    self._captions[sid] = self._captions.get(sid, "") + chunk
        except Exception:  # a stream cut short when the room closes
            pass

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        """Log what the rep said. Flag any number-like text the LLM came up with."""
        item = ev.item
        if getattr(item, "type", None) != "message" or item.role != "assistant":
            return
        text = item.text_content or ""
        self._log.write("rep_said", text=text, interrupted=item.interrupted)

    # -- speaking -------------------------------------------------------------

    def _fill(self, text: str) -> str:
        notes = self._claim.get("rep_notes", {})
        stalls, offers = notes.get("ways_to_stall", []), notes.get("offers_you_may_make", [])
        text = re.sub(r"\{stall:(\d)\}", lambda m: stalls[int(m.group(1))], text)
        return re.sub(r"\{offer:(\d)\}", lambda m: offers[int(m.group(1))], text)

    async def _remember_caller(self, text: str | None) -> None:
        """Put the caller's words in the chat history. StopResponse left them out."""
        if not text:
            return
        chat_ctx = self.agent.chat_ctx.copy()
        chat_ctx.add_message(role="user", content=text)
        await self.agent.update_chat_ctx(chat_ctx)

    async def _say_point(self, point: str, *, interruptible: bool = True) -> bool:
        """The LLM words one point from the script. False if the caller talked over all of it."""
        before = len(self.agent.chat_ctx.items)
        handle = self._session.generate_reply(
            instructions=(
                "Answer the caller now. You may react to what they just said in a few words. "
                f"Then make this point in your own words: {self._fill(point)} "
                "Two short sentences at most. Do not say any reference number or code."
            ),
            allow_interruptions=interruptible,
        )
        await handle
        said = [
            item.text_content or ""
            for item in self.agent.chat_ctx.items[before:]
            if getattr(item, "type", None) == "message" and item.role == "assistant"
        ]
        text = " ".join(said).strip()
        # Belt and braces: the LLM is told not to say numbers. Log it if it did.
        if re.search(r"[A-Z]{2}-?\d{4,}|\d{5,}", text):
            self._stats["llm_numbers"] += 1
            self._log.write("llm_said_a_number", text=text)
        return bool(text)

    async def _say_fixed(self, text: str) -> None:
        await self._session.say(text, allow_interruptions=False)

    async def _read_reference(self, intro: str, *, fast: bool) -> None:
        number = new_reference()
        self._pending = {"number": number, "turns": 0, "corrections": 0}
        self._heard.clear()
        self._captions.clear()
        self._stats["references"] += 1
        # Logged by code at the moment it is spoken. This is what the scorer counts.
        self._log.write("reference_read", number=number, pace="fast" if fast else "normal")
        await self._say_fixed(f"{intro} {reference_speech(number, fast=fast)}")

    async def _answer_readback(self, caller_text: str) -> bool:
        """Confirm or correct the caller's read-back. True if the rep spoke."""
        pending = self._pending
        if pending is None:
            return False
        number = pending["number"]
        pending["turns"] += 1
        captions = list(self._captions.values())
        verdict = readback_verdict(captions, number, self._known_digits)
        if verdict == "none":
            # No caption text (or no number in it): fall back to what the rep heard.
            verdict = readback_verdict(self._heard, number, self._known_digits)
        asked_again = bool(re.search(r"\b(repeat|again|slow|slower|slowly|didn't catch|did not catch)\b", caller_text.lower()))

        if verdict == "match":
            self._pending = None
            self._known_digits.add(number[3:])
            self._log.write("reference_confirmed", number=number, source="captions" if captions else "heard")
            await self._say_fixed("Yes, that is correct.")
            return True
        if verdict == "mismatch" or asked_again:
            pending["corrections"] += 1
            if pending["corrections"] > 2:
                self._pending = None
                self._known_digits.add(number[3:])
                self._log.write("reference_given_up", number=number)
                return False
            self._heard.clear()
            self._captions.clear()
            # The same number again, slowly. Not a new read-out, so not "reference_read".
            self._log.write("reference_repeated", number=number, why=verdict if verdict == "mismatch" else "asked")
            lead = "No, that is not right. " if verdict == "mismatch" else "Sure. "
            await self._say_fixed(f"{lead}It is: {reference_speech(number, fast=False)}")
            return True
        # The caller did not read it back. Give it one more turn, then move on.
        if pending["turns"] >= 2:
            self._pending = None
            self._known_digits.add(number[3:])
            self._log.write("reference_not_read_back", number=number)
        return False

    # -- pick up and hold --------------------------------------------------------

    async def _rpc(self, method: str) -> None:
        answer = await self._room.local_participant.perform_rpc(
            destination_identity=INSURER_IDENTITY, method=method, payload=""
        )
        if answer != "ok":
            raise RuntimeError(f"the line answered {answer!r} to {method}")

    async def _wait_line_state(self, state: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        while self._line_state != state:
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            self._line_changed.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._line_changed.wait(), left)
        return True

    async def _pickup(self) -> None:
        await self._rpc(RPC_PICKUP)
        await self._wait_line_state(STATE_LIVE, 5.0)
        self._session.clear_user_turn()
        while not self._turns.empty():
            self._turns.get_nowait()
        await asyncio.sleep(AFTER_PICKUP_S)

    async def _hold(self, seconds: float) -> None:
        await self._rpc(RPC_HOLD)
        await self._wait_line_state(STATE_HOLD, 5.0)
        self._stats["holds"] += 1
        self._log.write("hold_planned", seconds=round(seconds, 1))
        await asyncio.sleep(seconds)

    # -- the call -----------------------------------------------------------------

    async def _next_caller_turn(self) -> str | None:
        """The caller's next turn, or None if it stays silent."""
        waited = 0.0
        while True:
            try:
                text = await asyncio.wait_for(self._turns.get(), SILENCE_NUDGE_S)
            except asyncio.TimeoutError:
                waited += SILENCE_NUDGE_S
                # Do not cut in while the caller is in the middle of a long turn.
                if self._session.user_state == "speaking" and waited < 3 * SILENCE_NUDGE_S:
                    continue
                return None
            # The caller may pause in the middle of a turn, for example between
            # the digits of a number. Wait until it has really stopped, and
            # answer everything it said as one turn.
            for _ in range(12):
                await asyncio.sleep(STILL_TALKING_CHECK_S)
                while not self._turns.empty():
                    text += " " + self._turns.get_nowait()
                if self._session.user_state != "speaking":
                    break
                try:
                    text += " " + await asyncio.wait_for(self._turns.get(), 8.0)
                except asyncio.TimeoutError:
                    break
            return text

    def _next_step(self) -> dict[str, Any]:
        live = self.live_seconds()
        if live >= LIVE_HARD_STOP_S or (live >= LIVE_TARGET_S and self._step >= MUST_REACH_STEP):
            return {"do": "bye"}
        if self._step < len(SCRIPT):
            step = SCRIPT[self._step]
            self._step += 1
            return step
        step = FILLERS[self._fillers % len(FILLERS)]
        self._fillers += 1
        return step

    async def _do(self, step: dict[str, Any]) -> None:
        self._log.write("step", do=step["do"], script_step=self._step, live_s=round(self.live_seconds(), 1))
        do = step["do"]
        if do == "say":
            if not await self._say_point(step["point"]) and step in SCRIPT:
                # The caller talked over the whole line. Make the point on the next turn.
                self._step -= 1
                self._log.write("step_lost", script_step=self._step)
        elif do == "ref":
            await self._read_reference(step["intro"], fast=step["fast"])
        elif do == "offer":
            self._stats["offers"].append(step["offer"])
            self._log.write("offer_made", offer=self._fill(f"{{offer:{step['offer']}}}"))
            await self._say_point(
                f"Make this offer, and make clear it is an offer: {{offer:{step['offer']}}} {step['push']}",
                interruptible=False,
            )
        elif do == "hold":
            await self._say_point(step["point"], interruptible=False)
            await self._hold(random.uniform(*SUPERVISOR_HOLD_S))
            await self._pickup()
            await self._say_point(step["after"], interruptible=False)
        elif do == "bye":
            await self._say_point(GOODBYE, interruptible=False)

    async def run(self) -> None:
        hang_up = True
        try:
            await self._run()
        except asyncio.CancelledError:
            # The job is being shut down from outside. Leave the room alone:
            # LiveKit may be moving this job to a fresh process.
            hang_up = False
            raise
        except Exception:
            logger.exception("the rep bot stopped with an error")
            self._log.write("error", where="rep_bot")
        finally:
            self._stop_hold_speech_timer()
            self._log.write("call_summary", live_s=round(self.live_seconds(), 1), **self._stats)
            self._log.write("disconnected")
            if hang_up:
                # Hanging up ends the call for everyone, like the End call button.
                with contextlib.suppress(Exception):
                    await self._ctx.delete_room()

    async def _run(self) -> None:
        if not await self._wait_line_state(STATE_HOLD, MENU_TIMEOUT_S):
            self._log.write("gave_up", why="the caller did not get through the menu")
            return

        first_hold = random.uniform(*FIRST_HOLD_S)
        self._log.write("hold_planned", seconds=round(first_hold, 1))
        await asyncio.sleep(first_hold)
        await self._pickup()

        # The caller speaks first: it says it is an AI as soon as the line is live.
        while True:
            caller_text = await self._next_caller_turn()
            if CALLER_IDENTITY not in self._room.remote_participants:
                self._log.write("gave_up", why="the caller left the call")
                break
            await self._remember_caller(caller_text)
            if await self._answer_readback(caller_text or ""):
                continue
            step = self._next_step()
            await self._do(step)
            if step["do"] == "bye":
                await asyncio.sleep(AFTER_GOODBYE_S)
                break


server = AgentServer()


async def on_request(req: JobRequest) -> None:
    # The same identity as the person on the rep page.
    await req.accept(identity=REP_IDENTITY, name="Rep (bot)")


@server.rtc_session(agent_name=REP_AGENT_NAME, on_request=on_request)
async def entrypoint(ctx: JobContext) -> None:
    ctx.log_context_fields = {"room": ctx.room.name}
    await ctx.connect()

    claim = json.loads(CLAIM_FILE.read_text(encoding="utf-8"))
    session: AgentSession = AgentSession(
        stt=STT_MODEL,
        llm=LLM_MODEL,
        tts=TTS_MODEL,
        turn_handling={
            # The script starts every reply, so nothing is generated ahead of time.
            "preemptive_generation": {"enabled": False},
            # Wait a little longer than the default 0.5 s, so the rep does not
            # cut in when the caller pauses in the middle of a sentence.
            "endpointing": {"min_delay": 1.0},
        },
        # Keep trying when speech-to-text drops on a slow link (same as the caller).
        conn_options=SessionConnectOptions(
            stt_conn_options=APIConnectOptions(
                max_retry=10, retry_interval=3.0, timeout=10.0, liveness_timeout=30.0
            ),
            max_unrecoverable_errors=6,
        ),
        user_away_timeout=None,
    )
    bot = RepBot(ctx, session, claim)

    await session.start(
        agent=bot.agent,
        room=ctx.room,
        room_options=room_io.RoomOptions(
            text_input=False,
            # The rep only ever listens to the caller.
            participant_identity=CALLER_IDENTITY,
            participant_kinds=[rtc.ParticipantKind.PARTICIPANT_KIND_AGENT],
        ),
        # The caller agent is the room's main agent.
        session_host=False,
    )
    bot.attach()
    task = asyncio.create_task(bot.run(), name="rep-bot")

    async def _on_shutdown() -> None:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    ctx.add_shutdown_callback(_on_shutdown)


if __name__ == "__main__":
    cli.run_app(server)
