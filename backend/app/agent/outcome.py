"""The structured result of reading one customer message.

rules.py produces it first; llm.py produces the same shape as a fallback.
The state machine (machine.py) is the only code that acts on it.
"""
from dataclasses import dataclass

INTENTS = (
    "opt_out",          # STOP
    "reattempt",        # wants delivery again (day and/or slot may be missing)
    "address_update",   # gave address parts (any of line1, landmark, pincode)
    "prepaid",          # wants to pay online
    "rto",              # does not want it / never ordered
    "abuse",
    "off_topic",
    "promise_request",  # asks for a discount, refund, cashback or free delivery
    "confirm",          # yes
    "deny",             # no
    "unclear",
)
SLOTS = ("morning", "afternoon", "evening")


@dataclass
class Parsed:
    intent: str = "unclear"
    day_offset: int | None = None    # 0 = today, 1 = tomorrow, 2 = day after ... (IST)
    slot: str | None = None          # one of SLOTS
    line1: str | None = None         # house / flat number and street
    landmark: str | None = None      # without the leading "near"
    pincode: str | None = None       # digits exactly as the customer typed them (may be invalid)
