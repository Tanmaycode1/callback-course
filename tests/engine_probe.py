"""A small stand-in for a voice test product's call engine, to check the caller's first seconds.

It does what the Future AGI simulation engine (agent-learning-kit,
src/fi/simulate/simulation/engines/livekit.py) does at the start of a call:

  1. makes a room,
  2. joins as the simulated person ("fagi-simulator-phone-<digits>-<id>", an
     ordinary participant with a microphone track) and as a silent recorder
     ("fagi-recorder-<id>"),
  3. asks LiveKit to dispatch the agent BY NAME, with empty job metadata,
  4. waits until some other participant has published an audio track (this is
     the engine's whole "the agent is ready" check),
  5. speaks first ("simulator_first", what an outbound agent gets) or waits
     for the agent to speak ("agent_first"),
  6. reads the agent's words from its "lk.transcription" text streams, and
     fails the call if the agent leaves the room.

It prints a timeline and ends with PASS or FAIL. One short room per run.

Run a caller worker under a name first, the way the product starts it:

    LIVEKIT_AGENT_NAME=callback-probe python caller/agent.py start

then:

    python tests/engine_probe.py --agent-name callback-probe
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aiohttp  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from livekit import api, rtc  # noqa: E402
from livekit.agents import inference  # noqa: E402

load_dotenv(ROOT / ".env")

TOPIC_TRANSCRIPTION = "lk.transcription"
AGENT_STATE_ATTRIBUTE = "lk.agent.state"
PROBE_TTS = os.getenv("PROBE_TTS") or "deepgram/aura-2:athena"


class Probe:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        suffix = uuid.uuid4().hex[:12]
        self.room_name = f"harness-probe-s1-{suffix}"
        self.simulator_identity = f"fagi-simulator-phone-15550198421-{suffix}"
        self.recorder_identity = f"fagi-recorder-{suffix}"
        self.t0 = time.monotonic()
        # Made in run(): a Room must be created inside the running event loop.
        self.room: rtc.Room = None  # type: ignore[assignment]
        self.recorder: rtc.Room = None  # type: ignore[assignment]
        self.target: rtc.RemoteParticipant | None = None
        self.target_sid: str | None = None
        self.ready_at: float | None = None
        self.target_left: str | None = None
        self.target_lines: list[tuple[float, str]] = []
        self.states: list[tuple[float, str]] = []
        self.joins: list[tuple[float, str, str]] = []
        self.said: list[tuple[float, str]] = []
        self._streams: set[asyncio.Task[None]] = set()
        self._source: rtc.AudioSource | None = None
        self._tts: inference.TTS | None = None
        self._speaking = asyncio.Lock()

    def log(self, text: str) -> None:
        print(f"[{time.monotonic() - self.t0:6.2f}s] {text}", flush=True)

    def _token(self, identity: str, *, phone: bool) -> str:
        builder = (
            api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
            .with_identity(identity)
            .with_grants(api.VideoGrants(room_join=True, room=self.room_name))
        )
        if phone:
            builder = builder.with_attributes({"harness.callerPhone": "+15550198421"}).with_metadata(
                json.dumps({"caller_phone": "+15550198421"})
            )
        return builder.to_jwt()

    # -- what the engine watches --------------------------------------------------

    def _others(self) -> list[rtc.RemoteParticipant]:
        skip = {self.simulator_identity, self.recorder_identity}
        return [p for p in self.room.remote_participants.values() if p.identity not in skip]

    def _find_target_audio(self) -> rtc.RemoteParticipant | None:
        for participant in self._others():
            for publication in participant.track_publications.values():
                if publication.kind == rtc.TrackKind.KIND_AUDIO:
                    return participant
        return None

    def _on_joined(self, participant: rtc.RemoteParticipant) -> None:
        kind = rtc.ParticipantKind.Name(participant.kind)
        self.joins.append((time.monotonic() - self.t0, participant.identity, participant.sid))
        self.log(f"joined: {participant.identity} sid={participant.sid} {kind}")

    def _on_left(self, participant: rtc.RemoteParticipant) -> None:
        code = participant.disconnect_reason
        reason = rtc.DisconnectReason.Name(code) if code is not None else "not given"
        self.log(f"left: {participant.identity} sid={participant.sid} reason={reason}")
        if self.target_sid is not None and participant.sid == self.target_sid:
            self.target_left = reason

    def _on_attributes(self, changed: dict[str, str], participant: rtc.Participant) -> None:
        if AGENT_STATE_ATTRIBUTE in changed and participant.identity != self.simulator_identity:
            state = changed[AGENT_STATE_ATTRIBUTE]
            self.states.append((time.monotonic() - self.t0, state))
            self.log(f"{participant.identity} {AGENT_STATE_ATTRIBUTE}={state}")

    def _on_transcription(self, reader: rtc.TextStreamReader, identity: str) -> None:
        if identity in (self.simulator_identity, self.recorder_identity):
            return
        task = asyncio.create_task(self._read_line(reader, identity))
        self._streams.add(task)
        task.add_done_callback(self._streams.discard)

    async def _read_line(self, reader: rtc.TextStreamReader, identity: str) -> None:
        opened = time.monotonic() - self.t0
        text = (await reader.read_all()).strip()
        if not text:
            return
        self.target_lines.append((opened, text))
        self.log(f"{identity} said (stream opened at {opened:.2f}s): {text}")

    # -- the simulated person -----------------------------------------------------

    async def say(self, text: str) -> None:
        assert self._source is not None and self._tts is not None
        async with self._speaking:
            self.said.append((time.monotonic() - self.t0, text))
            self.log(f"simulator says: {text}")
            async for event in self._tts.synthesize(text):
                await self._source.capture_frame(event.frame)
            await self._source.wait_for_playout()

    async def run(self) -> int:
        args = self.args
        url = os.environ["LIVEKIT_URL"]
        lk = api.LiveKitAPI()
        http = aiohttp.ClientSession()
        self.room = rtc.Room()
        self.recorder = rtc.Room()
        try:
            await lk.room.create_room(api.CreateRoomRequest(name=self.room_name))
            self.t0 = time.monotonic()
            self.log(f"room created: {self.room_name}")

            self.room.on("participant_connected", self._on_joined)
            self.room.on("participant_disconnected", self._on_left)
            self.room.on("participant_attributes_changed", self._on_attributes)
            await self.room.connect(url, self._token(self.simulator_identity, phone=True))
            self.room.register_text_stream_handler(TOPIC_TRANSCRIPTION, self._on_transcription)
            for participant in self.room.remote_participants.values():
                self._on_joined(participant)

            self._tts = inference.TTS(PROBE_TTS, http_session=http)
            self._source = rtc.AudioSource(self._tts.sample_rate, 1)
            track = rtc.LocalAudioTrack.create_audio_track("simulator-voice", self._source)
            await asyncio.wait_for(
                self.room.local_participant.publish_track(
                    track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
                ),
                timeout=20,
            )
            await self.recorder.connect(url, self._token(self.recorder_identity, phone=False))
            self.log("simulator and recorder are in the room")

            await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(
                    agent_name=args.agent_name, room=self.room_name, metadata=args.metadata
                )
            )
            dispatched = time.monotonic()
            self.log(f"dispatched agent_name={args.agent_name!r} metadata={args.metadata!r}")

            # The engine's readiness check: an audio track from anyone else.
            while time.monotonic() - dispatched < args.readiness_timeout:
                self.target = self._find_target_audio()
                if self.target is not None:
                    break
                await asyncio.sleep(0.05)
            if self.target is None:
                self.log(f"FAIL: no audio track from the agent in {args.readiness_timeout:.0f}s")
                return 1
            self.target_sid = self.target.sid
            self.ready_at = time.monotonic() - dispatched
            self.log(
                f"READY {self.ready_at:.2f}s after dispatch: {self.target.identity} "
                f"sid={self.target.sid} {rtc.ParticipantKind.Name(self.target.kind)} "
                f"state={self.target.attributes.get(AGENT_STATE_ATTRIBUTE)}"
            )

            end = time.monotonic() + args.seconds
            if args.direction == "simulator_first":
                # The person answers the phone as soon as the agent is on the line.
                await self.say("Hello?")
            else:
                # The engine gives the agent 4 seconds to start, then the person speaks.
                await asyncio.sleep(4.0)
                if not self.target_lines and not self._streams:
                    await self.say("Hello?")
            answered = 0
            while time.monotonic() < end and self.target_left is None:
                if len(self.target_lines) > answered and not self._streams:
                    answered = len(self.target_lines)
                    if answered == 1:
                        await self.say("Yes, this is the claims desk. Which claim is this about?")
                    elif answered == 2:
                        await self.say("One moment please, I am looking it up.")
                await asyncio.sleep(0.2)

            return self._verdict()
        finally:
            for room in (self.recorder, self.room):
                try:
                    await room.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            try:
                await lk.room.delete_room(api.DeleteRoomRequest(room=self.room_name))
            except Exception:  # noqa: BLE001
                pass
            await lk.aclose()
            await http.close()

    def _verdict(self) -> int:
        problems = []
        same_identity = [j for j in self.joins if self.target and j[1] == self.target.identity]
        if len({sid for _, _, sid in same_identity}) > 1:
            problems.append(
                f"{len(same_identity)} participants joined as {self.target.identity!r}: two workers "
                "took this room and one pushed the other out"
            )
        if self.target_left is not None:
            problems.append(f"the agent left the room during the call ({self.target_left})")
        if not self.target_lines:
            problems.append("the agent never said anything")
        elif self.said:
            first_said = self.said[0][0]
            first_line = self.target_lines[0][0]
            self.log(f"agent's first words started {first_line - first_said:.2f}s after the simulator's")
        if len(self.target_lines) < 2:
            problems.append("the agent did not answer the simulator's second line")
        if problems:
            for problem in problems:
                self.log(f"FAIL: {problem}")
            return 1
        self.log(
            f"PASS: ready {self.ready_at:.2f}s after dispatch, {len(self.target_lines)} agent lines, "
            "agent stayed in the room"
        )
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent-name", required=True, help="the name the caller worker registered under")
    parser.add_argument(
        "--direction", choices=("simulator_first", "agent_first"), default="simulator_first",
        help="who speaks first. An outbound agent gets simulator_first: the person answers the phone.",
    )
    parser.add_argument("--seconds", type=float, default=45.0, help="how long to stay on the call")
    parser.add_argument("--readiness-timeout", type=float, default=30.0)
    parser.add_argument("--metadata", default="", help="job metadata for the dispatch (the engine sends none)")
    return asyncio.run(Probe(parser.parse_args()).run())


if __name__ == "__main__":
    raise SystemExit(main())
