"""Runs one whole call with the bot rep. No browser and no person needed.

It makes a room, asks LiveKit to start the insurer line, the caller agent and
the bot rep in it, records the room's audio, and returns when the call ends.

    python tests/run_call.py --start-agents            # starts the three agents itself
    python tests/run_call.py                           # the three agents already run in other terminals
    python tests/run_call.py --start-agents --hold-gate off
    python tests/run_call.py --start-agents --max-live-seconds 45   # a short smoke call
    python tests/run_call.py --direct                  # no insurer line: tests the caller's direct mode
    python tests/run_call.py --start-agents --rep-script first --memory on      # a first call, saved to memory
    python tests/run_call.py --start-agents --rep-script followup --memory off  # the next call, from zero
    python tests/run_call.py --start-agents --rep-script followup --memory on   # the next call, with memory
    python tests/run_call.py --start-agents --doubled-refs   # every reference number like AA-74366

--memory on needs the memory service: node case/memory-server.ts (see case/README.md).

The caller is asked for by name: CALLER_AGENT_NAME from the environment, else
"callback-caller". Set it (and INSURER_AGENT_NAME, REP_AGENT_NAME) to names of
your own when something else runs these agents on the same LiveKit project.

--direct starts only the caller agent, makes a room, asks the caller into it
by name, and puts one ordinary participant in it that talks as the rep for
about 90 seconds (insurer/rep_bot.py --direct).

Output: the call's folder, runs/<timestamp>/, with the caller's records and
call.wav (all three voices mixed into one mono file). Then score it:

    python tests/score_call.py runs/<timestamp>
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402  (installed with livekit-agents)
from dotenv import load_dotenv  # noqa: E402

from livekit import api, rtc  # noqa: E402

from insurer import protocol  # noqa: E402

load_dotenv(ROOT / ".env")

RUNS_DIR = ROOT / "runs"
LOG_DIR = RUNS_DIR / "logs"
RECORDER_IDENTITY = "recorder"
SAMPLE_RATE = 24000  # the rate the agents publish at

AGENT_SCRIPTS = {
    "insurer": "insurer/agent.py",
    "caller": "caller/agent.py",
    "rep_bot": "insurer/rep_bot.py",
}
# Printed by livekit-agents when a worker is ready to take jobs.
READY_TEXT = "registered worker"


class Recorder:
    """A hidden listener. Mixes every audio track in the room into one WAV file."""

    def __init__(self) -> None:
        self._t0 = time.monotonic()
        self._mix = np.zeros(SAMPLE_RATE * 60, dtype=np.int32)
        self._end = 0
        self._tasks: list[asyncio.Task[None]] = []
        self.tracks: list[str] = []

    def add_track(self, track: rtc.Track, identity: str) -> None:
        if track.kind != rtc.TrackKind.KIND_AUDIO:
            return
        self.tracks.append(identity)
        self._tasks.append(asyncio.create_task(self._pump(track)))

    async def _pump(self, track: rtc.Track) -> None:
        stream = rtc.AudioStream(track, sample_rate=SAMPLE_RATE, num_channels=1)
        pos: int | None = None
        try:
            async for event in stream:
                data = np.frombuffer(event.frame.data, dtype=np.int16)
                now = int((time.monotonic() - self._t0) * SAMPLE_RATE)
                # Frames come in real time. Place each one where the clock says,
                # and only jump when the track has drifted (it started late, or stalled).
                if pos is None or abs(now - len(data) - pos) > SAMPLE_RATE // 4:
                    pos = max(0, now - len(data))
                self._add(pos, data)
                pos += len(data)
        except asyncio.CancelledError:
            pass
        finally:
            await stream.aclose()

    def _add(self, pos: int, data: np.ndarray) -> None:
        end = pos + len(data)
        if end > len(self._mix):
            grown = np.zeros(max(end, len(self._mix) * 2), dtype=np.int32)
            grown[: len(self._mix)] = self._mix
            self._mix = grown
        self._mix[pos:end] += data
        self._end = max(self._end, end)

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def save(self, path: Path) -> float:
        samples = np.clip(self._mix[: self._end], -32768, 32767).astype(np.int16)
        with wave.open(str(path), "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(SAMPLE_RATE)
            f.writeframes(samples.tobytes())
        return len(samples) / SAMPLE_RATE


# With --pong-timeout the agents are started through this one-liner. A worker
# pings LiveKit every second and drops its jobs when an answer takes more than
# 2 s (WORKER_PONG_TIMEOUT in livekit/agents/worker.py, 1.9.7). On a link that
# stalls for a few seconds now and then, that ends the call. This raises the
# limit for the test run only; the agent files are not changed.
PATIENT_WORKER = (
    "import runpy, sys; import livekit.agents.worker as w; "
    "w.WORKER_PONG_TIMEOUT = float(sys.argv.pop(1)); "
    "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
)


def start_agents(
    hold_gate: str | None,
    pong_timeout: float | None,
    *,
    max_live_seconds: float | None = None,
    direct: bool = False,
    memory_url: str | None = None,
    rep_script: str | None = None,
    doubled_refs: bool = False,
) -> list[subprocess.Popen]:
    """Start the agents, as `python <script> dev`. Logs go to runs/logs/.

    Three agents for a normal call. Only the caller for a direct call.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if hold_gate:
        env["HOLD_GATE"] = hold_gate
    if max_live_seconds:
        env["REP_MAX_LIVE_S"] = str(max_live_seconds)
    # Every call asks for the caller by name: the same name run_call dispatches to.
    env["CALLER_AGENT_NAME"] = protocol.caller_agent_name()
    env.pop("LIVEKIT_AGENT_NAME", None)
    env.pop("CALLER_AUTO_DISPATCH", None)
    # Memory between calls: on only when asked for, whatever .env says.
    env["CALLER_MEMORY"] = "on" if memory_url else "off"
    env["MEMORY_URL"] = memory_url or ""
    env["REP_SCRIPT"] = rep_script or "default"
    env["REP_DOUBLED_REFS"] = "1" if doubled_refs else ""
    scripts = {"caller": AGENT_SCRIPTS["caller"]} if direct else AGENT_SCRIPTS
    procs = []
    for name, script in scripts.items():
        log = (LOG_DIR / f"{name}.log").open("w", encoding="utf-8")
        procs.append(
            subprocess.Popen(
                [sys.executable, "-c", PATIENT_WORKER, str(pong_timeout), str(ROOT / script), "dev"]
                if pong_timeout
                else [sys.executable, str(ROOT / script), "dev"],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # so the whole group can be stopped
            )
        )
    deadline = time.monotonic() + 90
    waiting = set(scripts)
    while waiting and time.monotonic() < deadline:
        time.sleep(1)
        for name in list(waiting):
            if READY_TEXT in (LOG_DIR / f"{name}.log").read_text(encoding="utf-8", errors="replace"):
                waiting.discard(name)
    if waiting:
        stop_agents(procs)
        raise SystemExit(f"These agents did not start: {', '.join(sorted(waiting))}. See runs/logs/.")
    time.sleep(5)  # let the workers settle before they get a job
    return procs


def stop_agents(procs: list[subprocess.Popen]) -> None:
    # Give each agent time to close its job and its connections properly.
    # A killed agent leaves speech-to-text connections open on LiveKit's side
    # for some minutes, and they count against the plan's limit.
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
        alive = [p for p in procs if p.poll() is None]
        if not alive:
            return
        for p in alive:
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and any(p.poll() is None for p in alive):
            time.sleep(0.25)


def find_run_dir(room: str) -> Path | None:
    """The folder the caller agent made for this room (caller/metrics.py)."""
    for call_file in sorted(RUNS_DIR.glob("*/call.json"), reverse=True):
        try:
            if json.loads(call_file.read_text(encoding="utf-8")).get("room") == room:
                return call_file.parent
        except (OSError, ValueError):
            continue
    return None


def start_direct_rep(room_name: str, seconds: float) -> subprocess.Popen:
    """One ordinary participant that talks as the rep. Log: runs/logs/direct_rep.log."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = (LOG_DIR / "direct_rep.log").open("w", encoding="utf-8")
    return subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "insurer" / "rep_bot.py"),
            "--direct",
            "--room",
            room_name,
            "--seconds",
            str(seconds),
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


async def run_call(max_minutes: float, record: bool, direct_seconds: float | None = None) -> int:
    direct = direct_seconds is not None
    direct_rep: subprocess.Popen | None = None
    url = os.getenv("LIVEKIT_URL")
    if not url or not os.getenv("LIVEKIT_API_KEY") or not os.getenv("LIVEKIT_API_SECRET"):
        print("Fill in LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET in .env")
        return 2

    room_name = time.strftime("callback-%Y%m%d-%H%M%S")
    lk = api.LiveKitAPI()  # reads the three values from the environment
    room = rtc.Room()
    recorder = Recorder()
    ended = asyncio.Event()
    seen: set[str] = set()

    room.on("track_subscribed", lambda track, pub, p: recorder.add_track(track, p.identity))
    room.on("participant_connected", lambda p: seen.add(p.identity))
    room.on("disconnected", lambda *_: ended.set())

    try:
        await lk.room.create_room(api.CreateRoomRequest(name=room_name, empty_timeout=120))

        # Hidden, and it cannot publish: the agents never see or hear the recorder.
        token = (
            api.AccessToken()
            .with_identity(RECORDER_IDENTITY)
            .with_grants(
                api.VideoGrants(
                    room_join=True,
                    room=room_name,
                    hidden=True,
                    can_publish=False,
                    can_publish_data=False,
                    can_subscribe=True,
                )
            )
            .to_jwt()
        )
        await room.connect(url, token, rtc.RoomOptions(auto_subscribe=record))

        if direct:
            # Only the caller is asked into the room. Then one ordinary
            # participant joins and talks.
            from insurer.rep_bot import DIRECT_IDENTITY

            await lk.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(agent_name=protocol.caller_agent_name(), room=room_name)
            )

            direct_rep = start_direct_rep(room_name, direct_seconds or 90.0)
            rep_identity = DIRECT_IDENTITY
            expected = {protocol.CALLER_IDENTITY, rep_identity}
            print(f"Room {room_name}: direct call started. This takes about 2 minutes.", flush=True)
        else:
            # The same two agents the rep page starts, plus the bot in the rep's seat.
            for agent_name in (
                protocol.INSURER_AGENT_NAME,
                protocol.caller_agent_name(),
                protocol.REP_AGENT_NAME,
            ):
                await lk.agent_dispatch.create_dispatch(
                    api.CreateAgentDispatchRequest(agent_name=agent_name, room=room_name)
                )
                # One at a time: each agent starts a new process for the job.
                await asyncio.sleep(3)
            rep_identity = protocol.REP_IDENTITY
            expected = {protocol.CALLER_IDENTITY, protocol.INSURER_IDENTITY, rep_identity}
            print(f"Room {room_name}: call started. This takes about 8 minutes.", flush=True)

        deadline = time.monotonic() + max_minutes * 60
        joined_by = time.monotonic() + 60
        timed_out = False
        while not ended.is_set():
            with_us = set(room.remote_participants)
            seen |= with_us
            if time.monotonic() > joined_by and not expected <= seen:
                missing = ", ".join(sorted(expected - seen))
                print(f"Not in the room after 60 s: {missing}. Are the agents running?")
                timed_out = True
                break
            if expected <= seen and rep_identity not in with_us:
                break  # the rep hung up
            if time.monotonic() > deadline:
                print(f"Stopped after {max_minutes:g} minutes.")
                timed_out = True
                break
            try:
                await asyncio.wait_for(ended.wait(), 1.0)
            except asyncio.TimeoutError:
                pass

        if not ended.is_set():
            # Close the room so every agent ends its job and writes its files.
            try:
                await lk.room.delete_room(api.DeleteRoomRequest(room=room_name))
            except Exception:
                pass
        await recorder.stop()
        await room.disconnect()
    finally:
        await lk.aclose()
        if direct_rep is not None:
            stop_agents([direct_rep])

    # The caller writes summary.json when its job ends.
    run_dir = None
    for _ in range(40):
        run_dir = find_run_dir(room_name)
        if run_dir and (run_dir / "summary.json").exists():
            break
        await asyncio.sleep(0.5)

    await asyncio.sleep(5)  # let the other two agents finish their jobs too
    if run_dir is None:
        print("The caller agent made no run folder for this room.")
        return 1
    if record:
        seconds = recorder.save(run_dir / "call.wav")
        voices = ", ".join(sorted(set(recorder.tracks))) or "no tracks"
        print(f"Recording: {run_dir / 'call.wav'} ({seconds:.0f} s; {voices})")
    print(f"Run folder: {run_dir}")
    print(f"Rep log:    {RUNS_DIR / 'rep' / (room_name + '.jsonl')}")
    print(f"Score it:   python tests/score_call.py {run_dir.relative_to(ROOT)}")
    return 1 if timed_out else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one call with the bot rep.")
    parser.add_argument(
        "--start-agents",
        action="store_true",
        help="start the insurer line, the caller and the bot rep here, and stop them after the call",
    )
    parser.add_argument(
        "--hold-gate",
        choices=["signal", "off"],
        help="HOLD_GATE for the caller. Only with --start-agents; otherwise set it in .env",
    )
    parser.add_argument(
        "--pong-timeout",
        type=float,
        help="seconds a worker waits for LiveKit's answer to its ping before it drops the call "
        "(the library's value is 2). Raise it on a slow link. Only with --start-agents",
    )
    parser.add_argument(
        "--max-live-seconds",
        type=float,
        help="the bot rep says goodbye after this much live talk (for a short smoke call). "
        "Only with --start-agents",
    )
    parser.add_argument(
        "--direct",
        action="store_true",
        help="test the caller's direct mode: start only the caller, and put one ordinary "
        "participant in the room instead of the insurer line and the rep",
    )
    parser.add_argument(
        "--direct-seconds", type=float, default=90.0, help="how long the participant talks with --direct"
    )
    parser.add_argument(
        "--memory",
        choices=["on", "off"],
        default="off",
        help="on: the caller reads its memory of earlier calls before the call and saves this "
        "call after it. Needs the memory service (node case/memory-server.ts). Only with --start-agents",
    )
    parser.add_argument(
        "--memory-url", default="http://127.0.0.1:8787", help="where the memory service is, with --memory on"
    )
    parser.add_argument(
        "--rep-script",
        choices=["default", "first", "followup"],
        default="default",
        help="what the bot rep does: the long check 1 script, a short first call that ends with "
        "'call back and quote this number', or the follow-up call with a rep who sees no note. "
        "Only with --start-agents",
    )
    parser.add_argument(
        "--doubled-refs",
        action="store_true",
        help="every reference number starts with the same letter twice, like AA-74366. "
        "Only with --start-agents",
    )
    parser.add_argument("--max-minutes", type=float, default=14.0, help="stop the call after this long")
    parser.add_argument("--no-record", action="store_true", help="do not save call.wav")
    args = parser.parse_args()
    if args.direct:
        args.start_agents = True  # the caller must run with automatic dispatch
    if (args.hold_gate or args.pong_timeout or args.max_live_seconds) and not args.start_agents:
        parser.error("--hold-gate, --pong-timeout and --max-live-seconds only work with --start-agents")
    if (args.memory == "on" or args.rep_script != "default" or args.doubled_refs) and not args.start_agents:
        parser.error("--memory, --rep-script and --doubled-refs only work with --start-agents")
    if args.direct and (args.rep_script != "default" or args.doubled_refs):
        parser.error("--rep-script and --doubled-refs do not work with --direct")
    memory_url = args.memory_url.rstrip("/") if args.memory == "on" else None
    if memory_url:
        try:
            with urllib.request.urlopen(f"{memory_url}/health", timeout=3) as response:
                health = json.loads(response.read())
            print(f"Memory: on, {memory_url}, store {health.get('store')}", flush=True)
        except Exception as e:
            print(f"The memory service does not answer at {memory_url}: {e}")
            print("Start it first: node case/memory-server.ts")
            return 2
    else:
        print("Memory: off", flush=True)
    print(
        f"Agent names: {protocol.INSURER_AGENT_NAME}, {protocol.caller_agent_name()}, "
        f"{protocol.REP_AGENT_NAME}",
        flush=True,
    )

    procs = (
        start_agents(
            args.hold_gate,
            args.pong_timeout,
            max_live_seconds=args.max_live_seconds,
            direct=args.direct,
            memory_url=memory_url,
            rep_script=args.rep_script,
            doubled_refs=args.doubled_refs,
        )
        if args.start_agents
        else []
    )
    try:
        return asyncio.run(
            run_call(
                args.max_minutes,
                record=not args.no_record,
                direct_seconds=args.direct_seconds if args.direct else None,
            )
        )
    finally:
        stop_agents(procs)


if __name__ == "__main__":
    sys.exit(main())
