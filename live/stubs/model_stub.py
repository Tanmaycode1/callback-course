"""Tiny local OpenAI-compatible /chat/completions stub. No real model, no key, stdlib only.

Used in Part 5 to stand in for "a model endpoint" so that we can kill it on purpose.

  python model_stub.py --port 18801 --name MAIN
  python model_stub.py --port 18803 --name SCRIPT --tool-script script.json

--tool-script: JSON {"tool": "<tool name>", "arguments": {...}}. The first model call answers with
that one tool call; once a tool result is in the conversation, the stub repeats the tool result back
as its final answer. That makes the "model" a fixed script, so a demo run is deterministic.
"""
import argparse, json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, required=True)
ap.add_argument("--name", default="STUB")
ap.add_argument("--delay-ms", type=int, default=0)
ap.add_argument("--tool-script")
ap.add_argument("--dump-requests")
args = ap.parse_args()
SCRIPT = json.load(open(args.tool_script)) if args.tool_script else None
COUNT = 0


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def decide(body):
    msgs = body.get("messages", [])
    tool_msgs = [m for m in msgs if m.get("role") == "tool"]
    if SCRIPT and not tool_msgs:
        return None, [{"id": "call_1", "type": "function",
                       "function": {"name": SCRIPT["tool"], "arguments": json.dumps(SCRIPT["arguments"])}}]
    if SCRIPT:
        return "TOOL RESULT AS THE MODEL SAW IT:\n" + text_of(tool_msgs[-1].get("content")), None
    users = [m for m in msgs if m.get("role") == "user"]
    last = text_of(users[-1].get("content")) if users else ""
    return f"[{args.name}] answer to: {last}", None


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        sys.stderr.write("%s %s %s\n" % (time.strftime("%H:%M:%S"), args.name, fmt % a))

    def _send(self, code, payload, ctype="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.rstrip("/").endswith("/models"):
            return self._send(200, {"object": "list", "data": [{"id": "stub-model", "object": "model"}]})
        self._send(200, {"ok": True, "name": args.name})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(n) or b"{}")
        global COUNT
        COUNT += 1
        sys.stderr.write("%s %s REQUEST %d received\n" % (time.strftime("%H:%M:%S"), args.name, COUNT))
        sys.stderr.flush()
        if args.dump_requests:
            with open(args.dump_requests, "a") as f:
                f.write(json.dumps({"path": self.path, "stream": body.get("stream"),
                                    "tools": [t.get("function", {}).get("name") for t in body.get("tools", [])],
                                    "tool_schemas": body.get("tools", []),
                                    "roles": [m.get("role") for m in body.get("messages", [])]}) + "\n")
        if args.delay_ms:
            time.sleep(args.delay_ms / 1000)
        content, tool_calls = decide(body)
        msg = {"role": "assistant", "content": content}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        finish = "tool_calls" if tool_calls else "stop"
        base = {"id": "chatcmpl-stub", "created": int(time.time()), "model": body.get("model", "stub-model")}
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if body.get("stream"):
            delta = {"role": "assistant"}
            if content is not None:
                delta["content"] = content
            if tool_calls:
                delta["tool_calls"] = [dict(tc, index=i) for i, tc in enumerate(tool_calls)]
            chunks = [
                dict(base, object="chat.completion.chunk", choices=[{"index": 0, "delta": delta, "finish_reason": None}]),
                dict(base, object="chat.completion.chunk", choices=[{"index": 0, "delta": {}, "finish_reason": finish}], usage=usage),
            ]
            out = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
            return self._send(200, out.encode(), "text/event-stream")
        self._send(200, dict(base, object="chat.completion",
                             choices=[{"index": 0, "message": msg, "finish_reason": finish}], usage=usage))


print(f"{args.name} listening on 127.0.0.1:{args.port}", flush=True)
ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()
