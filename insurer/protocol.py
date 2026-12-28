"""Names shared by the caller agent, the insurer phone line and the rep page.

The rep page (insurer/rep/index.html) gets these from the token server's
/config endpoint, so they are written only here.
"""

from __future__ import annotations

import os

# Agent names used for dispatch (the token server asks LiveKit to start the first two).
CALLER_AGENT_NAME = "callback-caller"
INSURER_AGENT_NAME = "callback-insurer"
# The bot that plays the rep when no person is free (insurer/rep_bot.py).
REP_AGENT_NAME = "callback-rep"

# Fixed participant identities in the room.
CALLER_IDENTITY = "caller-agent"
INSURER_IDENTITY = "insurer-line"
REP_IDENTITY = "rep"

# The insurer line publishes its state as a participant attribute.
LINE_STATE_ATTR = "line.state"
STATE_MENU = "menu"  # the phone menu is talking and taking key presses
STATE_HOLD = "hold"  # hold music or silence
STATE_LIVE = "live"  # the rep (a person or the bot) is on the line
LINE_STATES = (STATE_MENU, STATE_HOLD, STATE_LIVE)

# The rep page calls these RPC methods on the insurer line.
RPC_PICKUP = "line.pickup"
RPC_HOLD = "line.hold"

# Key presses sent as a data message (the fallback for DTMF).
KEYPRESS_TOPIC = "callback.keypress"

TRANSPORT_DTMF = "dtmf"
TRANSPORT_DATA = "data"


def keypress_transport() -> str:
    """KEYPRESS_TRANSPORT=dtmf|data. Defaults to dtmf."""
    value = (os.getenv("KEYPRESS_TRANSPORT") or TRANSPORT_DTMF).strip().lower()
    if value not in (TRANSPORT_DTMF, TRANSPORT_DATA):
        raise ValueError(f"KEYPRESS_TRANSPORT must be dtmf or data, got {value!r}")
    return value
