"""The caller's memory between calls.

The memory itself is a small local HTTP service, case/memory-server.ts, that
keeps its records in an Omega Memory store. This file is the caller's side:

  before a call   read what was saved for this claim and turn it into a part
                  of the caller's instructions (CallMemory.read, memory_section)
  after a call    save who said what, every reference number and every offer
                  (CallMemory.write)

Switches, from the environment:

  MEMORY_URL       where the service is, for example http://127.0.0.1:8787.
                   Empty means the caller has no memory.
  CALLER_MEMORY    on | off. Default: on when MEMORY_URL is set. off makes the
                   caller neither read nor write, whatever MEMORY_URL says.

Memory never stops a call. If the service is down or slow, the read gives
nothing, the call goes on without memory, and events.jsonl says so.
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from typing import Any
from urllib.parse import quote

import aiohttp

logger = logging.getLogger("caller.memory")

# The caller waits at most this long for a read. A call must not start late
# because of memory.
READ_TIMEOUT_S = 2.0
# The write happens after the call, while the job shuts down.
WRITE_TIMEOUT_S = 8.0
# How much of the last call's talk goes into the instructions.
MAX_TURNS_IN_PROMPT = 120
MAX_TURN_CHARS = 400


def memory_url() -> str | None:
    """The service's address, or None when the caller runs without memory."""
    url = (os.getenv("MEMORY_URL") or "").strip().rstrip("/")
    switch = (os.getenv("CALLER_MEMORY") or "").strip().lower()
    if not url or switch in ("off", "0", "false", "no"):
        return None
    return url


def day_of(epoch_seconds: float) -> str:
    """'Thursday 31 December 2026', in this machine's time zone."""
    d = datetime.fromtimestamp(epoch_seconds)
    return f"{d:%A} {d.day} {d:%B} {d.year}"


def rep_names(references: list[dict[str, Any]], turns: list[dict[str, Any]]) -> list[str]:
    """Names of the people on the insurer's side, as far as the call gave them.

    From the `said_by` the caller gave when it noted a reference number, and
    from "my name is ..." in what the other side said.
    """
    names: list[str] = []
    for ref in references:
        name = str(ref.get("said_by") or "").strip()
        if name and name.lower() not in ("rep", "the rep", "unknown", "representative"):
            names.append(name)
    for turn in turns:
        if turn.get("who") == "other":
            names += re.findall(r"\bmy name is ([A-Z][a-z]+)\b", str(turn.get("text") or ""))
    seen: dict[str, str] = {}
    for name in names:
        seen.setdefault(name.lower(), name)
    return list(seen.values())


def memory_section(calls: list[dict[str, Any]], *, patient: str, insurer: str, now: float) -> str:
    """The part of the caller's instructions that holds the earlier calls.

    Empty when there is no earlier call.
    """
    calls = [c for c in calls if isinstance(c.get("started_at"), (int, float))]
    if not calls:
        return ""
    lines = [
        "# Earlier calls (your memory)",
        f"You have called {insurer} about this claim before. Below is your own record of those "
        "calls. Code saved it when each call ended.",
        "- These are facts you may state, like the claim file.",
        "- Do not start from zero. If the rep asks whether you called before, or says there is no "
        "record of an earlier call, give the day of that call, the name of the person you spoke "
        "to, and the reference number you were given.",
        "- When the earlier call ended with a next step, such as a promise to call back or a "
        "review, say so and ask what has happened with it.",
        "- Say a reference number from your record one character at a time.",
        '- A number marked "not confirmed" may be wrong. Say that when you use it.',
        f"- An open offer is still not accepted. Only {patient} can accept it.",
        f"Today is {day_of(now)}.",
    ]
    for n, call in enumerate(calls, start=1):
        started = datetime.fromtimestamp(call["started_at"])
        names = [str(x) for x in call.get("rep_names") or []]
        who = " and ".join(names) if names else "a rep whose name you did not get"
        lines.append("")
        lines.append(
            f"## Call {n} of {len(calls)}: {day_of(call['started_at'])}, at {started:%H:%M}. "
            f"You spoke to {who}."
        )
        refs = call.get("references") or []
        lines.append("Reference numbers from that call:" if refs else "No reference number was saved in that call.")
        for ref in refs:
            said_by = ref.get("said_by") or "the rep"
            line = f"- {ref.get('number')} ({ref.get('status')}), read out by {said_by}."
            if ref.get("heard"):
                line += f' What you heard just before: "{ref["heard"]}"'
            lines.append(line)
        offers = call.get("offers") or []
        if offers:
            lines.append("Offers made in that call, still open, not accepted:")
            lines += [f"- {o.get('offer')}" for o in offers]
        # Who said what: only for the last call, and only what was said to a person.
        if n == len(calls):
            turns = [t for t in call.get("turns") or [] if t.get("line_state") in ("live", "", None)]
            if turns:
                lines.append("What was said in that call, in order (REP is the insurer's side, YOU is you):")
                for turn in turns[-MAX_TURNS_IN_PROMPT:]:
                    who_said = "YOU" if turn.get("who") == "agent" else "REP"
                    lines.append(f"{who_said}: {str(turn.get('text') or '')[:MAX_TURN_CHARS]}")
    return "\n".join(lines)


class CallMemory:
    """Reads and writes the memory service for one case. Never raises."""

    def __init__(self, url: str, case_id: str, recorder: Any) -> None:
        self._url = url
        self._case_id = case_id
        self._recorder = recorder

    async def read(self, when: str) -> list[dict[str, Any]] | None:
        """The earlier calls for this case, oldest first. None if the read failed.

        `when` says where in the call the read was made ("call_start",
        "pickup"). The time the caller waited is written to events.jsonl as
        `memory_read`, in milliseconds.
        """
        started = time.perf_counter()
        try:
            timeout = aiohttp.ClientTimeout(total=READ_TIMEOUT_S)
            async with aiohttp.ClientSession(timeout=timeout) as http:
                async with http.get(f"{self._url}/cases/{quote(self._case_id, safe='')}/calls") as response:
                    response.raise_for_status()
                    data = await response.json()
        except Exception as e:
            ms = (time.perf_counter() - started) * 1000
            logger.warning("memory read failed after %.0f ms: %s", ms, e)
            self._recorder.event("memory_read", when=when, ok=False, ms=round(ms, 2), error=str(e)[:200])
            return None
        ms = (time.perf_counter() - started) * 1000
        calls = data.get("calls") or []
        self._recorder.event(
            "memory_read",
            when=when,
            ok=True,
            ms=round(ms, 2),  # the whole trip, as the caller saw it
            server_ms=data.get("server_ms"),  # the store's part of it
            calls=len(calls),
            records=data.get("records"),
        )
        logger.info("memory read (%s): %d earlier calls in %.1f ms", when, len(calls), ms)
        return calls

    async def write(self, call: dict[str, Any]) -> bool:
        """Save one finished call. True when the service says it is saved."""
        started = time.perf_counter()
        try:
            timeout = aiohttp.ClientTimeout(total=WRITE_TIMEOUT_S)
            async with aiohttp.ClientSession(timeout=timeout) as http:
                async with http.post(
                    f"{self._url}/calls", json={"case_id": self._case_id, "call": call}
                ) as response:
                    response.raise_for_status()
                    data = await response.json()
        except Exception as e:
            ms = (time.perf_counter() - started) * 1000
            logger.warning("memory write failed after %.0f ms: %s", ms, e)
            self._recorder.event("memory_write", ok=False, ms=round(ms, 2), error=str(e)[:200])
            return False
        ms = (time.perf_counter() - started) * 1000
        self._recorder.event(
            "memory_write",
            ok=True,
            ms=round(ms, 2),
            server_ms=data.get("server_ms"),
            saved=data.get("saved"),
            already_saved=data.get("already_saved", False),
            records_written=data.get("records_written"),
            records_masked=data.get("records_masked"),
            records_refused=data.get("records_refused"),
            references=len(call.get("references") or []),
            offers=len(call.get("offers") or []),
            turns=len(call.get("turns") or []),
        )
        logger.info("memory write: %s in %.0f ms", data, ms)
        return bool(data.get("saved") or data.get("already_saved"))
