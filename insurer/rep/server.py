"""Serves the rep page and mints room tokens. Python standard library plus livekit-api.

  GET  /        the rep page
  GET  /config  names the page needs, and the claim notes for the rep
  GET  /token   a new room name and a token for the rep. The token asks LiveKit
                to start the insurer line and the caller agent in that room.
  POST /log     the page's log (reference numbers read out, hold times).
                Written to runs/rep/<room>.jsonl for tests/score_call.py.

Run:  python insurer/rep/server.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

from livekit import api  # noqa: E402

from insurer import protocol  # noqa: E402
from insurer.brand import INSURER_NAME  # noqa: E402

load_dotenv(ROOT / ".env")

PAGE = Path(__file__).with_name("index.html")
CLAIM_FILE = ROOT / "tests" / "claims" / "claim-001.json"
REP_LOG_DIR = ROOT / "runs" / "rep"
PORT = int(os.getenv("REP_PORT") or "8080")
ROOM_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def make_token(room: str) -> str:
    """A token for the rep. Creating the room also dispatches both agents."""
    return (
        api.AccessToken()  # reads LIVEKIT_API_KEY and LIVEKIT_API_SECRET
        .with_identity(protocol.REP_IDENTITY)
        .with_name("Rep")
        .with_grants(api.VideoGrants(room_join=True, room=room))
        .with_room_config(
            api.RoomConfiguration(
                agents=[
                    api.RoomAgentDispatch(agent_name=protocol.INSURER_AGENT_NAME),
                    api.RoomAgentDispatch(agent_name=protocol.caller_agent_name()),
                ]
            )
        )
        .to_jwt()
    )


def page_config() -> dict:
    claim = json.loads(CLAIM_FILE.read_text(encoding="utf-8"))
    return {
        "insurerName": INSURER_NAME,
        "callerIdentity": protocol.CALLER_IDENTITY,
        "insurerIdentity": protocol.INSURER_IDENTITY,
        "lineStateAttr": protocol.LINE_STATE_ATTR,
        "rpcPickup": protocol.RPC_PICKUP,
        "rpcHold": protocol.RPC_HOLD,
        "claim": claim,
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data).encode("utf-8"), "application/json")

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif path == "/config":
            self._json(200, page_config())
        elif path == "/token":
            url = os.getenv("LIVEKIT_URL")
            if not url or not os.getenv("LIVEKIT_API_KEY") or not os.getenv("LIVEKIT_API_SECRET"):
                self._json(500, {"error": "Fill in LIVEKIT_URL, LIVEKIT_API_KEY and LIVEKIT_API_SECRET in .env"})
                return
            room = time.strftime("callback-%Y%m%d-%H%M%S")
            self._json(200, {"url": url, "room": room, "token": make_token(room)})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/log":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            record = json.loads(self.rfile.read(min(length, 65536)))
            room = str(record.get("room", ""))
            if not isinstance(record, dict) or not ROOM_RE.match(room):
                raise ValueError("bad record")
        except (ValueError, AttributeError):
            self._json(400, {"error": "bad request"})
            return
        REP_LOG_DIR.mkdir(parents=True, exist_ok=True)
        record["server_t"] = time.time()
        with (REP_LOG_DIR / f"{room}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
        self._json(200, {"ok": True})

    def log_message(self, fmt: str, *args: object) -> None:
        # Keep the terminal quiet, and never print query strings or tokens.
        pass


def main() -> None:
    # Local only: the token endpoint has no login.
    httpd = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Rep page: http://localhost:{PORT}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
