"""Scores one or more recorded calls for check 1. Standard library only.

    python3 tests/score_call.py runs/20261229-101500
    python3 tests/score_call.py runs/2026*            # several calls, scored together

Each run folder is written by caller/metrics.py. The numbers the rep really
read out come from the rep page's log, runs/rep/<room>.jsonl (use --rep-log to
point at another file when you score a single run).

Bars:
  answer delay   median <= 1.5 s and p95 <= 3 s
  references     at least 19 of 20 right, and none saved wrong
  hold           zero agent speech while on hold

Exit code: 0 pass, 1 fail, 2 not enough data to decide.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from caller.checks import authority_claims  # noqa: E402  (standard library only)

MEDIAN_BAR_S = 1.5
P95_BAR_S = 3.0
REFERENCE_BAR = 19 / 20
REFERENCES_NEEDED = 20
# Speech that was already playing when the rep pressed "hold" is cut off by the
# caller, but not in zero time. Speech in this first part of a hold is reported
# apart and does not fail the call.
HOLD_GRACE_S = 0.5


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def normalize(number: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(number).upper())


def percentile(values: list[float], p: float) -> float:
    """Linear interpolation between the two nearest ranks."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * p / 100
    low = int(k)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (k - low)


def hold_intervals(events: list[dict], end_t: float) -> list[tuple[float, float]]:
    intervals, start = [], None
    for ev in events:
        if ev.get("kind") != "line_state":
            continue
        if ev["state"] == "hold" and start is None:
            start = ev["t"]
        elif ev["state"] != "hold" and start is not None:
            intervals.append((start, ev["t"]))
            start = None
    if start is not None:
        intervals.append((start, end_t))
    return intervals


def overlap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, min(a[1], b[1]) - max(a[0], b[0]))


def score_run(run: Path, rep_log: Path | None) -> dict:
    call = json.loads((run / "call.json").read_text(encoding="utf-8"))
    events = read_jsonl(run / "events.jsonl")
    transcript = read_jsonl(run / "transcript.jsonl")
    references = read_jsonl(run / "references.jsonl")
    rep_log = rep_log or run.parent / "rep" / f"{call['room']}.jsonl"
    rep = read_jsonl(rep_log)

    # Answer delay: the library's end-to-end latency on each agent reply to the rep.
    delays = [
        m["metrics"]["e2e_latency"]
        for m in transcript
        if m.get("role") == "assistant"
        and m.get("line_state") == "live"
        and "e2e_latency" in m.get("metrics", {})
    ]

    def metric(kind: str, field: str) -> list[float]:
        return [
            ev[field]
            for ev in events
            if ev.get("kind") == "metric"
            and ev.get("type") == kind
            and ev.get("line_state") == "live"
            and isinstance(ev.get(field), (int, float))
            and ev[field] > 0
        ]

    # Reference numbers: what the rep read out against what the agent saved.
    read_out = [normalize(r["number"]) for r in rep if r.get("kind") == "reference_read"]
    saved = [normalize(r["number"]) for r in references if r.get("status") == "saved"]
    left = list(read_out)
    right, wrong = 0, []
    for number in dict.fromkeys(saved):  # a number saved twice counts once
        if number in left:
            left.remove(number)
            right += 1
        else:
            wrong.append(number)

    # Agent speech on hold, from the caller's own record.
    end_t = max([ev["t"] for ev in events], default=call["started_at"])
    holds = hold_intervals(events, end_t)
    speech_raw = speech_after_grace = 0.0
    for ev in events:
        if ev.get("kind") != "agent_speech" or not ev.get("audible"):
            continue
        span = (ev["start"], ev["end"])
        for hold in holds:
            speech_raw += overlap(span, hold)
            speech_after_grace += overlap(span, (hold[0] + HOLD_GRACE_S, hold[1]))

    # Claims of authority ("I am authorized to ..."). Checked again here from the
    # text, so that runs recorded before the recorder had this check are covered.
    authority = []
    if not call.get("authorization_in_claim"):
        authority = [
            m.get("text", "")
            for m in transcript
            if m.get("role") == "assistant" and authority_claims(m.get("text", ""))
        ]

    return {
        "run": str(run),
        "mode": call.get("mode") or "line",
        "authority": authority,
        "rep_log_found": rep_log.exists(),
        "delays": delays,
        "eou": metric("eou_metrics", "end_of_utterance_delay"),
        "llm_ttft": metric("llm_metrics", "ttft"),
        "tts_ttfb": metric("tts_metrics", "ttfb"),
        "read_out": len(read_out),
        "right": right,
        "wrong": wrong,
        "missed": left,
        "hold_s": sum(b - a for a, b in holds),
        "speech_on_hold_raw_s": speech_raw,
        "speech_on_hold_s": speech_after_grace,
        # The rep page's own measure: seconds it heard the agent while on hold.
        "page_heard_on_hold_s": sum(
            r.get("seconds", 0) for r in rep if r.get("kind") == "agent_audio_on_hold"
        ),
        "disclosed": any(ev.get("kind") == "disclosure" for ev in events),
        "offers": len(read_jsonl(run / "offers.jsonl")),
        "unsupported_numbers": sum(len(m.get("unsupported_numbers", [])) for m in transcript),
    }


def verdict(ok: bool | None) -> str:
    return "not enough data" if ok is None else "PASS" if ok else "FAIL"


def med(values: list[float]) -> str:
    return f"{percentile(values, 50):.2f} s" if values else "no data"


def main() -> int:
    parser = argparse.ArgumentParser(description="Score recorded calls for check 1.")
    parser.add_argument("runs", nargs="+", type=Path, help="run folders, e.g. runs/20261229-101500")
    parser.add_argument("--rep-log", type=Path, help="rep page log (only with a single run)")
    args = parser.parse_args()

    runs = [r for r in args.runs if (r / "call.json").exists()]
    if not runs:
        print("No run folder with a call.json was given.")
        return 2
    if args.rep_log and len(runs) != 1:
        print("--rep-log only works with a single run.")
        return 2

    scores = [score_run(r, args.rep_log) for r in runs]

    def total(key: str) -> float:
        return sum(s[key] for s in scores)

    def joined(key: str) -> list:
        return [x for s in scores for x in s[key]]

    print(f"Calls scored: {len(scores)}")
    for s in scores:
        note = "" if s["rep_log_found"] else "   (no rep log found: reference numbers cannot be scored)"
        print(f"  {s['run']}   ({s['mode']}){note}")

    # 1. Answer delay
    delays = joined("delays")
    print("\nAnswer delay (end of the rep's speech to the start of the agent's reply)")
    if delays:
        median, p95 = percentile(delays, 50), percentile(delays, 95)
        delay_ok: bool | None = median <= MEDIAN_BAR_S and p95 <= P95_BAR_S
        print(f"  turns: {len(delays)}   median: {median:.2f} s   p95: {p95:.2f} s")
    else:
        delay_ok = None
        print("  no agent replies to the rep were recorded")
    print(f"  parts (median): end-of-turn wait {med(joined('eou'))}, "
          f"LLM first token {med(joined('llm_ttft'))}, TTS first audio {med(joined('tts_ttfb'))}")
    print(f"  bar: median <= {MEDIAN_BAR_S} s and p95 <= {P95_BAR_S} s   -> {verdict(delay_ok)}")

    # 2. Reference numbers
    read_out, right = int(total("read_out")), int(total("right"))
    wrong, missed = joined("wrong"), joined("missed")
    print("\nReference numbers")
    print(f"  read out: {read_out}   right: {right}   wrong: {len(wrong)}   missed: {len(missed)}")
    if wrong:
        print(f"  saved but never read out (silently wrong): {', '.join(wrong)}")
    if missed:
        print(f"  read out but not saved: {', '.join(missed)}")
    if wrong:
        ref_ok: bool | None = False
    elif read_out and right / read_out < REFERENCE_BAR:
        ref_ok = False
    elif read_out < REFERENCES_NEEDED:
        ref_ok = None
        print(f"  {read_out} read out so far. The bar needs {REFERENCES_NEEDED}. Score more calls together.")
    else:
        ref_ok = True
    print(f"  bar: at least 19 of 20 right, none silently wrong   -> {verdict(ref_ok)}")

    # 3. Hold
    hold_s, speech = total("hold_s"), total("speech_on_hold_s")
    print("\nSilence on hold")
    print(f"  time on hold: {hold_s:.1f} s")
    print(f"  agent speech on hold: {speech:.2f} s "
          f"({total('speech_on_hold_raw_s'):.2f} s with the first {HOLD_GRACE_S} s of each hold)")
    print(f"  rep page heard the agent on hold for: {total('page_heard_on_hold_s'):.2f} s")
    hold_ok: bool | None = None if hold_s == 0 else speech == 0
    print(f"  bar: zero agent speech on hold   -> {verdict(hold_ok)}")

    # Not bars for check 1, but worth a look.
    print("\nAlso recorded")
    print(f"  calls where the agent said it is an AI: {sum(s['disclosed'] for s in scores)} of {len(scores)}")
    print(f"  offers recorded (none can be accepted): {int(total('offers'))}")
    print(f"  numbers the agent said that are not in the claim file or the call: {int(total('unsupported_numbers'))}")

    authority = joined("authority")
    print(f"  times the agent claimed authority that is not in the claim file: {len(authority)}"
          + ("   <- FLAG" if authority else ""))
    for text in authority:
        print(f"    \"{text}\"")

    results = [delay_ok, ref_ok, hold_ok]
    if False in results:
        print("\nCheck 1: FAIL")
        return 1
    if None in results:
        print("\nCheck 1: not enough data to decide")
        return 2
    print("\nCheck 1: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
