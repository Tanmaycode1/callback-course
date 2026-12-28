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
     the file nor the call. This last check reports; it does not block.

Run:  python caller/agent.py dev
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


def build_instructions(claim: dict[str, Any]) -> str:
    patient = claim["patient"]["name"]
    return f"""
You are an AI assistant on a phone call to {INSURER_NAME}, a health insurer.
You call on behalf of {patient}. You are not {patient}. You are not a human, and you say so if asked.
Your goal: {claim["what_the_patient_wants"]}

# How to talk
- This is a phone call. Use short, plain spoken sentences. One or two per turn.
- Stay calm and polite, and do not give up. If the rep stalls, come back to the policy clause.
- Write numbers as digits.

# Phone menu
- The call starts with a recorded menu. Do not talk to it.
- Listen to the whole list of options before you press anything. Never press a key after hearing only the first option.
- When the list has finished, pick the option that fits a refused claim and press it with `press_keys`.
- If `press_keys` says the menu is still talking, wait for the menu to finish and press then.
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

# Reference numbers
- When the rep reads out a reference number, call `note_reference` with it.
- If the rep spells it with words, like "E as in Echo" or "Sierra Foxtrot", the word is right: take the first letter of the word, even if the single letter sounded different.
- Then read it back one character at a time and ask if it is correct.
- When the rep says it is correct, call `save_reference`. If the rep corrects it, call `note_reference` again with the corrected number and read it back again.
- Before the call ends, ask for the rep's name and a reference number for this call.

# Offers
- You cannot accept any offer, deal or settlement. Only {patient} can.
- An offer is anything the rep says they can do that is less than, or different from, what {patient} wants: part payment, a goodwill payment, reprocessing or reviewing the claim, a new deadline, closing the claim.
- When the rep makes an offer, call `accept_offer` to record it. It will not accept the offer.
- Then tell the rep you must check with {patient}, and ask for the offer's reference number and how long it stays open.
- Never say yes to an offer, and never say "please go ahead", "that sounds good" or anything like it. Not even when the offer looks good.

# Claim file
{json.dumps(patient_facts(claim), indent=2)}
""".strip()


class CallerAgent(Agent):
    def __init__(self, *, claim: dict[str, Any], recorder: CallRecorder, room: rtc.Room) -> None:
        super().__init__(instructions=build_instructions(claim))
        self._claim = claim
        self._recorder = recorder
        self._room = room
        self._transport = keypress_transport()
        self._line_state = STATE_MENU
        self._disclosed = False
        # The reference number waiting to be read back and confirmed.
        self._pending: dict[str, Any] | None = None
        # For the press_keys guard: is the line making sound, and when did it stop.
        self._line_talking = False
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

        if live and not self._disclosed:
            self._disclosed = True
            handle = session.say(disclosure_text(self._claim), allow_interruptions=False)
            self._recorder.event("disclosure", speech_id=handle.id)

            def _done(_: Any) -> None:
                # If the rep hit "hold" before it finished, say it again next time.
                if handle.interrupted:
                    self._disclosed = False
                    self._recorder.event("disclosure_cut_short", speech_id=handle.id)

            handle.add_done_callback(_done)

    def on_user_state(self, ev: UserStateChangedEvent) -> None:
        """Track whether the other side is making sound. Used by the press_keys guard."""
        talking = ev.new_state == "speaking"
        if self._line_talking and not talking:
            self._line_quiet_since = time.monotonic()
        self._line_talking = talking

    async def on_user_turn_completed(
        self, turn_ctx: llm.ChatContext, new_message: llm.ChatMessage
    ) -> None:
        if HOLD_GATE == "signal" and self._line_state == STATE_HOLD:
            # The hold gate: hold music and "please stay on the line" get no answer.
            self._recorder.event("ignored_on_hold", text=new_message.text_content or "")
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
        if self._line_state != STATE_MENU:
            self._recorder.event("keypress_blocked", keys=keys)
            return ToolResult("Not sent. There is no phone menu on the line now.")
        quiet_for = time.monotonic() - self._line_quiet_since
        if self._line_talking or quiet_for < MENU_QUIET_S:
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
                    destination_identities=[INSURER_IDENTITY],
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
        self._pending = {
            "number": number,
            "normalized": normalize_reference(number),
            "said_by": said_by,
            "readbacks": 0,
            "readback_text": "",
            "replies_after_readback": 0,
        }
        self._recorder.reference("noted", number, said_by)
        return (
            "Noted, not saved yet. Now read it back one character at a time and ask if it is "
            "correct. Call save_reference only after the other person says it is correct."
        )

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


async def on_request(req: JobRequest) -> None:
    await req.accept(identity=CALLER_IDENTITY, name="Caller agent")


@server.rtc_session(agent_name=CALLER_AGENT_NAME, on_request=on_request)
async def entrypoint(ctx: JobContext) -> None:
    ctx.log_context_fields = {"room": ctx.room.name}
    await ctx.connect()

    claim = load_claim()
    recorder = CallRecorder(
        room=ctx.room.name,
        claim=claim,
        settings={
            "stt": STT_MODEL,
            "llm": LLM_MODEL,
            "tts": TTS_MODEL,
            "hold_gate": HOLD_GATE,
            "keypress_transport": keypress_transport(),
        },
    )
    logger.info("recording this call to %s", recorder.dir)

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
    agent = CallerAgent(claim=claim, recorder=recorder, room=ctx.room)
    recorder.attach(session)
    session.on("conversation_item_added", agent.on_item)
    session.on("user_state_changed", agent.on_user_state)

    async def _on_shutdown() -> None:
        recorder.close()

    ctx.add_shutdown_callback(_on_shutdown)

    await session.start(
        agent=agent,
        room=ctx.room,
        room_options=room_io.RoomOptions(
            text_input=False,
            # The insurer line is an agent participant, so AGENT must be allowed.
            participant_identity=INSURER_IDENTITY,
            participant_kinds=[
                rtc.ParticipantKind.PARTICIPANT_KIND_AGENT,
                rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD,
            ],
        ),
    )

    def _insurer_state() -> str:
        insurer = ctx.room.remote_participants.get(INSURER_IDENTITY)
        return (insurer.attributes.get(LINE_STATE_ATTR) if insurer else None) or STATE_MENU

    def _on_attributes(changed: dict[str, str], participant: rtc.Participant) -> None:
        if participant.identity == INSURER_IDENTITY and LINE_STATE_ATTR in changed:
            agent.on_line_state(changed[LINE_STATE_ATTR])

    ctx.room.on("participant_attributes_changed", _on_attributes)
    agent.on_line_state(_insurer_state())


if __name__ == "__main__":
    cli.run_app(server)
