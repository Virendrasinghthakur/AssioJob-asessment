"""Failure injection: what the agent does when the TMS, the LLM or the process fails.

Each scenario is an async function (chat, check). `check(condition, text)`
records a problem when the condition is false. They run one after the other
through the same hooks and database as the conversations (see run_regression.py).
"""
import asyncio
import inspect
import time

from app import config, jobs, models
from app.agent import llm
from app.agent.outcome import Parsed
from run_regression import WED, Chat, Result, inconsistencies, llm_now, real_parse_message, today_now

SCENARIOS: list = []


def kind_of(name: str) -> str:
    """The summary counts TMS failures apart from the other scenarios."""
    if name.startswith("failure-llm"):
        return "LLM failure"
    if "same-time" in name or "is-running" in name:
        return "concurrency"
    return "TMS failure"


SUCCESS = ("done_reattempt", "done_address", "done_prepaid", "done_rto")


def scenario(function):
    SCENARIOS.append(("failure-" + function.__name__.replace("_", "-"), function))
    return function


async def run(name: str, function, http, sessions) -> Result:
    today_now.set(WED)
    chat = Chat(http, sessions, name.removeprefix("failure-"))
    problems: list[str] = []
    began = time.perf_counter()

    def check(condition, text: str) -> None:
        if not condition:
            problems.append(text)

    await chat.start()
    await function(chat, check)
    snap = await chat.snapshot()
    broken = inconsistencies(snap, chat.tms.applied)
    if chat.outcome_unknown:
        # The process died or could not find out what the TMS did. The outbox row
        # then says "pending" or "failed" by design; it is the evidence, not a fault.
        broken = [b for b in broken if not b.startswith(("outbox done", "a write row is still pending"))]
    return Result(
        id=name, group="failure_injection", language="en", category=kind_of(name), source="",
        input=[(function.__doc__ or "").strip()], expected_outcome="see description", actual_outcome=snap.outcome,
        expected_state="see description", actual_state=snap.state, expected_writes=[],
        actual_writes=list(chat.tms.applied), seconds=time.perf_counter() - began,
        passed=not problems and not broken, problems=problems + broken, replies=snap.templates,
        inconsistent=broken, turn_seconds=chat.durations)


# ---------------------------------------------------------------------------
# A confirmed re-attempt while the TMS misbehaves
# ---------------------------------------------------------------------------

async def _confirm(chat, mode: str, reads_down=False):
    await chat.say("tomorrow morning")
    chat.tms.mode, chat.tms.reads_down = mode, reads_down
    response = await chat.say("yes")
    return response, await chat.snapshot()


def _handed_over_honestly(check, response, snap) -> None:
    check(response.status_code == 200, f"the hook answered {response.status_code}")
    check(snap.state == "handed_to_ops", f"state {snap.state}, expected handed_to_ops")
    check("write_failed" in snap.templates, "the customer was not told that it failed")
    check(not set(snap.templates) & set(SUCCESS), "success was claimed")


@scenario
async def write_rejected_4xx(chat, check):
    """The TMS answers 422 to a confirmed write: not retried, no success claimed, desk takes over."""
    response, snap = await _confirm(chat, "reject")
    _handed_over_honestly(check, response, snap)
    check(chat.tms.attempts == 1, f"a 4xx was sent {chat.tms.attempts} times")


@scenario
async def write_5xx_then_works(chat, check):
    """Two 503 answers, then success: exactly one change, conversation closed."""
    _, snap = await _confirm(chat, "flaky")
    check((snap.state, snap.outcome) == ("closed", "reattempt"), f"{snap.state}/{snap.outcome}")
    check(len(chat.tms.applied) == 1, f"{len(chat.tms.applied)} changes")


@scenario
async def write_5xx_until_unavailable(chat, check):
    """503 on every try: nothing applied, no success claimed, desk takes over."""
    response, snap = await _confirm(chat, "down")
    _handed_over_honestly(check, response, snap)
    check(not chat.tms.applied, "something was applied")


@scenario
async def write_applied_answer_lost_once(chat, check):
    """The first answer is lost: the retry has the same key, so there is one change."""
    _, snap = await _confirm(chat, "lost_once")
    check((snap.state, snap.outcome) == ("closed", "reattempt"), f"{snap.state}/{snap.outcome}")
    check(len(chat.tms.applied) == 1, f"{len(chat.tms.applied)} changes")


@scenario
async def write_applied_answer_always_lost(chat, check):
    """Every answer is lost: reading the shipment back shows the change, so it is a success."""
    _, snap = await _confirm(chat, "lost")
    check((snap.state, snap.outcome) == ("closed", "reattempt"), f"{snap.state}/{snap.outcome}")
    check(len(chat.tms.applied) == 1, f"{len(chat.tms.applied)} changes")
    check(snap.outbox == [("reattempt", "done")], f"outbox {snap.outbox}")


@scenario
async def write_lost_and_read_back_down(chat, check):
    """Applied, all answers lost, and the shipment cannot be read either: no success claimed."""
    chat.outcome_unknown = True
    response, snap = await _confirm(chat, "lost", reads_down=True)
    _handed_over_honestly(check, response, snap)
    check(len(chat.tms.applied) == 1, f"{len(chat.tms.applied)} changes")


@scenario
async def write_timeout_not_applied(chat, check):
    """Every try times out and nothing was applied: the read-back shows that, desk takes over."""
    response, snap = await _confirm(chat, "timeout")
    _handed_over_honestly(check, response, snap)
    check(not chat.tms.applied, "something was applied")


@scenario
async def write_unexpected_exception(chat, check):
    """An error nobody planned for during a confirmed write: desk takes over, no success claimed."""
    chat.outcome_unknown = True
    response, snap = await _confirm(chat, "crash")
    _handed_over_honestly(check, response, snap)


@scenario
async def yes_again_after_failed_write(chat, check):
    """The write failed and the desk has it. A second yes, with the TMS back, must not write behind the desk's back."""
    await _confirm(chat, "down")
    chat.tms.mode = "ok"
    await chat.say("yes")
    snap = await chat.snapshot()
    check(snap.state == "handed_to_ops", f"state {snap.state}")
    check(not chat.tms.applied, "written although the desk has the chat")


@scenario
async def pincode_refused_at_the_write(chat, check):
    """The pincode check cannot answer and the write says NOT_SERVICEABLE: ask again, then write once."""
    chat.tms.reads_down = True
    await chat.say("New address: House 9, Maple Road, near Central Bank, 999999")
    await chat.say("yes")
    snap = await chat.snapshot()
    check(snap.state == "collecting" and "pincode_not_serviceable" in snap.templates, f"{snap.state} {snap.templates}")
    chat.tms.reads_down = False
    await chat.say("560041")
    await chat.say("yes")
    snap = await chat.snapshot()
    check((snap.state, snap.outcome) == ("closed", "address_update"), f"{snap.state}/{snap.outcome}")
    check([p.get("pincode") for _, _, p in chat.tms.applied] == ["560041"], "the wrong address was applied")


@scenario
async def tms_says_opted_out(chat, check):
    """The TMS answers 409 OPTED_OUT to a confirmed write: the customer is opted out here too, in silence."""
    await chat.say("tomorrow morning")
    chat.tms.shipment["opted_out"] = True
    await chat.say("yes")
    before = await chat.snapshot()
    check(before.opted_out, "not opted out")
    await _no_message_from_jobs(chat, check)


# ---------------------------------------------------------------------------
# The request is cancelled during the write (restart, client gone)
# ---------------------------------------------------------------------------

async def _cancel_during(chat, message: str) -> None:
    chat.tms.mode = "hang"
    turn = asyncio.create_task(chat.say(message))
    await asyncio.wait_for(chat.tms.hanging.wait(), 10)
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)
    await asyncio.sleep(0.2)
    chat.tms.mode = "ok"
    chat.tms.release.set()          # if the application shielded the write, let it finish
    await asyncio.sleep(0.3)


@scenario
async def cancelled_write_then_yes_again(chat, check):
    """A confirmed write is cancelled half-way; the customer says yes again: at most one change, and an honest state."""
    await chat.say("tomorrow morning")
    await _cancel_during(chat, "yes")
    check(not set((await chat.snapshot()).templates) & set(SUCCESS) or chat.tms.applied, "success claimed for nothing")
    await chat.say("yes")
    snap = await chat.snapshot()
    check(len(chat.tms.applied) <= 1, f"{len(chat.tms.applied)} changes")
    check(snap.state in ("closed", "handed_to_ops"), f"state {snap.state}")
    check((snap.state == "closed") <= bool(chat.tms.applied), "closed although nothing was written")


@scenario
async def cancelled_write_then_silence(chat, check):
    """A confirmed write is cancelled and the customer says nothing more: the desk must get the chat."""
    chat.outcome_unknown = True
    await chat.say("tomorrow morning")
    await _cancel_during(chat, "yes")
    await chat.run_job(jobs.hand_over_interrupted_writes, 6)
    snap = await chat.snapshot()
    check(snap.state in ("handed_to_ops", "closed"), f"state {snap.state}")
    check((snap.state == "closed") <= bool(chat.tms.applied), "closed although nothing was written")


# ---------------------------------------------------------------------------
# STOP while the TMS fails: never a message again, whatever happened
# ---------------------------------------------------------------------------

async def _no_message_from_jobs(chat, check) -> None:
    before = len((await chat.snapshot()).agent_texts)
    await chat.run_job(jobs.send_reminders, 31)
    await chat.run_job(jobs.hand_over_silent, 95)
    await chat.run_job(jobs.hand_over_interrupted_writes, 95)
    after = await chat.snapshot()
    check(len(after.agent_texts) == before, f"messaged after the opt-out: {after.templates}")


async def _stopped(chat, check) -> None:
    snap = await chat.snapshot()
    check(snap.opted_out and snap.state == "opted_out", f"opted_out={snap.opted_out}, state={snap.state}")
    await _no_message_from_jobs(chat, check)


def _stop_scenario(mode: str, description: str, reads_down=False) -> None:
    async def function(chat, check):
        await chat.say("tomorrow morning")
        chat.tms.mode, chat.tms.reads_down = mode, reads_down
        chat.outcome_unknown = reads_down or mode == "crash"
        response = await chat.say("STOP")
        check(response.status_code == 200, f"the hook answered {response.status_code}")
        await _stopped(chat, check)

    function.__name__ = f"stop_while_tms_{mode}" + ("_blind" if reads_down else "")
    function.__doc__ = f"STOP while {description}: opted out at once, and no job ever sends anything."
    scenario(function)


_stop_scenario("reject", "the TMS answers 4xx")
_stop_scenario("down", "the TMS answers 503 on every try", reads_down=True)
_stop_scenario("lost", "the opt-out is applied but every answer is lost")
_stop_scenario("lost", "the answers are lost and the shipment cannot be read", reads_down=True)
_stop_scenario("timeout", "every try times out")
_stop_scenario("crash", "an unexpected error happens in the TMS call")


@scenario
async def stop_cancelled_during_the_call(chat, check):
    """STOP is cancelled while the TMS call is open (a restart): opted out anyway, no job ever sends anything."""
    chat.outcome_unknown = True
    await _cancel_during(chat, "STOP")
    snap = await chat.snapshot()
    check(snap.opted_out and snap.state == "opted_out", f"opted_out={snap.opted_out}, state={snap.state}")
    await chat.run_job(jobs.send_reminders, 31)
    await chat.run_job(jobs.hand_over_silent, 95)
    after = await chat.snapshot()
    check(not {"reminder", "handed_to_ops"} & set(after.templates), f"messaged after STOP: {after.templates}")


@scenario
async def stop_reaches_the_tms_later(chat, check):
    """STOP failed at the TMS. When the TMS is back, some background job must deliver the opt-out."""
    chat.tms.mode = "down"
    await chat.say("STOP")
    chat.tms.mode = "ok"
    # Any job that takes a session factory, except the poller (it needs a real key).
    for name, job in inspect.getmembers(jobs, inspect.iscoroutinefunction):
        accepts = list(inspect.signature(job).parameters)
        if job.__module__ != jobs.__name__ or name.startswith("_") or accepts[:1] != ["session_factory"]:
            continue
        if name in ("poll_ndr", "ingest_ndr"):
            continue
        extra = {"now": models.utcnow() + jobs.timedelta(minutes=95)} if "now" in accepts else {}
        await job(chat.sessions, **extra)
    check([a for _, a, _ in chat.tms.applied] == ["opt-out"], "the TMS never heard of the opt-out")
    await _stopped(chat, check)


@scenario
async def stop_while_a_write_is_running(chat, check):
    """STOP arrives while a confirmed write is still open: the customer ends opted out and is never messaged."""
    await chat.say("tomorrow morning")
    chat.tms.mode = "hang"
    confirming = asyncio.create_task(chat.say("yes"))
    await asyncio.wait_for(chat.tms.hanging.wait(), 10)
    stopping = asyncio.create_task(chat.say("STOP"))
    await asyncio.sleep(0.3)
    chat.tms.mode = "ok"
    chat.tms.release.set()
    await asyncio.gather(confirming, stopping)
    check([a for _, a, _ in chat.tms.applied].count("reattempt") <= 1, "booked twice")
    check("opt-out" in [a for _, a, _ in chat.tms.applied], "the opt-out never reached the TMS")
    await _stopped(chat, check)


# ---------------------------------------------------------------------------
# Two requests at once
# ---------------------------------------------------------------------------

@scenario
async def duplicate_yes_at_the_same_time(chat, check):
    """Five identical yes messages at the same moment: one change, one closed conversation."""
    await chat.say("tomorrow morning")
    responses = await asyncio.gather(*(chat.say("yes") for _ in range(5)))
    check(all(r.status_code == 200 for r in responses), f"{[r.status_code for r in responses]}")
    snap = await chat.snapshot()
    check(len(chat.tms.applied) == 1, f"{len(chat.tms.applied)} changes")
    check((snap.state, snap.outcome) == ("closed", "reattempt"), f"{snap.state}/{snap.outcome}")


@scenario
async def slot_changed_while_a_write_is_running(chat, check):
    """'evening instead' and a yes arrive while the morning is being written: never booked twice."""
    await chat.say("tomorrow morning")
    chat.tms.mode = "hang"
    confirming = asyncio.create_task(chat.say("yes"))
    await asyncio.wait_for(chat.tms.hanging.wait(), 10)

    async def change():
        await chat.say("evening instead")
        await chat.say("yes")

    changing = asyncio.create_task(change())
    await asyncio.sleep(0.3)
    chat.tms.mode = "ok"
    chat.tms.release.set()
    await asyncio.gather(confirming, changing)
    check(len(chat.tms.applied) == 1, f"{[p for _, _, p in chat.tms.applied]}")


# ---------------------------------------------------------------------------
# LLM failure, and an LLM that oversteps
# ---------------------------------------------------------------------------

def _raise():
    raise RuntimeError("injected by the test")


UNCLEAR = "the thing with the other matter you know"    # the rules cannot read this


@scenario
async def llm_model_call_fails(chat, check):
    """The model call inside the real parse_message() raises (quota, network): a clarifying question, no write."""
    calls = []

    async def broken_model(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("injected by the test")

    original = llm._call_model
    config.GOOGLE_API_KEY, llm._call_model = "not-a-real-key", broken_model     # nothing leaves this machine
    llm_now.set(real_parse_message)
    try:
        response = await chat.say(UNCLEAR)
    finally:
        config.GOOGLE_API_KEY, llm._call_model = "", original
    snap = await chat.snapshot()
    check(calls, "the model was never called, so this proves nothing")
    check(response.status_code == 200, f"the hook answered {response.status_code}")
    check("clarify" in snap.templates, "no clarifying question")
    check(not chat.tms.applied, "something was written")


@scenario
async def llm_raises(chat, check):
    """parse_message() itself raises, which it promises never to do: still a clarifying question, no write, and the rescue still works afterwards."""
    llm_now.set(_raise)
    response = await chat.say(UNCLEAR)
    check(response.status_code == 200, f"the hook answered {response.status_code}")
    check("clarify" in (await chat.snapshot()).templates, "no clarifying question")
    await chat.say("tomorrow morning")
    await chat.say("yes")
    snap = await chat.snapshot()
    check((snap.state, snap.outcome) == ("closed", "reattempt"), f"{snap.state}/{snap.outcome}")


@scenario
async def llm_returns_none(chat, check):
    """The LLM is rate-limited (None): a clarifying question, no write, no guess."""
    await chat.say(UNCLEAR)
    snap = await chat.snapshot()
    check(snap.state in ("opened", "collecting") and "clarify" in snap.templates, f"{snap.state} {snap.templates}")
    check(not chat.tms.applied, "something was written")


@scenario
async def llm_claims_a_yes(chat, check):
    """The LLM reads 'confirm' at a read-back where the code sees no yes: nothing is written."""
    await chat.say("cancel my order")
    llm_now.set(lambda: Parsed(intent="confirm"))
    await chat.say(UNCLEAR)
    check(not chat.tms.applied, "written on the word of the LLM")
    check((await chat.snapshot()).state == "awaiting_confirmation", "left the read-back")


@scenario
async def llm_claims_a_return(chat, check):
    """The LLM reads 'rto' in an unclear first message: at most a read-back, never a write."""
    llm_now.set(lambda: Parsed(intent="rto"))
    await chat.say(UNCLEAR)
    check(not chat.tms.applied, "written on the word of the LLM")
