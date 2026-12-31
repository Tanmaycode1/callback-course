"""Offline checks for the caller's memory between calls. No LiveKit connection.

    python tests/check_memory.py                              # the text checks only
    python tests/check_memory.py --url http://127.0.0.1:8787  # also a write and a read through the service

With --url it saves one made-up call under a case id of its own
("check-memory-<time>"), reads it back and prints how long the read took.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from caller.agent import build_instructions, load_claim  # noqa: E402
from caller.memory import CallMemory, memory_section, memory_url, rep_names  # noqa: E402
from caller.metrics import unsupported_numbers, digit_runs  # noqa: E402

STARTED = 1798698600.0  # 31 December 2026 in most time zones

CALL = {
    "call_id": "callback-check",
    "room": "callback-check",
    "started_at": STARTED,
    "ended_at": STARTED + 240,
    "mode": "line",
    "insurer": "Brindlemere Health",
    "references": [
        {"number": "AA-74366", "said_by": "Dana", "status": "confirmed", "heard": "It is A as in Alfa. A as in Alfa. Then 7, 4, 3, 6, 6."},
        {"number": "KT-48213", "said_by": "rep", "status": "noted", "heard": ""},
    ],
    "offers": [{"offer": "Reprocessing the claim as an emergency admission, which takes 10 business days."}],
    "turns": [
        {"who": "other", "text": "For an existing claim, press 2.", "line_state": "menu"},
        {"who": "agent", "text": "Hello. I am an AI assistant calling on behalf of Mira Vance.", "line_state": "live"},
        {"who": "other", "text": "My name is Dana. Call back in two business days and quote that number.", "line_state": "live"},
    ],
}


class Events:
    """Stands in for the call recorder."""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def event(self, kind: str, **data: object) -> None:
        self.events.append({"kind": kind, **data})


async def through_service(url: str) -> dict[str, bool]:
    events = Events()
    memory = CallMemory(url, f"check-memory-{int(time.time())}", events)
    empty = await memory.read("check")
    saved = await memory.write({**CALL, "rep_names": rep_names(CALL["references"], CALL["turns"])})
    again = await memory.write({**CALL, "rep_names": ["Dana"]})
    calls = await memory.read("check") or []
    for _ in range(20):
        await memory.read("check")
    times = [e["ms"] for e in events.events if e["kind"] == "memory_read" and e["ok"]]
    print(f"  memory read, {len(times)} reads: median {statistics.median(times):.1f} ms, max {max(times):.1f} ms")
    back = calls[0] if calls else {}
    return {
        "service: a new case is empty": empty == [],
        "service: the call is saved": saved,
        "service: saving it twice keeps one": again and len(calls) == 1,
        "service: both reference numbers come back": [r["number"] for r in back.get("references", [])] == ["AA-74366", "KT-48213"],
        "service: confirmed stays confirmed": [r["status"] for r in back.get("references", [])] == ["confirmed", "not confirmed"],
        "service: the offer comes back": [o["offer"] for o in back.get("offers", [])] == [CALL["offers"][0]["offer"]],
        "service: who said what comes back in order": [t["text"] for t in back.get("turns", [])] == [t["text"] for t in CALL["turns"]],
        "service: the rep's name comes back": back.get("rep_names") == ["Dana"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the caller's memory between calls.")
    parser.add_argument("--url", help="the memory service, to also check a write and a read through it")
    args = parser.parse_args()

    claim = load_claim()
    stored = {**CALL, "rep_names": rep_names(CALL["references"], CALL["turns"])}
    stored["references"] = [
        {**r, "status": "confirmed" if r["status"] == "confirmed" else "not confirmed"} for r in CALL["references"]
    ]
    text = memory_section([stored], patient="Mira Vance", insurer="Brindlemere Health", now=STARTED + 86400)
    with_memory = build_instructions(claim, memory=text)
    allowed = {n for n in digit_runs(text)}

    checks = {
        "no earlier call, no section": memory_section([], patient="x", insurer="y", now=STARTED) == "",
        "without memory the instructions do not change": build_instructions(claim) == build_instructions(claim, memory=""),
        "with memory the instructions hold the claim file too": '"claim_id": "claim-001"' in with_memory,
        "the section names the day": "Thursday 31 December 2026" in text,
        "the section names the rep": "You spoke to Dana." in text,
        "the section holds the confirmed number": "AA-74366 (confirmed), read out by Dana." in text,
        "the section marks the other number": "KT-48213 (not confirmed)" in text,
        "the section holds the open offer": "10 business days" in text,
        "the section holds what the rep said": "REP: My name is Dana. Call back in two business days" in text,
        "the section leaves the phone menu out": "press 2" not in text,
        "a rep name from said_by and from 'my name is'": rep_names(CALL["references"], CALL["turns"]) == ["Dana"],
        "'rep' is not a name": rep_names([{"said_by": "rep"}], []) == [],
        "a number from memory is not flagged as made up": unsupported_numbers("It is A A 74366.", allowed) == [],
    }
    saved = {k: __import__("os").environ.pop(k, None) for k in ("MEMORY_URL", "CALLER_MEMORY")}
    env = __import__("os").environ
    checks["no MEMORY_URL, no memory"] = memory_url() is None
    env["MEMORY_URL"] = "http://127.0.0.1:8787/"
    checks["MEMORY_URL switches it on"] = memory_url() == "http://127.0.0.1:8787"
    env["CALLER_MEMORY"] = "off"
    checks["CALLER_MEMORY=off wins"] = memory_url() is None
    for k, v in saved.items():
        env.pop(k, None)
        if v is not None:
            env[k] = v

    if args.url:
        checks.update(asyncio.run(through_service(args.url.rstrip("/"))))

    for name, ok in checks.items():
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    failed = [name for name, ok in checks.items() if not ok]
    print(f"\n{len(checks) - len(failed)} of {len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
