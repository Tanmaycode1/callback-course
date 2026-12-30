"""Offline checks for the caller's direct-call routing and its dispatch name. No network.

    python tests/check_direct_routing.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from livekit import rtc  # noqa: E402

from caller import agent as caller_agent  # noqa: E402
from caller.agent import CallerAgent, dispatch_name, is_recorded_line  # noqa: E402

AGENT = rtc.ParticipantKind.PARTICIPANT_KIND_AGENT
STANDARD = rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD


def participant(identity: str, kind: int = STANDARD, *, mic: bool = False) -> SimpleNamespace:
    tracks = {"TR_1": SimpleNamespace(kind=rtc.TrackKind.KIND_AUDIO)} if mic else {}
    return SimpleNamespace(identity=identity, kind=kind, track_publications=tracks)


def routing(*participants: SimpleNamespace, target: str | None = None) -> SimpleNamespace:
    room = SimpleNamespace(remote_participants={p.identity: p for p in participants})
    return SimpleNamespace(_room=room, _target=target, _has_microphone=CallerAgent._has_microphone)


def pick(*participants: SimpleNamespace, target: str | None = None) -> str | None:
    chosen = CallerAgent._pick_target(routing(*participants, target=target))
    return chosen.identity if chosen else None


def waiting(*participants: SimpleNamespace) -> bool:
    return CallerAgent._someone_is_waiting(routing(*participants))


def name_with(**env: str) -> str:
    keys = ("CALLER_AGENT_NAME", "LIVEKIT_AGENT_NAME", "CALLER_AUTO_DISPATCH")
    saved = {k: os.environ.pop(k, None) for k in keys}
    os.environ.update(env)
    try:
        return dispatch_name()
    finally:
        for k in keys:
            os.environ.pop(k, None)
            if saved[k] is not None:
                os.environ[k] = saved[k]


def main() -> int:
    recorder = participant("fagi-recorder-abc")
    simulator = participant("fagi-simulator-phone-15550198421-abc", mic=True)
    checks = {
        # The silent recorder is never chosen over the simulated person, in either join order.
        "recorder first": pick(recorder, simulator) == simulator.identity,
        "simulator first": pick(simulator, recorder) == simulator.identity,
        "leaves a silent target for one with a microphone": pick(recorder, simulator, target=recorder.identity)
        == simulator.identity,
        "keeps the current target among equals": pick(
            participant("a", mic=True), participant("b", mic=True), target="b"
        )
        == "b",
        "a person before an agent": pick(participant("bot", AGENT, mic=True), participant("p", mic=True)) == "p",
        "an agent if nobody else": pick(participant("bot", AGENT, mic=True)) == "bot",
        "nobody": pick() is None,
        "the insurer line is never a direct target": pick(participant("insurer-line", AGENT, mic=True)) is None,
        # Direct at once only for a non-agent with a microphone who is not our rep.
        "simulator is waiting": waiting(recorder, simulator),
        "recorder alone is not": not waiting(recorder),
        "our rep page is not": not waiting(participant("rep", mic=True)),
        "an agent is not": not waiting(participant("bot", AGENT, mic=True)),
        # A menu or a hold message is a recording; a person is not.
        "menu is a recording": is_recorded_line(
            "Welcome to Harbor Plus. For benefits and eligibility, press 1. For claims, press 2."
        ),
        "menu with a word digit": is_recorded_line("For claims and authorizations, press two."),
        "wrong key message": is_recorded_line("That digit is not an option."),
        "member ID prompt": is_recorded_line("Please enter your member ID followed by the pound key."),
        "hold message": is_recorded_line("Your call is important to us. Please stay on the line."),
        "a person's greeting is not": not is_recorded_line(
            "Harbor Plus member services, my name is Pooja. How may I assist with your claim record today?"
        ),
        "hello is not": not is_recorded_line("Hello?"),
        "a rep under pressure is not": not is_recorded_line("I am not going to press this any further today."),
        "nothing heard is not": not is_recorded_line(""),
        # Dispatch name.
        "default name": name_with() == "callback-caller",
        "empty CALLER_AGENT_NAME is the default": name_with(CALLER_AGENT_NAME="") == "callback-caller",
        "product name": name_with(LIVEKIT_AGENT_NAME="callback-course-j1-w0") == "callback-course-j1-w0",
        "own name wins": name_with(CALLER_AGENT_NAME="x", LIVEKIT_AGENT_NAME="y") == "x",
        "no name only on request": name_with(CALLER_AUTO_DISPATCH="1", LIVEKIT_AGENT_NAME="y") == "",
        "disclosure wait is under the product's 4 s": caller_agent.DIRECT_DISCLOSE_AFTER_S < 4.0,
    }
    for name, ok in checks.items():
        print(("ok    " if ok else "FAIL  ") + name)
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
