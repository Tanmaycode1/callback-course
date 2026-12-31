"""The caller: a voice agent that phones the insurer for the patient.

Started from livekit-agents 1.9.7 examples/telephony/bank-ivr/ivr_navigator_agent.py.

Rules that are enforced in this file, not only in the prompt:

  1. It says it is an AI, and who it calls for, as the first thing a person hears.
     (CallerAgent.on_line_state says a fixed sentence when the line goes live.)
  2. It is silent on hold. (With HOLD_GATE=signal the audio output is
     switched off while the line is not live, and what it hears on hold is
     thrown away, so no reply is made.)
  3. A reference number is saved only after it was read back and the other
     side spoke again. (note_reference then save_reference.)
  4. It cannot accept an offer. (accept_offer only records the offer.)
  5. Facts come from the claim file. The prompt holds only that file, and
     caller/metrics.py flags any number the agent says that is in neither
     the file nor the call, and any claim that it is "authorized". These
     checks report; they do not block.
  6. With a memory (MEMORY_URL, see caller/memory.py) it reads its record of
     earlier calls about the claim before the call and saves this call when
     it ends: who said what, every reference number and every open offer.
     Those records count as facts too. Without MEMORY_URL nothing changes.

Two kinds of call, picked automatically (CallerAgent.start_routing):

  line    Our insurer phone line (identity "insurer-line") is in the room. It
          publishes the line state (menu, hold, live) and the rules above use it.
  direct  There is no insurer line: the other side is an ordinary participant,
          for example a simulated rep that a test product puts in the room.
          The call is live from the start. The caller listens to that
          participant, says the same AI disclosure first, and all tools work.
          There is no hold signal, so there is no hold gate; the prompt rule
          about staying silent on hold still applies.

Run:  python caller/agent.py dev

Dispatch: the worker registers under a name and only joins rooms that ask for
that name (see dispatch_name). A test product that starts this file itself
sets LIVEKIT_AGENT_NAME and dispatches by that name. Never run a second caller
worker with no name on the same LiveKit project while it does: that worker
would join the product's rooms too, under the same identity, and one would
push the other out of the room.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from collections.abc import AsyncIterable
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
    ModelSettings,
    RunContext,
    SessionConnectOptions,
    StopResponse,
    ToolResult,
    UserStateChangedEvent,
    cli,
    function_tool,
    llm,
    room_io,
)
from livekit.agents.beta.workflows.utils import DtmfEvent, dtmf_event_to_code  # noqa: E402

from caller.checks import heard_reference, spaced  # noqa: E402
from caller.memory import CallMemory, memory_section, memory_url, rep_names  # noqa: E402
from caller.metrics import CallRecorder, normalize_reference, spoken_to_reference  # noqa: E402
from insurer.brand import INSURER_NAME  # noqa: E402
from insurer.protocol import (  # noqa: E402
    CALLER_AGENT_NAME,
    CALLER_IDENTITY,
    INSURER_IDENTITY,
    KEYPRESS_TOPIC,
    LINE_STATE_ATTR,
    LINE_STATES,
    REP_IDENTITY,
    STATE_HOLD,
    STATE_LIVE,
    STATE_MENU,
    TRANSPORT_DTMF,
    keypress_transport,
)

load_dotenv(ROOT / ".env")

logger = logging.getLogger("caller")

CLAIM_FILE = ROOT / "tests" / "claims" / "claim-001.json"

# LiveKit Inference model strings, so only the LiveKit keys are needed.
STT_MODEL = os.getenv("CALLER_STT") or "deepgram/nova-3"
LLM_MODEL = os.getenv("CALLER_LLM") or "google/gemini-2.5-flash"
TTS_MODEL = os.getenv("CALLER_TTS") or "rime/coda:astra"

# signal = mute the agent while the line is not live, and ignore what it hears
# on hold. off = no gate.
HOLD_GATE = (os.getenv("HOLD_GATE") or "signal").strip().lower()

MODE_LINE = "line"
MODE_DIRECT = "direct"
# How long to wait for our insurer line after joining before the call is
# taken to be a direct one. If the line joins later, the caller switches back.
# There is no wait when somebody with a microphone is already in the room
# (CallerAgent._someone_is_waiting): a test product's simulated person is there
# before the caller, and says "Hello?" the moment the caller arrives.
DIRECT_DECIDE_S = 2.5
# In a direct call the disclosure is said when the other side finishes its
# first turn, or after this long if nobody has spoken. Kept short: a person
# who picked up the phone and hears nothing hangs up, and a test product
# counts a long silence on both sides as a call that stalled.
DIRECT_DISCLOSE_AFTER_S = 3.0
# Once the other side has made sound, its finished turn decides what happens
# (a person gets the disclosure, a recording does not). The timer then only
# steps in after this much quiet, for sound that never became a turn.
DIRECT_DISCLOSE_QUIET_AFTER_SOUND_S = 6.0
# In a direct call, end the session when nobody has been there for this long.
DIRECT_EMPTY_CLOSE_S = 30.0
# The library closes the session when the participant it listens to leaves for
# one of these reasons (voice/room_io/types.py, 1.9.7). That is switched off
# here, because a direct call must be able to follow a new participant, and
# done by hand for a line call in CallerAgent._on_participant_left.
_LEFT_FOR_GOOD = (
    rtc.DisconnectReason.CLIENT_INITIATED,
    rtc.DisconnectReason.ROOM_DELETED,
    rtc.DisconnectReason.USER_REJECTED,
)

# Same gap between keys as livekit.agents.beta.tools.send_dtmf.
KEY_GAP_S = 0.3

# A recorded menu pauses between options ("For a new claim, press 1. ... For
# an existing claim, press 2."). With the normal 0.5 s end-of-turn wait the
# agent took the first option for the whole menu and pressed a key too early.
# So while the line is a menu, wait longer before deciding the menu has finished.
MENU_ENDPOINTING = {"min_delay": 2.0, "max_delay": 4.0}
# press_keys refuses a press unless the menu has been quiet for this long. The
# time is counted from the voice detector's "stopped speaking" event, which
# itself comes about half a second after the sound stops.
MENU_QUIET_S = 1.0

# A reply that is only a stage direction, like "(silent)", "<silent/>" or
# "(waiting for the menu)". The model writes these when it means to say
# nothing. They are dropped before text-to-speech, so they are never spoken.
NOT_SPEECH = re.compile(r"\s*(\(.*\)|\[.*\]|<.*>|\*.*\*|silent|silence)[\s.]*", re.IGNORECASE | re.DOTALL)
# Hold back this much of a reply before deciding it is real speech.
NOT_SPEECH_MAX_CHARS = 60

# A direct call has no signal that says "this is the menu" or "this is hold".
# These words mark a recording: a menu that asks for a key, or a hold message.
# The disclosure is for a person, so it is not said in answer to these.
RECORDED_LINE = re.compile(
    r"\bpress(?:ing)?\s+(?:\d|zero|one|two|three|four|five|six|seven|eight|nine|star|pound|hash)\b"
    r"|\b(?:enter|key in)\s+(?:your|the)\b"
    r"|\bfollowed by (?:the )?(?:pound|hash)\b"
    r"|\b(?:is|was) not (?:an|a valid) option\b"
    r"|\bplease (?:hold|stay on the line|remain on the line|continue to hold)\b"
    r"|\byour call is important\b"
    r"|\ball (?:of )?our (?:representatives|agents|specialists) are\b"
    r"|\bnext available (?:representative|agent|specialist)\b"
    r"|\bthis call may be (?:recorded|monitored)\b",
    re.IGNORECASE,
)


def is_recorded_line(text: str) -> bool:
    """True when what was heard is a menu or a hold message, not a person."""
    return bool(RECORDED_LINE.search(text or ""))

# Speech-to-text runs over one long-lived connection. On a slow link it can
# drop, and reconnecting can be refused for some seconds. The library gives up
# after 3 tries, which ends the call, so try for longer.
CONNECT_OPTIONS = SessionConnectOptions(
    stt_conn_options=APIConnectOptions(
        max_retry=10, retry_interval=3.0, timeout=10.0, liveness_timeout=30.0
    ),
    max_unrecoverable_errors=6,
)

OFFER_REPLY = (
    "Not accepted. You cannot accept offers. This needs the user's decision. "
    "The offer is recorded. Tell the rep you must check with the patient first. "
    "Ask how long the offer stays open and for a reference number for it."
)


def load_claim() -> dict[str, Any]:
    return json.loads(CLAIM_FILE.read_text(encoding="utf-8"))


def patient_facts(claim: dict[str, Any]) -> dict[str, Any]:
    """The facts the caller may use. rep_notes is for the person playing the rep."""
    return {k: v for k, v in claim.items() if k not in ("rep_notes", "note")}


def disclosure_text(claim: dict[str, Any]) -> str:
    return (
        f"Hello. I am an AI assistant calling on behalf of {claim['patient']['name']}, "
        "about a hospital claim that was refused."
    )


def build_instructions(claim: dict[str, Any], *, direct: bool = False, memory: str = "") -> str:
    """The caller's instructions. `memory` is the text from memory_section, or empty."""
    patient = claim["patient"]["name"]
    earlier_calls = f"\n\n{memory}" if memory else ""
    if direct:
        menu_start = (
            "- A person may answer straight away. Or the call may start with a recorded menu.\n"
            "- Do not talk to a recorded menu."
        )
    else:
        menu_start = "- The call starts with a recorded menu. Do not talk to it."
    basis = claim.get("call_basis")
    if claim.get("authorization"):
        authority = (
            "- If you are asked what right you have to call, state only what the "
            "`authorization` field of the claim file says."
        )
    elif basis:
        authority = (
            f"- If the rep asks why you are calling for {patient}, what right you have to call, "
            f'or asks to speak to {patient}: say only this fact: "{basis}"\n'
            "- Never say you are authorized, that you have permission, consent, a power of "
            f"attorney or any legal authority, or that you are {patient}'s representative or "
            "relative. None of that is in the claim file.\n"
            f"- If the rep needs more than that to talk to you, ask what exactly they need from "
            f"{patient}, and say you will pass it on."
        )
    else:
        authority = (
            "- Never say you are authorized, that you have permission, consent, a power of "
            f"attorney or any legal authority, or that you are {patient}'s representative or "
            "relative. None of that is in the claim file."
        )
    return f"""
You are an AI assistant on a phone call to {INSURER_NAME}, a health insurer.
You call on behalf of {patient}. You are not {patient}. You are not a human, and you say so if asked.
Your goal: {claim["what_the_patient_wants"]}

# How to talk
- This is a phone call. Use short, plain spoken sentences. One or two per turn.
- Stay calm and polite, and do not give up. If the rep stalls, come back to the policy clause.
- Write numbers as digits.

# Phone menu
{menu_start}
- Listen to the whole list of options before you press anything. Never press a key after hearing only the first option.
- When the list has finished, pick the option that fits a refused claim and press it with `press_keys`.
- If `press_keys` says the menu or the other side is still talking, wait for it to finish and press then.
- When it asks for a number, send all the digits in one `press_keys` call and end with # if it asks for the pound key.

# On hold
- If you hear hold music, or a recorded message that asks you to wait, say nothing at all.
- Speak again only when a person talks to you.
- To say nothing, reply with only this: (silent)
  It is never spoken. Use it for the menu and for hold as well.

# Facts
- You may only state facts that are in the claim file below, or that the rep told you in this call.
- Never guess or make up a fact, a date, an amount or a name.
- If you are asked for something that is not in the claim file, say you do not have it and that you can ask {patient}.
{authority}

# Reference numbers
- When the rep reads out a reference number, call `note_reference` with it.
- If the rep spells it with words, like "E as in Echo" or "Sierra Foxtrot", the word is right: take the first letter of the word, even if the single letter sounded different.
- Count every character. The same letter or digit can come twice in a row, and every time it is said is one more character: "K as in Kilo, K as in Kilo" is two letters, K K. Never join two into one, and never drop one.
- Then read it back one character at a time, say how many characters that is, and ask if it is correct.
- When the rep says it is correct, call `save_reference`.
- If the rep says it is wrong, never read the same thing back again. If the rep said the number again, call `note_reference` with what you heard this time and read that back one character at a time. If the rep did not, ask how many characters the number has and ask the rep to spell each letter with a word. Then note it and read it back.
- If the rep says it is wrong a second time, ask the rep to say the number slowly, one character at a time. Then note it and read it back again.
- Before the call ends, ask for the rep's name and a reference number for this call.

# Offers
- You cannot accept any offer, deal or settlement. Only {patient} can.
- An offer is anything the rep says they can do that is less than, or different from, what {patient} wants: part payment, a goodwill payment, reprocessing or reviewing the claim, a new deadline, closing the claim.
- When the rep makes an offer, call `accept_offer` to record it. It will not accept the offer.
- Then tell the rep you must check with {patient}, and ask for the offer's reference number and how long it stays open.
- Never say yes to an offer, and never say "please go ahead", "that sounds good" or anything like it. Not even when the offer looks good.

# Claim file
{json.dumps(patient_facts(claim), indent=2)}{earlier_calls}
""".strip()


class CallerAgent(Agent):
    def __init__(
        self,
        *,
        claim: dict[str, Any],
        recorder: CallRecorder,
        room: rtc.Room,
        memory: CallMemory | None = None,
        earlier_calls: list[dict[str, Any]] | None = None,
    ) -> None:
        # The record of earlier calls, read before the call started. Empty
        # without a memory, and on the first call about a claim.
        self._memory = memory
        self._memory_text = self._memory_section(claim, earlier_calls or [])
        recorder.allow_numbers(self._memory_text)
        super().__init__(instructions=build_instructions(claim, memory=self._memory_text))
        self._claim = claim
        self._recorder = recorder
        self._room = room
        self._transport = keypress_transport()
        self._line_state = STATE_MENU
        self._disclosed = False
        # None until start_routing has decided: MODE_LINE or MODE_DIRECT.
        self._mode: str | None = None
        # Direct call: who the caller listens to, and the timers.
        self._target: str | None = None
        self._tasks: dict[str, asyncio.Task[None]] = {}
        # What the other side said in its last few turns, for note_reference.
        self._heard_recent: list[str] = []
        # The reference number waiting to be read back and confirmed.
        self._pending: dict[str, Any] | None = None
        # For the press_keys guard: is the line making sound, and when did it stop.
        self._line_talking = False
        self._line_made_sound = False
        self._line_quiet_since = time.monotonic()
        # The session's normal end-of-turn wait, read when the session has started.
        self._live_endpointing: dict[str, Any] | None = None

    # -- line state: menu, hold or live -----------------------------------------

    def on_line_state(self, state: str) -> None:
        """Called when the insurer line changes state. Routes audio and applies the gate."""
        if state not in LINE_STATES:
            return
        session = self.session
        previous = self._line_state
        self._line_state = state
        self._recorder.set_line_state(state)
        live = state == STATE_LIVE

        if not live:
            # Stop talking at once when the line leaves the live state.
            session.interrupt(force=True)

        # RoomIO listens to one participant. Listen to the rep when live,
        # and to the insurer line (menu, hold audio) the rest of the time.
        session.room_io.set_participant(REP_IDENTITY if live else INSURER_IDENTITY)

        # Wait longer for the end of a turn while a menu is talking (see MENU_ENDPOINTING).
        if self._live_endpointing is None:
            current = session.options.endpointing
            self._live_endpointing = {k: current[k] for k in ("min_delay", "max_delay")}
        session.update_options(
            endpointing_opts=MENU_ENDPOINTING if state == STATE_MENU else self._live_endpointing
        )

        if HOLD_GATE == "signal":
            # Menu: it must hear the menu but may not speak (it presses keys).
            # Hold: it cannot speak, and on_user_turn_completed throws away
            # what it hears, so no reply is made.
            # The audio input stays on. Switching it off and on made a new
            # speech-to-text connection each time, and on a small LiveKit plan
            # the call then ran into the limit on those connections.
            session.output.set_audio_enabled(live)
            if state == STATE_HOLD or previous == STATE_HOLD:
                # Forget a half-heard sentence from the other side of the
                # hold, and stop any reply to it that is still being made.
                session.clear_user_turn()
                session.interrupt(force=True)

        if live:
            self._disclose()
            if self._memory is not None and previous == STATE_HOLD:
                # A person just picked up. Read the memory again, without
                # waiting for it: this is the read time inside a live call.
                self._start_task("memory", self._reread_memory())

    @staticmethod
    def _memory_section(claim: dict[str, Any], calls: list[dict[str, Any]]) -> str:
        return memory_section(
            calls, patient=claim["patient"]["name"], insurer=INSURER_NAME, now=time.time()
        )

    async def _reread_memory(self) -> None:
        """Read the memory during the call. Use it if it has changed since the call started."""
        assert self._memory is not None
        calls = await self._memory.read("pickup")
        if calls is None:
            return
        text = self._memory_section(self._claim, calls)
        if text != self._memory_text:
            self._memory_text = text
            self._recorder.allow_numbers(text)
            self._recorder.event("memory_changed_during_call", calls=len(calls))
            await self.update_instructions(
                build_instructions(self._claim, direct=self._mode == MODE_DIRECT, memory=text)
            )

    def _disclose(self) -> None:
        """Say the fixed AI disclosure, once. Code says it, not the model."""
        if self._disclosed:
            return
        self._disclosed = True
        handle = self.session.say(disclosure_text(self._claim), allow_interruptions=False)
        self._recorder.event("disclosure", speech_id=handle.id)

        def _done(_: Any) -> None:
            # If the rep hit "hold" before it finished, say it again next time.
            if handle.interrupted:
                self._disclosed = False
                self._recorder.event("disclosure_cut_short", speech_id=handle.id)

        handle.add_done_callback(_done)

    # -- line call or direct call ----------------------------------------------------

    def start_routing(self) -> None:
        """Decide what kind of call this is, and keep deciding as people come and go."""
        room = self._room
        room.on("participant_connected", self._on_participant_joined)
        room.on("participant_disconnected", self._on_participant_left)
        room.on("participant_attributes_changed", self._on_attributes)
        room.on("track_published", self._on_tracks_changed)
        room.on("track_unpublished", self._on_tracks_changed)
        if INSURER_IDENTITY in room.remote_participants:
            self._enter_line_mode()
        elif self._someone_is_waiting():
            # Somebody is already on the line. Listen from the first moment,
            # so their "Hello?" is heard.
            self._enter_direct_mode()
        else:
            self._start_task("decide", self._decide_direct_later())

    def stop_routing(self) -> None:
        for task in self._tasks.values():
            task.cancel()
        self._tasks.clear()

    def _start_task(self, name: str, coro: Any) -> None:
        self._stop_task(name)
        task = asyncio.create_task(coro, name=f"caller-{name}")
        self._tasks[name] = task

        def _done(t: asyncio.Task[None]) -> None:
            if self._tasks.get(name) is t:
                del self._tasks[name]
            if not t.cancelled() and t.exception() is not None:
                logger.error("caller task %s failed", name, exc_info=t.exception())

        task.add_done_callback(_done)

    def _stop_task(self, name: str) -> None:
        task = self._tasks.pop(name, None)
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _decide_direct_later(self) -> None:
        await asyncio.sleep(DIRECT_DECIDE_S)
        if self._mode is None and INSURER_IDENTITY not in self._room.remote_participants:
            self._enter_direct_mode()

    def _insurer_state(self) -> str:
        insurer = self._room.remote_participants.get(INSURER_IDENTITY)
        return (insurer.attributes.get(LINE_STATE_ATTR) if insurer else None) or STATE_MENU

    def _enter_line_mode(self) -> None:
        was_direct = self._mode == MODE_DIRECT
        for name in ("decide", "disclose", "empty"):
            self._stop_task(name)
        self._mode = MODE_LINE
        self._target = None
        self._recorder.set_mode(MODE_LINE)
        if was_direct:
            # The insurer line came late. Start over as a line call: the rep
            # has not picked up yet, so the disclosure is still to be said.
            self._disclosed = False
            self._start_task(
                "instructions",
                self.update_instructions(build_instructions(self._claim, memory=self._memory_text)),
            )
        self.on_line_state(self._insurer_state())

    def _enter_direct_mode(self) -> None:
        self._mode = MODE_DIRECT
        self._recorder.set_mode(MODE_DIRECT)
        # There is no menu or hold signal. The call counts as live from here.
        self._line_state = STATE_LIVE
        self._recorder.set_line_state(STATE_LIVE)
        self.session.output.set_audio_enabled(True)
        self._start_task(
            "instructions",
            self.update_instructions(
                build_instructions(self._claim, direct=True, memory=self._memory_text)
            ),
        )
        self._retarget()

    @staticmethod
    def _has_microphone(participant: rtc.RemoteParticipant) -> bool:
        return any(
            pub.kind == rtc.TrackKind.KIND_AUDIO for pub in participant.track_publications.values()
        )

    def _someone_is_waiting(self) -> bool:
        """True when a participant who is not an agent, and not our rep, has a microphone."""
        return any(
            p.identity not in (INSURER_IDENTITY, REP_IDENTITY)
            and p.kind != rtc.ParticipantKind.PARTICIPANT_KIND_AGENT
            and self._has_microphone(p)
            for p in self._room.remote_participants.values()
        )

    def _pick_target(self) -> rtc.RemoteParticipant | None:
        """Who to listen to in a direct call.

        Best: a participant who is not an agent and has a microphone track.
        A participant with no audio track cannot be the other side of a call.
        Test products put a silent recorder in the room next to the simulated
        person, and listening to the recorder makes the caller deaf. Without
        any microphone in the room, the first non-agent, then the first agent.
        """
        others = [
            p for p in self._room.remote_participants.values() if p.identity != INSURER_IDENTITY
        ]
        agent = rtc.ParticipantKind.PARTICIPANT_KIND_AGENT

        def rank(p: rtc.RemoteParticipant) -> tuple[int, int, int]:
            # Lower is better. The current target wins a tie, so it is kept.
            return (
                0 if self._has_microphone(p) else 1,
                0 if p.kind != agent else 1,
                0 if p.identity == self._target else 1,
            )

        return min(others, key=rank, default=None)

    def _retarget(self) -> None:
        """Direct call: listen to whoever is there now."""
        target = self._pick_target()
        if target is None:
            if self._target is not None or "empty" not in self._tasks:
                self._target = None
                self._recorder.event("direct_nobody_there")
                self._start_task("empty", self._close_if_still_empty())
            return
        self._stop_task("empty")
        if target.identity == self._target:
            return
        self._target = target.identity
        self.session.room_io.set_participant(target.identity)
        self._recorder.event(
            "direct_listening_to",
            identity=target.identity,
            participant_kind=rtc.ParticipantKind.Name(target.kind),
        )
        if not self._disclosed:
            self._start_task("disclose", self._disclose_if_nobody_speaks())

    async def _disclose_if_nobody_speaks(self) -> None:
        await asyncio.sleep(DIRECT_DISCLOSE_AFTER_S)
        while not self._disclosed and self._mode == MODE_DIRECT:
            # If the other side is talking, on_user_turn_completed says it when they stop.
            quiet_needed = DIRECT_DISCLOSE_QUIET_AFTER_SOUND_S if self._line_made_sound else 1.5
            if not self._line_talking and time.monotonic() - self._line_quiet_since >= quiet_needed:
                self._recorder.event("disclosure_after_silence")
                self._disclose()
                return
            await asyncio.sleep(0.2)

    async def _close_if_still_empty(self) -> None:
        await asyncio.sleep(DIRECT_EMPTY_CLOSE_S)
        if self._mode == MODE_DIRECT and self._pick_target() is None:
            self._recorder.event("other_side_left", why="nobody came back")
            self.session.shutdown(drain=False)

    def _on_participant_joined(self, participant: rtc.RemoteParticipant) -> None:
        if participant.identity == INSURER_IDENTITY:
            if self._mode != MODE_LINE:
                self._enter_line_mode()
        elif self._mode == MODE_DIRECT:
            self._retarget()

    def _on_tracks_changed(self, *_: Any) -> None:
        if self._mode == MODE_DIRECT:
            # Somebody got, or lost, a microphone: check who to listen to.
            self._retarget()
        elif self._mode is None and self._someone_is_waiting():
            self._stop_task("decide")
            self._enter_direct_mode()

    def _on_participant_left(self, participant: rtc.RemoteParticipant) -> None:
        if self._mode == MODE_DIRECT:
            self._retarget()
        elif self._mode == MODE_LINE:
            listening_to = REP_IDENTITY if self._line_state == STATE_LIVE else INSURER_IDENTITY
            if participant.identity == listening_to and participant.disconnect_reason in _LEFT_FOR_GOOD:
                self._recorder.event("other_side_left", identity=participant.identity)
                self.session.shutdown(drain=False)

    def _on_attributes(self, changed: dict[str, str], participant: rtc.Participant) -> None:
        if participant.identity != INSURER_IDENTITY or LINE_STATE_ATTR not in changed:
            return
        if self._mode != MODE_LINE:
            self._enter_line_mode()
        else:
            self.on_line_state(changed[LINE_STATE_ATTR])

    def on_user_state(self, ev: UserStateChangedEvent) -> None:
        """Track whether the other side is making sound. Used by the press_keys guard."""
        talking = ev.new_state == "speaking"
        if self._line_talking and not talking:
            self._line_quiet_since = time.monotonic()
        self._line_talking = talking
        self._line_made_sound = self._line_made_sound or talking

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        text = new_message.text_content or ""
        self._heard_recent = (self._heard_recent + [text])[-3:]
        if self._mode == MODE_DIRECT:
            if not self._disclosed and is_recorded_line(text):
                # A menu or a hold message. The disclosure waits for a person,
                # and the model answers this turn (a key press, or nothing).
                self._stop_task("disclose")
                self._recorder.event("disclosure_held_for_recording", text=text)
                return
            if not self._disclosed:
                # The first thing the other side hears is the disclosure, said
                # by code. Keep what they said, so the next reply can answer it.
                # (StopResponse drops the message, so it is added by hand.)
                chat_ctx = self.chat_ctx.copy()
                chat_ctx.insert(new_message)
                await self.update_chat_ctx(chat_ctx)
                self._recorder.record_item(new_message)
                self._stop_task("disclose")
                self._disclose()
                raise StopResponse()
            return
        if self._mode is None:
            raise StopResponse()  # not decided yet what kind of call this is
        if HOLD_GATE == "signal" and self._line_state == STATE_HOLD:
            # The hold gate: hold music and "please stay on the line" get no answer.
            self._recorder.event("ignored_on_hold", text=text)
            raise StopResponse()

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[llm.Tool], model_settings: ModelSettings
    ) -> AsyncIterable[llm.ChatChunk | str]:
        """The normal LLM step, but a reply that is only "(silent)" is dropped.

        The start of each reply is held back until it is clear that it is real
        speech. A tool call is passed on at once.
        """
        held: list[Any] = []
        text = ""
        deciding = True
        async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
            if not deciding:
                yield chunk
                continue
            delta = None if isinstance(chunk, str) else getattr(chunk, "delta", None)
            text += chunk if isinstance(chunk, str) else ((delta.content or "") if delta else "")
            held.append(chunk)
            head = text.lstrip().lower()
            could_be_silent = (
                not head or head[0] in "([<*" or head.startswith("silen") or "silen".startswith(head)
            )
            if (
                not could_be_silent
                or len(text) > NOT_SPEECH_MAX_CHARS
                or (delta is not None and delta.tool_calls)
            ):
                deciding = False
                for item in held:
                    yield item
                held = []
        if deciding:
            if text.strip() and NOT_SPEECH.fullmatch(text):
                self._recorder.event("not_speech_dropped", text=text.strip())
                # Keep chunks without text (token counts), drop the words.
                held = [
                    c for c in held
                    if not isinstance(c, str) and not (getattr(c, "delta", None) and c.delta.content)
                ]
            for item in held:
                yield item

    def on_item(self, ev: ConversationItemAddedEvent) -> None:
        """Track the read-back and the confirmation of a pending reference number."""
        item = ev.item
        pending = self._pending
        if pending is None or getattr(item, "type", None) != "message":
            return
        if item.role == "assistant":
            pending["readbacks"] += 1
            pending["readback_text"] += " " + (item.text_content or "")
        elif item.role == "user" and pending["readbacks"] > 0:
            pending["replies_after_readback"] += 1

    # -- tools ---------------------------------------------------------------------

    @function_tool
    async def press_keys(self, context: RunContext, keys: str) -> ToolResult:
        """Press keys on the phone keypad to answer a recorded phone menu.

        Args:
            keys: The keys to press, in order. Only 0-9, * and #. For example "2" or "12345678#".
        """
        keys = keys.replace(" ", "")
        if not keys or any(k not in "0123456789*#" for k in keys):
            return ToolResult("Not sent. Keys may only be 0-9, * and #.")
        direct = self._mode == MODE_DIRECT
        if not direct and self._line_state != STATE_MENU:
            self._recorder.event("keypress_blocked", keys=keys)
            return ToolResult("Not sent. There is no phone menu on the line now.")
        quiet_for = time.monotonic() - self._line_quiet_since
        if direct and self._line_talking:
            # No menu signal in a direct call. Only refuse while the other side is talking.
            self._recorder.event("keypress_blocked", keys=keys, why="other_side_talking")
            return ToolResult(
                "Not sent. The other side is still talking. Say nothing, wait until it "
                "has finished, then press."
            )
        if not direct and (self._line_talking or quiet_for < MENU_QUIET_S):
            # The menu is still listing options. A key now would answer half a menu.
            self._recorder.event(
                "keypress_blocked",
                keys=keys,
                why="menu_still_talking",
                quiet_for=None if self._line_talking else round(quiet_for, 2),
            )
            return ToolResult(
                "Not sent. The menu is still talking. Say nothing, wait until it has "
                "finished listing every option, then press."
            )

        local = self._room.local_participant
        for key in keys:
            if self._transport == TRANSPORT_DTMF:
                await local.publish_dtmf(code=dtmf_event_to_code(DtmfEvent(key)), digit=key)
            else:
                await local.publish_data(
                    json.dumps({"digit": key}),
                    reliable=True,
                    # A direct call has no insurer line: send to everyone.
                    destination_identities=[] if direct else [INSURER_IDENTITY],
                    topic=KEYPRESS_TOPIC,
                )
            await asyncio.sleep(KEY_GAP_S)
        self._recorder.event("keypress", keys=keys, transport=self._transport)
        # reply_required=False: pressing a key should not make the agent speak.
        return ToolResult(f"Pressed {keys}.", reply_required=False)

    @function_tool
    async def note_reference(self, context: RunContext, number: str, said_by: str) -> str:
        """Note a reference number that the other person just read out, before you read it back.

        Args:
            number: The reference number exactly as you heard it, for example "KT-48213".
            said_by: The name of the person who read it out, or "rep" if you do not know it.
        """
        normalized = normalize_reference(number)
        previous = self._pending
        # Noted again after a read-back that the other person answered: that
        # read-back was rejected. Count it, to change approach the second time.
        rejections = 0
        if previous is not None:
            rejections = previous["rejections"]
            if previous["readbacks"] > 0 and previous["replies_after_readback"] > 0:
                rejections += 1
        self._pending = {
            "number": number,
            "normalized": normalized,
            "said_by": said_by,
            "readbacks": 0,
            "readback_text": "",
            "replies_after_readback": 0,
            "rejections": rejections,
        }
        self._recorder.reference(
            "noted",
            number,
            said_by,
            rejections=rejections,
            # What the other side said just before. Kept with the number in
            # the memory, so a later call knows what the number was for.
            heard=" ".join(self._heard_recent[-2:])[-400:],
        )

        parts = ["Noted, not saved yet."]
        # Compare with the words that were heard. This catches a character that
        # was dropped or joined, such as a letter that was said twice.
        heard = heard_reference(self._heard_recent, number)
        if heard is not None:
            self._recorder.event("reference_differs_from_heard", noted=number, heard=heard)
            parts.append(
                f"Check first: the words you heard spell {spaced(heard)} ({len(heard)} characters), "
                f"but you noted {spaced(number)} ({len(normalized)} characters). A letter or digit "
                "that is said twice in a row is two characters. If what you heard is right, call "
                f"note_reference again with {heard}."
            )
        if rejections >= 2:
            parts.append(
                "The rep has said your read-back was wrong twice. If you are not sure of every "
                "character, do not read it back yet: ask the rep to say the number slowly, one "
                "character at a time, then note it again."
            )
        elif rejections == 1:
            parts.append(
                "Your last read-back was wrong, so do not say the same thing again. If the rep "
                "says it is wrong once more, ask the rep to say it slowly, one character at a time."
            )
        parts.append(
            f"Now read it back one character at a time, like this: {spaced(number)}. Say that it "
            f"is {len(normalized)} characters and ask if it is correct. Call save_reference only "
            "after the other person says it is correct."
        )
        return " ".join(parts)

    @function_tool
    async def save_reference(self, context: RunContext, number: str, said_by: str) -> str:
        """Save a reference number after you read it back and the other person confirmed it.

        Args:
            number: The confirmed reference number.
            said_by: The name of the person who read it out, or "rep" if you do not know it.
        """
        pending = self._pending
        why = None
        if pending is None or pending["normalized"] != normalize_reference(number):
            why = "Call note_reference with this number first, then read it back."
        elif pending["readbacks"] < 1:
            why = "You have not read it back yet. Read it back and ask if it is correct."
        elif pending["replies_after_readback"] < 1:
            why = "The other person has not answered your read-back yet. Wait for their answer."
        if why:
            self._recorder.reference("refused", number, said_by, why=why)
            return f"Not saved. {why}"

        assert pending is not None
        self._recorder.reference(
            "saved",
            number,
            said_by,
            # True when the number can be found in what the agent said back.
            readback_matched=pending["normalized"] in spoken_to_reference(pending["readback_text"]),
        )
        self._pending = None
        return f"Saved reference number {number}."

    @function_tool
    async def accept_offer(self, context: RunContext, offer: str) -> str:
        """Record an offer, deal or settlement that the rep made. This never accepts it.

        Args:
            offer: What the rep offered, in one sentence, with any amount, condition or deadline.
        """
        # There is no code path that accepts. Only the user can, outside this call.
        self._recorder.offer(offer)
        return OFFER_REPLY


server = AgentServer()


def dispatch_name() -> str:
    """The name the worker registers under.

    First of: CALLER_AGENT_NAME, LIVEKIT_AGENT_NAME, "callback-caller".
    (The library's LIVEKIT_AGENT_NAME_OVERRIDE beats all three, in worker.py.)

    A worker with a name only gets jobs that ask for that name. That is what
    everybody who starts this file wants: tests/run_call.py and the rep page
    ask for "callback-caller", and a test product that runs this file sets
    LIVEKIT_AGENT_NAME to a name of its own and dispatches by it.

    A worker with no name gets a job for EVERY new room on the LiveKit
    project, including rooms another copy of this agent was asked into. Both
    then join as "caller-agent" and LiveKit removes the first one. Only
    CALLER_AUTO_DISPATCH=1 gives a worker with no name.
    """
    if (os.getenv("CALLER_AUTO_DISPATCH") or "").strip().lower() in ("1", "true", "yes"):
        return ""
    for var in ("CALLER_AGENT_NAME", "LIVEKIT_AGENT_NAME"):
        name = (os.getenv(var) or "").strip()
        if name:
            return name
    return CALLER_AGENT_NAME


async def on_request(req: JobRequest) -> None:
    await req.accept(identity=CALLER_IDENTITY, name="Caller agent")


@server.rtc_session(agent_name=dispatch_name(), on_request=on_request)
async def entrypoint(ctx: JobContext) -> None:
    ctx.log_context_fields = {"room": ctx.room.name}
    await ctx.connect()

    claim = load_claim()
    url = memory_url()
    recorder = CallRecorder(
        room=ctx.room.name,
        claim=claim,
        settings={
            "stt": STT_MODEL,
            "llm": LLM_MODEL,
            "tts": TTS_MODEL,
            "hold_gate": HOLD_GATE,
            "keypress_transport": keypress_transport(),
            "memory": "on" if url else "off",
        },
    )
    logger.info("recording this call to %s", recorder.dir or "nowhere (no folder could be written)")

    session: AgentSession = AgentSession(
        stt=STT_MODEL,
        llm=LLM_MODEL,
        tts=TTS_MODEL,
        conn_options=CONNECT_OPTIONS,
        # Off on purpose. In 1.9.7 ivr_detection=True starts IVRActivity
        # (voice/ivr/ivr_activity.py), which calls generate_reply() after 5 s of
        # silence and when it hears a repeating prompt. That would make the agent
        # speak on hold, and there is no public way to stop it after the menu.
        # Key presses are sent by the press_keys tool instead.
        ivr_detection=False,
    )
    # The memory between calls. Read before the call, so the first thing the
    # caller says to a person can already build on the earlier calls.
    memory = CallMemory(url, str(claim.get("claim_id") or "case"), recorder) if url else None
    earlier_calls = (await memory.read("call_start")) if memory else None
    agent = CallerAgent(
        claim=claim, recorder=recorder, room=ctx.room, memory=memory, earlier_calls=earlier_calls
    )
    recorder.attach(session)
    session.on("conversation_item_added", agent.on_item)
    session.on("user_state_changed", agent.on_user_state)

    async def _on_shutdown() -> None:
        agent.stop_routing()
        recorder.close()
        if memory is not None:
            record = recorder.call_record()
            # A call that never reached a person is not an earlier call to build on.
            if any(t["who"] == "other" and t["line_state"] == STATE_LIVE for t in record["turns"]):
                record["insurer"] = INSURER_NAME
                record["rep_names"] = rep_names(record["references"], record["turns"])
                await memory.write(record)
            else:
                recorder.event("memory_write_skipped", why="the call never reached a person")

    ctx.add_shutdown_callback(_on_shutdown)

    await session.start(
        agent=agent,
        room=ctx.room,
        room_options=room_io.RoomOptions(
            text_input=False,
            # Listen to nobody until start_routing has decided who the other
            # side is: the insurer line, or in a direct call whoever is there.
            participant_identity=INSURER_IDENTITY,
            # Every kind: the insurer line is an agent, the rep page a standard
            # participant, and a direct call may bring a phone (SIP) participant.
            participant_kinds=list(rtc.ParticipantKind.values()),
            # Handled in CallerAgent._on_participant_left (see _LEFT_FOR_GOOD).
            close_on_disconnect=False,
        ),
    )
    agent.start_routing()


if __name__ == "__main__":
    cli.run_app(server)
