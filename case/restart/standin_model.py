#!/usr/bin/env python3
"""Stand-in for "place the call". NOT a real model and NOT a real phone call.

A tiny OpenAI-compatible chat endpoint on 127.0.0.1 only. Omega's worker is pointed at it with
--provider chat-completions --base-url http://127.0.0.1:<port>/v1. Every time Omega really executes
a run, it must ask its model, so every execution shows up here as one request.

The run's input carries an idempotency key ("key=<text>") and optionally "slow=<seconds>".
For each request this server:
  1. appends "ATTEMPT-START" to <dir>/attempts.log
  2. "places the call": if the key is not yet in <dir>/calls-placed.log it appends one line there,
     otherwise it appends to <dir>/duplicates-suppressed.log (the key did its job)
  3. sleeps <slow> seconds (a call that takes a while), appends "ATTEMPT-END", then answers.

usage: standin_model.py <port> <dir>
"""
import json, re, sys, time, threading, os
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]); DIR = sys.argv[2]
os.makedirs(DIR, exist_ok=True)
LOCK = threading.Lock()

def now(): return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
def append(name, line):
    with open(os.path.join(DIR, name), "a") as f: f.write(line + "\n")
def text_of(content):
    if isinstance(content, str): return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "standin-dialer", "object": "model"}]}).encode()
        self.send_response(200); self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("content-length", "0") or 0))
        try: req = json.loads(raw)
        except Exception: req = {}
        users = [text_of(m.get("content")) for m in req.get("messages", []) if m.get("role") == "user"]
        last = users[-1] if users else ""
        k = re.search(r"key=([A-Za-z0-9_.:\-]+)", last); key = k.group(1) if k else "NO-KEY"
        s = re.search(r"slow=(\d+)", last); slow = int(s.group(1)) if s else 0
        append("attempts.log", f"{now()} ATTEMPT-START key={key} slow={slow}")
        with LOCK:
            path = os.path.join(DIR, "calls-placed.log")
            seen = os.path.exists(path) and any(f"key={key} " in l or l.rstrip().endswith(f"key={key}") for l in open(path))
            if seen: append("duplicates-suppressed.log", f"{now()} DUPLICATE-NOT-PLACED key={key}")
            else: append("calls-placed.log", f"{now()} CALL-PLACED key={key}")
        placed = "already placed earlier, not placed again" if seen else "placed"
        time.sleep(slow)
        append("attempts.log", f"{now()} ATTEMPT-END key={key}")
        answer = f"STAND-IN DIALER: call for key={key} {placed}."
        try:
            if req.get("stream"):
                self.send_response(200); self.send_header("content-type", "text/event-stream"); self.end_headers()
                base = {"id": "standin-1", "object": "chat.completion.chunk", "created": int(time.time()), "model": "standin-dialer"}
                for delta, fin in (({"role": "assistant", "content": answer}, None), ({}, "stop")):
                    self.wfile.write(("data: " + json.dumps({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": fin}]}) + "\n\n").encode())
                self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
            else:
                body = json.dumps({"id": "standin-1", "object": "chat.completion", "created": int(time.time()), "model": "standin-dialer",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
                self.send_response(200); self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body))); self.end_headers(); self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            append("attempts.log", f"{now()} CLIENT-GONE key={key} (the worker that asked is no longer listening)")

ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
