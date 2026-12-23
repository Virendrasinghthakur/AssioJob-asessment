"""LLM fallback: used only when rules.py cannot understand a message.

The LLM never talks to the customer and never decides a TMS write. It only
turns masked text into the same `Parsed` structure the rules produce.
The real call is added in phase 7; until then this returns None ("no answer"),
and the state machine sends a clarifying question instead.
"""
from datetime import date

from app.agent.outcome import Parsed


async def parse_message(text: str, known_pii: dict, today: date) -> Parsed | None:
    return None
