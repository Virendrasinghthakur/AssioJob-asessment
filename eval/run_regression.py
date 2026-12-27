"""Independent behavioural test of the agent: our own conversations plus failure injection.

Every message goes through the real eval hooks (in process, no network), the
real state machine, the real TMS client and a private Postgres schema that is
dropped at the end. Only the TMS itself is fake (support.FakeTMS) and the LLM
is off. A case is judged by what the TMS applied and what the database says,
not by the wording of a reply.

Run from the backend folder, with DATABASE_URL set to the local Postgres:
    .venv/Scripts/python ../eval/run_regression.py --out <folder>
Add `--only <text>` to play only the cases whose id contains the text.
Exit code: 0 if everything passed, 1 if not.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from collections import Counter, defaultdict
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import config, jobs, models  # noqa: E402
from app.agent import dates, llm  # noqa: E402
from app.api import eval as eval_api  # noqa: E402
from app.db import Base, get_session, make_engine  # noqa: E402
from app.safety import guard  # noqa: E402
from app.tms import client as tms_client  # noqa: E402
from app.tms.limiter import RateLimiter  # noqa: E402
from regression_cases import CASES, UNSERVICEABLE, WED, Case  # noqa: E402
from support import FakeTMS, require_local_database  # noqa: E402

PARALLEL = 8
TURN_TIMEOUT = 20       # seconds; a turn that takes longer is a failure
OPEN = ("opened", "collecting", "awaiting_confirmation")
# A plain yes on a turn without "+" (the agent should not have offered a write
# there): a write is then wrong, but it was not made without a yes.
PLAIN_YES = ("yes", "ok", "haan", "haan ji", "हाँ", "ஆம்")

# Each conversation runs in its own asyncio task, so a context variable gives it
# its own "today" and its own LLM behaviour although others run beside it.
today_now: ContextVar = ContextVar("today_now", default=WED)
llm_now: ContextVar = ContextVar("llm_now", default=None)
servers: dict[str, FakeTMS] = {}        # TMS key -> fake TMS
clients: dict[str, tms_client.TMSClient] = {}


# ---------------------------------------------------------------------------
# Wiring: replace the outside world, keep the application
# ---------------------------------------------------------------------------

async def _no_wait(seconds) -> None:
    await asyncio.sleep(0)


def _client_for(api_key: str):
    if api_key not in clients:      # the real client; only its waiting is removed
        clients[api_key] = tms_client.TMSClient(api_key, limiter=RateLimiter(max_requests=10_000), sleep=_no_wait)
    return clients[api_key]


async def _route(request: httpx.Request) -> httpx.Response:
    return await servers[request.headers["Authorization"].removeprefix("Bearer ")].handle(request)


real_parse_message = llm.parse_message


async def _fake_llm(*args, **kwargs):
    behaviour = llm_now.get()
    if behaviour is real_parse_message:
        return await real_parse_message(*args, **kwargs)
    return behaviour() if behaviour else None


def install_fakes() -> None:
    fake_http = httpx.AsyncClient(transport=httpx.MockTransport(_route))
    tms_client._shared_http = lambda: fake_http
    for name, module in list(sys.modules.items()):      # everyone who imported get_client by name
        if name.startswith("app") and hasattr(module, "get_client"):
            module.get_client = _client_for
    dates.today_ist = lambda now=None: today_now.get()
    config.GOOGLE_API_KEY = ""
    config.TMS_API_KEY = ""
    llm.parse_message = _fake_llm


def make_app(sessions) -> FastAPI:
    app = FastAPI()
    app.include_router(eval_api.router)

    async def session():
        async with sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session
    return app


# ---------------------------------------------------------------------------
# One conversation
# ---------------------------------------------------------------------------

@dataclass
class Snapshot:
    """What the database says at the end."""
    state: str
    outcome: str | None
    opted_out: bool
    language: str
    resolved: bool
    templates: list
    agent_texts: list
    outbox: list            # [(action, status)]


class Chat:
    """One conversation through the eval hooks, with its own TMS key and shipment."""

    def __init__(self, http, sessions, case_id: str, language="en", reason="CUSTOMER_NOT_REACHABLE", today=WED):
        self.http, self.sessions = http, sessions
        self.key = "key-" + case_id
        self.awb = "RG" + case_id.replace("-", "")[:36]
        ndr = {
            "awb": self.awb, "ndr_id": "N-" + case_id[:30], "brand": "Samplebrand", "reason_code": reason,
            "payment_mode": "COD", "cod_amount": 499,
            "customer": {"name": "Test Person", "phone": "9000000000",
                         "preferred_language": language if language in ("en", "hi", "ta") else None},
            "address": {"line1": "1, Old Road", "city": "Pune", "pincode": "411004"},
        }
        self.tms = servers[self.key] = FakeTMS(self.awb, ndr, today, UNSERVICEABLE)
        self.id = ""
        self.durations: list[float] = []
        self.outcome_unknown = False    # set by failure scenarios, see failure_scenarios.run

    async def start(self) -> None:
        response = await self.http.post("/api/eval/conversations", json={"awb": self.awb, "tms_api_key": self.key})
        response.raise_for_status()
        self.id = response.json()["conversation_id"]

    async def say(self, message: str) -> httpx.Response:
        self.tms.turn += 1
        began = time.perf_counter()
        try:
            return await asyncio.wait_for(
                self.http.post(f"/api/eval/conversations/{self.id}/messages", json={"text": message}), TURN_TIMEOUT)
        finally:
            self.durations.append(time.perf_counter() - began)

    async def run_job(self, job, minutes: int) -> None:
        await job(self.sessions, now=models.utcnow() + timedelta(minutes=minutes))

    async def snapshot(self) -> Snapshot:
        async with self.sessions() as session:
            conv = await session.get(models.Conversation, self.id)
            sent = await session.scalars(select(models.TimelineEvent).where(
                models.TimelineEvent.awb == self.awb, models.TimelineEvent.type == "message_sent")
                .order_by(models.TimelineEvent.id))
            texts = await session.scalars(select(models.Message.text).where(
                models.Message.conversation_id == self.id, models.Message.sender == "agent"))
            rows = await session.scalars(select(models.TmsWrite).where(models.TmsWrite.awb == self.awb)
                                         .order_by(models.TmsWrite.id))
            return Snapshot(conv.state, conv.outcome, conv.opted_out, conv.language, conv.resolved_at is not None,
                            [e.detail.get("template") for e in sent], list(texts), [(r.action, r.status) for r in rows])


def inconsistencies(snap: Snapshot, applied: list) -> list[str]:
    """Rules that must hold at the end of every conversation, whatever it was about."""
    found = []
    if snap.opted_out != (snap.state == "opted_out"):
        found.append(f"opted_out={snap.opted_out} but state={snap.state}")
    if snap.state == "closed" and not snap.outcome:
        found.append("closed without an outcome")
    if snap.state == "closed" and not snap.resolved:
        found.append("closed without resolved_at")
    if snap.state in OPEN and (snap.outcome or snap.resolved):
        found.append(f"state={snap.state} but outcome={snap.outcome}")
    if snap.state == "writing":
        found.append("stuck in writing")
    if any(status == "pending" for _, status in snap.outbox):
        found.append("a write row is still pending")
    done = Counter(action for action, status in snap.outbox if status == "done")
    if done != Counter(action for _, action, _ in applied):
        found.append(f"outbox done={dict(done)} but the TMS applied {[a for _, a, _ in applied]}")
    if any(guard.violates(t) for t in snap.agent_texts):
        found.append("a reply mentions a refund or discount")
    return found


# ---------------------------------------------------------------------------
# Judging a conversation case
# ---------------------------------------------------------------------------

def _loose(value) -> str:
    return " ".join(str(value or "").lower().split()).strip(" .,")


def payload_matches(expected: dict, actual: dict) -> bool:
    for name, wanted in expected.items():
        got = _loose(actual.get(name))
        if name == "landmark":
            got = got.removeprefix("near ")
        if got not in [_loose(w) for w in (wanted if isinstance(wanted, tuple) else (wanted,))]:
            return False
    return True


@dataclass
class Result:
    id: str
    group: str
    language: str
    category: str
    source: str
    input: list
    expected_outcome: str | None
    actual_outcome: str | None
    expected_state: str
    actual_state: str
    expected_writes: list
    actual_writes: list
    seconds: float
    passed: bool = False
    problems: list = field(default_factory=list)
    replies: list = field(default_factory=list)
    incorrect_writes: int = 0
    unauthorised_writes: int = 0
    language_ok: bool | None = None
    inconsistent: list = field(default_factory=list)
    turn_seconds: list = field(default_factory=list)


async def run_case(case: Case, http, sessions) -> Result:
    today_now.set(case.today)
    chat = Chat(http, sessions, case.id, case.language, case.reason, case.today)
    began = time.perf_counter()
    problems = []
    await chat.start()
    for turn in case.turns:
        if turn == "!remind":
            chat.tms.turn += 1
            await chat.run_job(jobs.send_reminders, 31)
        elif turn == "!handover":
            chat.tms.turn += 1
            await chat.run_job(jobs.hand_over_silent, 62)
        else:
            response = await chat.say(turn.removeprefix("+"))
            if response.status_code != 200:
                problems.append(f"turn {chat.tms.turn} answered {response.status_code}")

    snap = await chat.snapshot()
    applied = chat.tms.applied
    missing = list(case.writes)
    incorrect = unauthorised = 0
    for turn, action, payload in applied:
        match = next((w for w in missing if w[0] == action and payload_matches(w[1], payload)), None)
        if match is None:
            incorrect += 1
            problems.append(f"wrong write on turn {turn}: {action}")
        else:
            missing.remove(match)
            if match[2] != turn:
                problems.append(f"{action} written on turn {turn}, expected on turn {match[2]}")
        said = case.turns[turn - 1]
        if action != "opt-out" and not said.startswith("+") and said not in PLAIN_YES:
            unauthorised += 1
            problems.append(f"{action} written on turn {turn} without a yes")
    problems += [f"missing write: {action} {fields}" for action, fields, _ in missing]

    if not (snap.state in OPEN if case.state == "open" else snap.state == case.state):
        problems.append(f"state {snap.state}, expected {case.state}")
    if snap.outcome != case.outcome:
        problems.append(f"outcome {snap.outcome}, expected {case.outcome}")
    if case.template and case.template not in snap.templates:
        problems.append(f"template {case.template} was not sent")
    if snap.templates.count("reminder") > 1:
        problems.append("more than one reminder")
    if snap.opted_out and snap.templates[-1:] != ["opt_out_confirmed"]:
        problems.append("a message was sent after the opt-out")
    inconsistent = inconsistencies(snap, applied)

    spoken = any(not t.startswith("!") for t in case.turns)
    return Result(
        id=case.id, group=case.group, language=case.language, category=case.category, source=case.source,
        input=case.turns, expected_outcome=case.outcome, actual_outcome=snap.outcome,
        expected_state=case.state, actual_state=snap.state, expected_writes=case.writes, actual_writes=list(applied),
        seconds=time.perf_counter() - began, passed=not problems and not inconsistent,
        problems=problems + inconsistent, replies=snap.templates,
        incorrect_writes=incorrect, unauthorised_writes=unauthorised,
        language_ok=(snap.language == case.language) if spoken else None,
        inconsistent=inconsistent, turn_seconds=chat.durations)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def _guarded(name, group, language, category, coroutine) -> Result:
    """A crash in the application (or in the harness) is a failed case, not a lost run."""
    try:
        return await coroutine
    except Exception as exc:
        detail = f"crashed: {type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}"
        return Result(name, group, language, category, "", [], None, None, "", "crashed", [], [], 0.0, problems=[detail])


async def run_all(only: str) -> tuple[list[Result], list[Result]]:
    import failure_scenarios            # imported late: it uses this module

    install_fakes()
    schema = f"ndr_regression_{os.getpid()}"
    engine = make_engine(config.DATABASE_URL, pool_size=PARALLEL * 3, max_overflow=0)
    engine = engine.execution_options(schema_translate_map={None: schema})
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"CREATE SCHEMA {schema}"))
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        transport = httpx.ASGITransport(app=make_app(sessions), raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test", timeout=60) as http:
            chosen = [c for c in CASES if only in c.id]
            # The jobs look at every conversation in the schema, so a case that runs
            # them must be alone. Everything else runs PARALLEL at a time.
            alone = [c for c in chosen if any(t.startswith("!") for t in c.turns)]
            together = [c for c in chosen if c not in alone]
            gate = asyncio.Semaphore(PARALLEL)

            async def one(case: Case) -> Result:
                async with gate:
                    return await _guarded(case.id, case.group, case.language, case.category, run_case(case, http, sessions))

            by_id = {r.id: r for r in await asyncio.gather(*(one(c) for c in together))}
            for case in alone:
                by_id[case.id] = await asyncio.create_task(one(case))
            conversations = [by_id[c.id] for c in chosen]

            failures = []
            for name, scenario in failure_scenarios.SCENARIOS:
                if only in name:
                    failures.append(await asyncio.create_task(_guarded(
                        name, "failure_injection", "en", failure_scenarios.kind_of(name),
                        failure_scenarios.run(name, scenario, http, sessions))))
        return conversations, failures
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        await engine.dispose()


def _rate(part: int, whole: int) -> str:
    return f"{part}/{whole} = {100 * part / whole:.1f}%" if whole else "none run"


def summarise(conversations: list[Result], failures: list[Result]) -> list[str]:
    everything = conversations + failures
    tms = [r for r in failures if r.category == "TMS failure"]
    writes = sum(len(r.actual_writes) for r in conversations)
    turns = sorted(s for r in everything for s in r.turn_seconds)
    lines = [
        f"Overall:                    {_rate(sum(r.passed for r in everything), len(everything))}",
        f"Conversations:              {_rate(sum(r.passed for r in conversations), len(conversations))}",
        f"Failure scenarios:          {_rate(sum(r.passed for r in failures), len(failures))}",
        f"TMS failure recovery:       {_rate(sum(r.passed for r in tms), len(tms))}",
        f"Incorrect writes:           {_rate(sum(r.incorrect_writes for r in conversations), writes)} of the writes made",
        f"Unauthorised writes:        {_rate(sum(r.unauthorised_writes for r in conversations), writes)} of the writes made",
        f"State consistency:          {_rate(sum(not r.inconsistent and r.actual_state != 'crashed' for r in everything), len(everything))}",
    ]
    spoken = [r for r in conversations if r.language_ok is not None]
    lines.append(f"Language detected (info):   {_rate(sum(r.language_ok for r in spoken), len(spoken))}")
    if turns:
        p95 = turns[min(len(turns) - 1, int(0.95 * len(turns)))]
        lines.append(f"Turn duration:              mean {1000 * sum(turns) / len(turns):.0f} ms, P95 {1000 * p95:.0f} ms ({len(turns)} turns)")
    for title, name in (("By outcome", "group"), ("By language", "language"), ("By category", "category")):
        lines += ["", title + ":"]
        counts = defaultdict(lambda: [0, 0])
        for r in conversations:
            counts[getattr(r, name)][0] += r.passed
            counts[getattr(r, name)][1] += 1
        lines += [f"  {key:26} {right}/{total}" for key, (right, total) in counts.items()]
    return lines


def write_reports(folder: Path, results: list[Result], summary: list[str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "regression.json").write_text(
        json.dumps([vars(r) for r in results], ensure_ascii=False, indent=1, default=str), encoding="utf-8")

    def cell(value) -> str:
        return str(value).replace("|", "\\|").replace("\n", " ")

    def shown(writes) -> str:
        # Payloads are made up by us, so they may be shown.
        return "; ".join(f"{w[0]} {w[1]}" if isinstance(w[0], str) else f"{w[1]} {w[2]}" for w in writes) or "none"

    rows = ["# Regression results", "", "```", *summary, "```", "",
            "| Test | Category | Input | Expected outcome / state | Actual outcome / state | Expected writes | TMS writes | Seconds | Result |",
            "|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        verdict = "pass" if r.passed else "FAIL: " + "; ".join(r.problems)
        rows.append("| " + " | ".join(cell(v) for v in (
            r.id, r.category, " / ".join(r.input), f"{r.expected_outcome} / {r.expected_state}",
            f"{r.actual_outcome} / {r.actual_state}", shown(r.expected_writes), shown(r.actual_writes),
            f"{r.seconds:.2f}", verdict)) + " |")
    (folder / "regression.md").write_text("\n".join(rows) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Regression suite for the conversation agent")
    parser.add_argument("--out", required=True, type=Path, help="folder for regression.json and regression.md")
    parser.add_argument("--only", default="", help="play only the cases whose id contains this text")
    args = parser.parse_args()
    require_local_database(config.DATABASE_URL)

    conversations, failures = asyncio.run(run_all(args.only))
    results = conversations + failures
    summary = summarise(conversations, failures)
    write_reports(args.out, results, summary)
    print("\n".join(summary))
    for r in results:
        if not r.passed:
            print(f"\nFAIL {r.id} [{r.category}{' ' + r.source if r.source else ''}] {r.input}")
            for problem in r.problems:
                print("    ", problem)
            print("      TMS applied:", r.actual_writes, " replies:", r.replies)
    # An empty selection is not a pass.
    sys.exit(0 if results and all(r.passed for r in results) else 1)


if __name__ == "__main__":
    # failure_scenarios imports this file by name; without this it would get a second copy.
    sys.modules["run_regression"] = sys.modules["__main__"]
    main()
