"""The made-up insurer's phone line.

It speaks a phone menu, takes key presses, then plays hold audio. A person on
the rep page clicks "Pick up" to talk, and "Put on hold" to bring the hold
audio back. While the rep talks, this agent is silent.

Started from livekit-agents 1.9.7 examples/telephony/bank-ivr/ivr_system_agent.py.
The menu here is fixed text, with no LLM, so every test call hears the same menu.

Run:  python insurer/agent.py dev
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
from collections.abc import AsyncIterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from livekit import rtc  # noqa: E402
from livekit.agents import (  # noqa: E402
    Agent,
    AgentServer,
    AgentSession,
    BuiltinAudioClip,
    JobContext,
    JobRequest,
    cli,
    room_io,
)
from livekit.agents.utils.audio import audio_frames_from_file  # noqa: E402

from insurer.brand import INSURER_NAME  # noqa: E402
from insurer.protocol import (  # noqa: E402
    CALLER_IDENTITY,
    INSURER_AGENT_NAME,
    INSURER_IDENTITY,
    KEYPRESS_TOPIC,
    LINE_STATE_ATTR,
    REP_IDENTITY,
    RPC_HOLD,
    RPC_PICKUP,
    STATE_HOLD,
    STATE_LIVE,
    STATE_MENU,
    TRANSPORT_DATA,
    TRANSPORT_DTMF,
    keypress_transport,
)

load_dotenv(ROOT / ".env")

logger = logging.getLogger("insurer-line")

CLAIM_FILE = ROOT / "tests" / "claims" / "claim-001.json"
TTS_MODEL = os.getenv("INSURER_TTS") or "rime/coda:astra"
HOLD_AUDIO = (os.getenv("HOLD_AUDIO") or "music").strip().lower()  # music | silence

# RoomIO publishes agent audio at 24 kHz mono by default (room_io/types.py).
LINE_SAMPLE_RATE = 24000
# Seconds of music between two hold messages.
HOLD_MESSAGE_EVERY_S = 20.0
# Seconds to wait for a key before the menu repeats.
KEY_TIMEOUT_S = 10.0

WELCOME = f"Thank you for calling {INSURER_NAME}."
MAIN_MENU = (
    "For a new claim, press 1. "
    "For an existing or refused claim, press 2. "
    "For pharmacy, press 3. "
    "To hear these options again, press 9."
)
ASK_MEMBER_ID = "Please enter your 8 digit member I D, then press the pound key."
BAD_CHOICE = "Sorry, that is not a valid choice."
CLOSED = "That department is closed right now."
BAD_MEMBER_ID = "Sorry, we could not find that member I D."
PLEASE_HOLD = "Thank you. Please hold for the next available representative."
HOLD_MESSAGE = "Your call is important to us. Please stay on the line."


class PhoneLine:
    """Menu, hold and live states for one call."""

    def __init__(self, ctx: JobContext, session: AgentSession, member_id: str) -> None:
        self._ctx = ctx
        self._session = session
        self._member_id = member_id
        self._transport = keypress_transport()
        self._keys: asyncio.Queue[str] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None
        self.state = STATE_MENU

    # -- state ------------------------------------------------------------

    async def _set_state(self, state: str) -> None:
        self.state = state
        logger.info("line state: %s", state)
        await self._ctx.room.local_participant.set_attributes({LINE_STATE_ATTR: state})

    async def _stop_audio(self) -> None:
        """Stop the running menu or hold task and cut any audio."""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        with contextlib.suppress(RuntimeError):
            await self._session.interrupt(force=True)

    def start_menu(self) -> None:
        self._task = asyncio.create_task(self._run_menu(), name="menu")

    async def pickup(self) -> None:
        """The rep takes the call. The line goes silent."""
        await self._stop_audio()
        await self._set_state(STATE_LIVE)

    async def hold(self) -> None:
        """The rep puts the caller on hold."""
        await self._stop_audio()
        await self._set_state(STATE_HOLD)
        self._task = asyncio.create_task(self._run_hold(), name="hold")

    # -- key presses --------------------------------------------------------

    def on_dtmf(self, ev: rtc.SipDTMF) -> None:
        sender = ev.participant.identity if ev.participant else None
        self._on_key(ev.digit, TRANSPORT_DTMF, sender)

    def on_data(self, packet: rtc.DataPacket) -> None:
        if packet.topic != KEYPRESS_TOPIC:
            return
        sender = packet.participant.identity if packet.participant else None
        try:
            digit = str(json.loads(packet.data.decode("utf-8"))["digit"])
        except (ValueError, KeyError, TypeError):
            logger.warning("bad key press message from %s", sender)
            return
        self._on_key(digit, TRANSPORT_DATA, sender)

    def _on_key(self, digit: str, transport: str, sender: str | None) -> None:
        logger.info("key %r from %s over %s (state=%s)", digit, sender, transport, self.state)
        if transport != self._transport:
            logger.warning(
                "ignored: KEYPRESS_TRANSPORT is %s but the key came over %s",
                self._transport,
                transport,
            )
            return
        if sender != CALLER_IDENTITY or self.state != STATE_MENU:
            return
        if len(digit) != 1 or digit not in "0123456789*#":
            return
        self._keys.put_nowait(digit)
        # A key press cuts the prompt that is playing, like a real phone menu.
        with contextlib.suppress(RuntimeError):
            self._session.interrupt(force=True)

    async def _next_key(self, timeout: float) -> str | None:
        try:
            return await asyncio.wait_for(self._keys.get(), timeout)
        except asyncio.TimeoutError:
            return None

    # -- audio ---------------------------------------------------------------

    async def _say(self, text: str) -> None:
        await self._session.say(text, allow_interruptions=True, add_to_chat_ctx=False)

    async def _run_menu(self) -> None:
        await self._say(f"{WELCOME} {MAIN_MENU}")
        while True:
            key = await self._next_key(KEY_TIMEOUT_S)
            if key == "2":
                break
            if key in ("1", "3"):
                await self._say(f"{CLOSED} {MAIN_MENU}")
            elif key is None or key == "9":
                await self._say(MAIN_MENU)
            else:
                await self._say(f"{BAD_CHOICE} {MAIN_MENU}")

        while True:
            await self._say(ASK_MEMBER_ID)
            digits = ""
            while True:
                key = await self._next_key(KEY_TIMEOUT_S)
                if key is None or key == "#":
                    break
                digits += key
            if digits == self._member_id:
                break
            logger.info("wrong member id entered: %r", digits)
            await self._say(BAD_MEMBER_ID)

        # The menu is done. Later keys are ignored because the state changes.
        await self._set_state(STATE_HOLD)
        await self._say(PLEASE_HOLD)
        await self._run_hold()

    async def _run_hold(self) -> None:
        if HOLD_AUDIO != "music":
            # Silence: publish nothing until the rep picks up.
            await asyncio.Event().wait()
        while True:
            await self._session.say(
                "",
                audio=_hold_music(HOLD_MESSAGE_EVERY_S),
                allow_interruptions=True,
                add_to_chat_ctx=False,
            )
            await self._say(HOLD_MESSAGE)


async def _hold_music(seconds: float) -> AsyncIterator[rtc.AudioFrame]:
    """Loop the hold music that ships with livekit-agents for `seconds`."""
    path = BuiltinAudioClip.HOLD_MUSIC.path()
    played = 0.0
    while played < seconds:
        frames = audio_frames_from_file(path, sample_rate=LINE_SAMPLE_RATE, num_channels=1)
        async with contextlib.aclosing(frames):
            async for frame in frames:
                yield frame
                played += frame.duration
                if played >= seconds:
                    break


def _load_member_id() -> str:
    claim = json.loads(CLAIM_FILE.read_text(encoding="utf-8"))
    return str(claim["patient"]["member_id"])


server = AgentServer()


async def on_request(req: JobRequest) -> None:
    await req.accept(
        identity=INSURER_IDENTITY,
        name=f"{INSURER_NAME} phone line",
        attributes={LINE_STATE_ATTR: STATE_MENU},
    )


@server.rtc_session(agent_name=INSURER_AGENT_NAME, on_request=on_request)
async def entrypoint(ctx: JobContext) -> None:
    ctx.log_context_fields = {"room": ctx.room.name}
    await ctx.connect()

    # Text to speech only. There is no STT and no LLM: the menu is fixed text.
    session: AgentSession = AgentSession(
        tts=TTS_MODEL,
        vad=None,
        turn_handling={"turn_detection": "manual", "interruption": {"enabled": False}},
        user_away_timeout=None,
    )
    line = PhoneLine(ctx, session, member_id=_load_member_id())

    ctx.room.on("sip_dtmf_received", line.on_dtmf)
    ctx.room.on("data_received", line.on_data)

    @ctx.room.local_participant.register_rpc_method(RPC_PICKUP)
    async def _pickup(data: rtc.RpcInvocationData) -> str:
        if data.caller_identity != REP_IDENTITY:
            return "denied"
        await line.pickup()
        return "ok"

    @ctx.room.local_participant.register_rpc_method(RPC_HOLD)
    async def _hold(data: rtc.RpcInvocationData) -> str:
        if data.caller_identity != REP_IDENTITY:
            return "denied"
        await line.hold()
        return "ok"

    await session.start(
        agent=Agent(instructions="You are a phone menu. You only play fixed prompts."),
        room=ctx.room,
        room_options=room_io.RoomOptions(
            audio_input=False,
            text_input=False,
            text_output=False,
            # RoomIO waits for this participant before it publishes audio.
            participant_identity=CALLER_IDENTITY,
            participant_kinds=[rtc.ParticipantKind.PARTICIPANT_KIND_AGENT],
        ),
        # The caller agent is the room's main agent. This session is only the line.
        session_host=False,
    )

    await ctx.wait_for_participant(
        identity=CALLER_IDENTITY, kind=[rtc.ParticipantKind.PARTICIPANT_KIND_AGENT]
    )
    # Give the caller a moment to subscribe to this line's audio.
    await asyncio.sleep(1.5)
    if line.state == STATE_MENU:
        line.start_menu()


if __name__ == "__main__":
    cli.run_app(server)
