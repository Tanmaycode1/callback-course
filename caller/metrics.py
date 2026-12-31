"""Records one call to runs/<timestamp>/ so tests/score_call.py can score it.

Files written (JSON Lines, one record per line, appended as the call runs):

  call.json          room name, start time, settings and mode (direct or line)
  events.jsonl       line state changes, agent speech, key presses, raw metrics
  transcript.jsonl   every message, with the latency numbers the library attaches
  references.jsonl   every reference number: noted, refused or saved
  offers.jsonl       every offer the rep made (none is ever accepted)
  transcript.txt     the transcript as plain text, written when the call ends
  summary.json       a short summary, written when the call ends

The folder is runs/ in the repo. If that cannot be written (a read-only
sandbox), it is a folder under the system's temp directory, or the one named
in CALLBACK_RUNS_DIR. If nothing can be written, the recorder goes quiet: it
never stops the call.

Field names come from livekit-agents 1.9.7:
  ChatMessage.metrics (llm/chat_context.py, MetricsReport): e2e_latency,
    llm_node_ttft, tts_node_ttfb on assistant messages; end_of_turn_delay,
    transcription_delay on user messages.
  metrics_collected events (metrics/base.py): EOUMetrics.end_of_utterance_delay,
    LLMMetrics.ttft, TTSMetrics.ttfb. The event is marked deprecated in 1.9.7
    but is still emitted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from livekit.agents import (
    AgentSession,
    AgentStateChangedEvent,
    CloseEvent,
    ConversationItemAddedEvent,
    FunctionToolsExecutedEvent,
    MetricsCollectedEvent,
    SpeechCreatedEvent,
    UserInputTranscribedEvent,
)

from caller.checks import authority_claims, has_explicit_authorization

logger = logging.getLogger("caller.recorder")

ROOT = Path(__file__).resolve().parents[1]
RUNS_DIR = ROOT / "runs"


def _writable_run_dir(stamp: str) -> Path | None:
    """The first place a run folder can be made, or None if there is none."""
    places = [RUNS_DIR, Path(tempfile.gettempdir()) / "callback-course-runs"]
    if os.getenv("CALLBACK_RUNS_DIR"):
        places.insert(0, Path(os.environ["CALLBACK_RUNS_DIR"]))
    for place in places:
        run_dir = place / stamp
        try:
            run_dir.mkdir(parents=True, exist_ok=True)
            probe = run_dir / ".write-test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return run_dir
        except OSError as e:
            logger.warning("cannot record the call under %s: %s", place, e)
    return None

# Raw metric events worth keeping, and the fields to keep from each.
_METRIC_FIELDS = {
    "eou_metrics": ("end_of_utterance_delay", "transcription_delay", "speech_id"),
    "llm_metrics": ("ttft", "duration", "cancelled", "speech_id"),
    "tts_metrics": ("ttfb", "duration", "audio_duration", "cancelled", "speech_id"),
}

_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}  # fmt: skip


def normalize_reference(text: str) -> str:
    """'kt 48-213' -> 'KT48213'. Used to compare reference numbers."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def spoken_to_reference(text: str) -> str:
    """Like normalize_reference, but first turns 'four eight' into '48'."""
    words = [_DIGIT_WORDS.get(w, w) for w in re.findall(r"[A-Za-z]+|\d", text.lower())]
    return normalize_reference("".join(words))


def digit_runs(text: str) -> list[str]:
    """Numbers in a text, digits only: '$18,450.00 on 2026-10-03' -> ['1845000', '20261003']."""
    return [re.sub(r"\D", "", m) for m in re.findall(r"\d[\d,./:-]*\d|\d", text)]


def unsupported_numbers(text: str, allowed: set[str]) -> list[str]:
    """Numbers of 3 or more digits in `text` that are not part of any allowed number.

    This is a simple check for invented facts. It only looks at numbers written
    as digits (amounts, dates, IDs), so it can miss things and can flag harmless
    ones. Read the transcript before trusting it.
    """
    bad = []
    for run in digit_runs(text):
        if len(run) < 3:
            continue
        if not any(run in ok for ok in allowed):
            bad.append(run)
    return bad


def _collect_strings(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [s for v in value.values() for s in _collect_strings(v)]
    if isinstance(value, list):
        return [s for v in value for s in _collect_strings(v)]
    return [str(value)]


class CallRecorder:
    def __init__(self, *, room: str, claim: dict[str, Any], settings: dict[str, Any]) -> None:
        self.started_at = time.time()
        stamp = datetime.fromtimestamp(self.started_at).strftime("%Y%m%d-%H%M%S")
        # None when no folder could be made. Every write is then skipped.
        self.dir: Path | None = _writable_run_dir(stamp)
        self.mode: str | None = None

        self.line_state = "menu"
        self._closed = False
        self._speech_started: float | None = None
        self._speech_audible = False
        self._session: AgentSession | None = None
        self._transcript: list[dict[str, Any]] = []
        # For the memory between calls (call_record): the last state of each
        # reference number by its normalized form, and every offer.
        self._references: dict[str, dict[str, Any]] = {}
        self._offers: list[str] = []
        self._counts = {"saved_references": 0, "offers": 0, "unsupported_numbers": 0, "authority_claims": 0}
        # Without an explicit `authorization` field in the claim file, the
        # caller may not say it is authorized (see caller/checks.py).
        self._authorization_in_claim = has_explicit_authorization(claim)

        # Numbers the agent may say: the ones in the claim file, plus any the
        # other side says during the call (added in _on_item).
        facts = {k: v for k, v in claim.items() if k != "rep_notes"}
        self._allowed_numbers = {n for s in _collect_strings(facts) for n in digit_runs(s)}

        self._call = {
            "room": room,
            "claim_id": claim.get("claim_id"),
            "started_at": self.started_at,
            # direct = the other side is an ordinary participant; line = our
            # insurer phone line is in the room. None until it is decided.
            "mode": None,
            "authorization_in_claim": self._authorization_in_claim,
            "settings": settings,
        }
        self._write_json("call.json", self._call)

    # -- writing ---------------------------------------------------------------

    def _write_text(self, name: str, text: str, *, append: bool = False) -> None:
        """Every file write goes through here. A failed write never reaches the call."""
        if self.dir is None:
            return
        try:
            with (self.dir / name).open("a" if append else "w", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:  # a full disk, a folder that went away, ...
            logger.warning("recording stopped: cannot write %s: %s", name, e)
            self.dir = None

    def _write_json(self, name: str, data: Any) -> None:
        self._write_text(name, json.dumps(data, indent=2, default=str))

    def _append(self, name: str, record: dict[str, Any]) -> None:
        record = {"t": time.time(), "line_state": self.line_state, **record}
        self._write_text(name, json.dumps(record, default=str) + "\n", append=True)

    def event(self, kind: str, **data: Any) -> None:
        self._append("events.jsonl", {"kind": kind, **data})

    # -- called by the caller agent -----------------------------------------------

    def set_mode(self, mode: str) -> None:
        """mode: direct | line. Written to call.json."""
        if mode == self.mode:
            return
        previous, self.mode = self.mode, mode
        self._call["mode"] = mode
        self._write_json("call.json", self._call)
        self.event("mode", mode=mode, previous=previous)

    def set_line_state(self, state: str) -> None:
        previous, self.line_state = self.line_state, state
        self.event("line_state", state=state, previous=previous)

    def reference(self, status: str, number: str, said_by: str, **data: Any) -> None:
        """status: noted | refused | saved."""
        if status == "saved":
            self._counts["saved_references"] += 1
        if status in ("noted", "saved"):
            self._allowed_numbers.update(digit_runs(number))
            known = self._references.setdefault(normalize_reference(number), {"heard": ""})
            known.update(
                number=number,
                said_by=said_by,
                # A saved number stays saved if it is noted again later.
                status="confirmed" if status == "saved" or known.get("status") == "confirmed" else "noted",
            )
            if data.get("heard"):
                known["heard"] = data["heard"]
        self._append(
            "references.jsonl",
            {
                "status": status,
                "number": number,
                "normalized": normalize_reference(number),
                "said_by": said_by,
                **data,
            },
        )

    def offer(self, offer: str) -> None:
        self._counts["offers"] += 1
        self._offers.append(offer)
        self._append("offers.jsonl", {"offer": offer, "accepted": False})

    def allow_numbers(self, text: str) -> None:
        """Numbers in `text` are facts the agent may say (used for its memory of earlier calls)."""
        self._allowed_numbers.update(digit_runs(text))

    def call_record(self) -> dict[str, Any]:
        """This call as the memory service takes it: who said what, numbers, offers."""
        return {
            "call_id": self._call["room"],
            "room": self._call["room"],
            "started_at": self.started_at,
            "ended_at": time.time(),
            "mode": self.mode,
            "references": list(self._references.values()),
            "offers": [{"offer": o} for o in self._offers],
            "turns": [
                {
                    "who": "agent" if m["role"] == "assistant" else "other",
                    "text": m["text"],
                    "line_state": m["line_state"],
                }
                for m in self._transcript
                if m["role"] in ("assistant", "user") and m["text"].strip()
            ],
        }

    # -- session events ---------------------------------------------------------

    def attach(self, session: AgentSession) -> None:
        self._session = session
        session.on("conversation_item_added", self._on_item)
        session.on("agent_state_changed", self._on_agent_state)
        session.on("user_input_transcribed", self._on_user_transcript)
        session.on("speech_created", self._on_speech_created)
        session.on("function_tools_executed", self._on_tools)
        session.on("metrics_collected", self._on_metrics)
        session.on("close", self._on_close)

    def _on_item(self, ev: ConversationItemAddedEvent) -> None:
        self.record_item(ev.item)

    def record_item(self, item: Any) -> None:
        """Add one message to the transcript, with the checks on what the agent said."""
        if getattr(item, "type", None) != "message":
            return
        text = item.text_content or ""
        record: dict[str, Any] = {
            "id": item.id,
            "role": item.role,
            "text": text,
            "interrupted": item.interrupted,
            "metrics": dict(item.metrics),
        }
        if item.role == "user":
            self._allowed_numbers.update(digit_runs(text))
        elif item.role == "assistant":
            bad = unsupported_numbers(text, self._allowed_numbers)
            if bad:
                record["unsupported_numbers"] = bad
                self._counts["unsupported_numbers"] += len(bad)
            claims = [] if self._authorization_in_claim else authority_claims(text)
            if claims:
                record["authority_claims"] = claims
                self._counts["authority_claims"] += len(claims)
                self.event("authority_claim", phrases=claims, text=text)
        self._append("transcript.jsonl", record)
        self._transcript.append({"line_state": self.line_state, **record})

    def _on_agent_state(self, ev: AgentStateChangedEvent) -> None:
        if ev.new_state == "speaking" and self._speech_started is None:
            self._speech_started = ev.created_at
            # Not audible when the hold gate has turned the audio output off.
            self._speech_audible = bool(self._session and self._session.output.audio_enabled)
        elif ev.old_state == "speaking" and self._speech_started is not None:
            self._end_speech(ev.created_at)

    def _end_speech(self, end: float) -> None:
        start, self._speech_started = self._speech_started, None
        if start is not None:
            self.event("agent_speech", start=start, end=end, audible=self._speech_audible)

    def _on_user_transcript(self, ev: UserInputTranscribedEvent) -> None:
        # Kept apart from the transcript: this also catches hold messages that
        # never become a chat message.
        if ev.is_final and ev.transcript:
            self.event("heard", text=ev.transcript)

    def _on_speech_created(self, ev: SpeechCreatedEvent) -> None:
        self.event("speech_created", source=ev.source, user_initiated=ev.user_initiated)

    def _on_tools(self, ev: FunctionToolsExecutedEvent) -> None:
        for call, output in ev.zipped():
            self.event(
                "tool",
                name=call.name,
                arguments=call.arguments,
                output=output.output,
                is_error=output.is_error,
            )

    def _on_metrics(self, ev: MetricsCollectedEvent) -> None:
        fields = _METRIC_FIELDS.get(ev.metrics.type)
        if fields is None:
            return
        data = {name: getattr(ev.metrics, name, None) for name in fields}
        self.event("metric", type=ev.metrics.type, **data)

    def _on_close(self, ev: CloseEvent) -> None:
        self.close(reason=str(ev.reason.value))

    # -- end of call -------------------------------------------------------------

    def close(self, reason: str = "shutdown") -> None:
        if self._closed:
            return
        self._closed = True
        now = time.time()
        if self._speech_started is not None:
            self._end_speech(now)
        self.event("call_ended", reason=reason)

        lines = []
        for m in self._transcript:
            who = "AGENT" if m["role"] == "assistant" else "OTHER" if m["role"] == "user" else m["role"]
            lines.append(f"[{m['line_state']}] {who}: {m['text']}")
        self._write_text("transcript.txt", "\n".join(lines) + "\n")

        delays = [
            m["metrics"]["e2e_latency"]
            for m in self._transcript
            if m["role"] == "assistant"
            and m["line_state"] == "live"
            and "e2e_latency" in m["metrics"]
        ]
        self._write_json(
            "summary.json",
            {
                "ended_at": now,
                "duration_s": round(now - self.started_at, 1),
                "close_reason": reason,
                "mode": self.mode,
                "messages": len(self._transcript),
                "answer_delays_live_s": delays,
                **self._counts,
            },
        )
