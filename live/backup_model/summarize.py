"""Per-turn timing for one `omega eval` run, read from Omega's own outputs.

usage: summarize.py <eval --json output> <eval --trace-out file>
Latency of a turn = timestamp(model.responded) - timestamp(model.requested) in the trace, in ms.
A turn with no model.responded event is printed as NO ANSWER, with the time until the run gave up.
"""
import json, sys
from datetime import datetime

ts = lambda e: datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00"))
trace = json.load(open(sys.argv[2]))
try:
    result = json.load(open(sys.argv[1]))
except Exception as e:  # noqa: BLE001
    result = None
outputs, errors = {}, []
if result:
    for c in result.get("cases", []):
        for t in c.get("turns", []):
            outputs[t.get("runId")] = t.get("output")
            errors.append(t.get("error"))
    print(f"eval status: {result.get('status')}  provider: {result.get('providerLabel')}")
runs, order = {}, []
for e in trace:
    r = e["runId"]
    if e["kind"] == "run.started":
        order.append(r)
    runs.setdefault(r, {}).setdefault(e["kind"], []).append(e)
for i, r in enumerate(order, 1):
    ev = runs[r]
    req = ev.get("model.requested", [None])[0]
    resp = ev.get("model.responded", [None])[-1]
    if req and resp:
        ms = (ts(resp) - ts(req)).total_seconds() * 1000
        out = outputs.get(r) or ""
        who = out.split("]")[0].lstrip("[") if out.startswith("[") else "?"
        print(f"turn {i}: {ms:7.0f} ms  answered by {who}")
    else:
        last = max(ts(x) for xs in ev.values() for x in xs)
        waited = (last - ts(req)).total_seconds() * 1000 if req else 0
        kinds = [k for k in ev if k.startswith("run.") or "error" in k or "fail" in k]
        err = errors[i - 1] if i - 1 < len(errors) else None
        print(f"turn {i}: NO ANSWER  (gave up after {waited:.0f} ms; error reported by omega eval: {err!r}; events: {', '.join(kinds)})")
