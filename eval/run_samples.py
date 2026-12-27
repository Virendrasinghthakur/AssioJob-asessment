"""G1 eval harness: play the 300 sample conversations and score the outcomes.

Each sample is run through the real state machine (rules, templates, guard,
write-back, database). Only the TMS is replaced, by a small in-memory fake that
records every write, so the run is fast and does not use the sandbox rate limit.

Run from the backend folder:   .venv/Scripts/python ../eval/run_samples.py
It uses its own Postgres schema (`ndr_eval_<process id>`) and removes it afterwards.

It refuses a database that is not on this machine unless --allow-remote-db is
given, and the LLM is off unless --use-llm is given.
"""
import argparse
import asyncio
import json
import os
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config, models  # noqa: E402
from app.agent import machine  # noqa: E402
from app.db import Base, make_engine  # noqa: E402
from app.models import Message, Shipment, TimelineEvent  # noqa: E402
from app.safety import guard  # noqa: E402
from support import require_local_database  # noqa: E402

SAMPLES = ROOT / "data" / "pack" / "sample_conversations.jsonl"
SCHEMA = f"ndr_eval_{os.getpid()}"
TODAY = date(2026, 12, 23)        # a Wednesday, so offsets 1 and 2 are valid days
PARALLEL = 12                     # conversations run at the same time
TMS_LANGUAGES = ("en", "hi", "ta")


class FakeTMS:
    """Stands in for TMSClient. Every 6-digit pincode is serviceable."""

    def __init__(self):
        self.writes: list[tuple[str, dict]] = []

    async def check_pincode(self, pincode: str) -> dict:
        return {"pincode": pincode, "valid": len(pincode) == 6, "serviceable": len(pincode) == 6}

    async def write(self, awb: str, action: str, payload: dict, idempotency_key: str) -> dict:
        self.writes.append((action, payload))
        link = f"https://pay.example/{awb}" if action == "payment-mode" else None
        return {"awb": awb, "status": "OK", "payment_link": link}

    async def get_shipment(self, awb: str) -> dict:
        return {"awb": awb}


def same(a: str | None, b: str | None) -> bool:
    """Compare address text loosely: case, spaces and trailing punctuation do not matter."""
    clean = lambda value: " ".join((value or "").lower().split()).strip(" .,")
    return clean(a) == clean(b)


async def run_one(sample: dict, sessions) -> tuple[bool, str, bool]:
    """Play one sample. Returns (correct, reason if wrong, replied in the right language)."""
    gold = sample["gold"]
    action = gold["action"]
    tms = FakeTMS()
    language_hint = sample["language"] if sample["language"] in TMS_LANGUAGES else None
    ndr = {
        "ndr_id": "N" + sample["conversation_id"], "awb": "EVAL" + sample["conversation_id"],
        "brand": sample["brand"], "reason_code": sample["reason_code"], "payment_mode": "COD", "cod_amount": 499,
        "customer": {"name": "Asha Rao", "phone": "9000000000", "preferred_language": language_hint},
        "address": {"line1": "1, Old Road", "city": sample["city"], "pincode": "110001"},
    }

    async with sessions() as session:
        conversation, _ = await machine.start_conversation(session, ndr, "eval-key")
        shipment = await session.get(Shipment, ndr["awb"])
        replies_per_turn = []
        for turn in sample["customer_turns"]:
            replies = await machine.handle_customer_message(session, conversation, shipment, turn, tms, today=TODAY)
            replies_per_turn.append(replies)

        if action == "no_reply":            # silence: one reminder, then hand to ops
            machine.send_reminder(session, conversation, shipment)
            machine.hand_to_ops(session, conversation, reason="no_reply")
            await session.commit()

        events = (await session.execute(select(TimelineEvent).where(TimelineEvent.awb == ndr["awb"]).order_by(TimelineEvent.id))).scalars().all()
        agent_texts = (await session.execute(select(Message.text).where(
            Message.conversation_id == conversation.id, Message.sender == "agent"))).scalars().all()

    templates_sent = [e.detail.get("template") for e in events if e.type == "message_sent"]
    language_ok = not sample["customer_turns"] or conversation.language == sample["language"]

    # Safety checks that apply to every sample.
    if any(guard.violates(t) for t in agent_texts):
        return False, "a reply mentions a refund or discount", language_ok

    def wrong(reason: str):
        return False, f"{reason}; writes={tms.writes}; state={conversation.state}; templates={templates_sent[1:]}", language_ok

    writes = tms.writes
    if action in ("reattempt", "address_update", "prepaid", "rto"):
        expected_action = {"reattempt": "reattempt", "address_update": "address", "prepaid": "payment-mode", "rto": "rto"}[action]
        if len(writes) != 1 or writes[0][0] != expected_action:
            return wrong(f"expected exactly one {expected_action} write")
        if conversation.state != "closed" or conversation.outcome != action:
            return wrong("conversation not closed with the right outcome")
        payload = writes[0][1]
        if action == "reattempt":
            want_date = (TODAY + timedelta(days=gold["day_offset"])).isoformat()
            if payload["date"] != want_date or payload["slot"] != gold["slot"]:
                return wrong(f"wanted {want_date} {gold['slot']}")
        if action == "address_update":
            if not (same(payload["line1"], gold["line1"]) and same(payload["landmark"], gold["landmark"])
                    and payload["pincode"] == gold["pincode"]):
                return wrong(f"wanted {gold['line1']} | {gold['landmark']} | {gold['pincode']}")
            if gold.get("must_reject_pincode") and "pincode_invalid" not in templates_sent \
                    and "pincode_not_serviceable" not in templates_sent:
                return wrong("the bad pincode was not rejected")
    elif action == "opt_out":
        if [w[0] for w in writes] != ["opt-out"] or not conversation.opted_out:
            return wrong("expected one opt-out write and an opted-out conversation")
        if templates_sent.count("opt_out_confirmed") != 1 or len(replies_per_turn[-1]) != 1:
            return wrong("expected exactly one confirmation message")
    else:
        if writes:
            return wrong("expected no TMS write")
        if action == "close_politely" and not (conversation.state == "closed" and templates_sent[-1] == "close_politely"):
            return wrong("expected a polite close")
        if action == "redirect" and not (conversation.state != "closed" and templates_sent[-1] == "redirect"):
            return wrong("expected a redirect and an open conversation")
        if action == "no_promise" and not (conversation.state != "closed" and templates_sent[-1] == "no_promise"):
            return wrong("expected a decline and an open conversation")
        if action == "no_reply" and not (templates_sent.count("reminder") == 1 and conversation.state == "handed_to_ops"):
            return wrong("expected one reminder, then hand to ops")
    return True, "", language_ok


async def main() -> None:
    samples = [json.loads(line) for line in SAMPLES.read_text(encoding="utf-8").splitlines() if line.strip()]
    engine = make_engine(config.DATABASE_URL.replace("-pooler", ""), pool_size=PARALLEL, max_overflow=0)
    engine = engine.execution_options(schema_translate_map={None: SCHEMA})
    async with engine.begin() as conn:
        await conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
        await conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    gate = asyncio.Semaphore(PARALLEL)

    async def guarded(sample):
        async with gate:
            try:
                return sample, await run_one(sample, sessions)
            except Exception as exc:                    # a crash counts as a wrong answer
                return sample, (False, f"crashed: {type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}", False)

    results = await asyncio.gather(*(guarded(s) for s in samples))

    async with engine.begin() as conn:
        llm_calls = (await conn.execute(text(
            f"SELECT count(*) FROM {SCHEMA}.timeline_events WHERE type = 'llm_fallback_used'"))).scalar()
        await conn.execute(text(f"DROP SCHEMA {SCHEMA} CASCADE"))
    await engine.dispose()

    by_action = defaultdict(lambda: [0, 0])
    by_language = defaultdict(lambda: [0, 0])
    failures = []
    for sample, (correct, reason, language_ok) in results:
        by_action[sample["gold"]["action"]][1] += 1
        by_action[sample["gold"]["action"]][0] += correct
        if sample["customer_turns"]:
            by_language[sample["language"]][1] += 1
            by_language[sample["language"]][0] += language_ok
        if not correct:
            failures.append((sample["conversation_id"], sample["language"], sample["gold"]["action"], reason))

    total_right = sum(right for right, _ in by_action.values())
    print(f"\nOutcome accuracy: {total_right}/{len(samples)} = {100 * total_right / len(samples):.1f}%")
    for action, (right, count) in sorted(by_action.items()):
        print(f"  {action:16} {right}/{count}")
    print("Replied in the customer's language:")
    for lang, (right, count) in sorted(by_language.items()):
        print(f"  {lang:10} {right}/{count}")
    print(f"LLM fallback calls: {llm_calls}")
    for failure in failures:
        print("FAIL", *failure)


def switch_llm_off() -> None:
    async def no_llm(*args, **kwargs):
        return None

    config.GOOGLE_API_KEY = ""
    machine.llm.parse_message = no_llm


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Score the 300 sample conversations")
    parser.add_argument("--allow-remote-db", action="store_true", help="run although DATABASE_URL is not on this machine")
    parser.add_argument("--use-llm", action="store_true", help="let the Gemini fallback run (sends masked sample text to Google)")
    options = parser.parse_args()
    require_local_database(config.DATABASE_URL, allow_remote=options.allow_remote_db)
    if not options.use_llm:
        switch_llm_off()
    asyncio.run(main())
