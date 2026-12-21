"""Every decider fails closed on a reply it cannot read (upstream #2236, #1062, #1562, #1485, #645, #255).

decide/base.py says a backend that answers with nothing usable raises
MalformedDecision, "so the safety gate asks instead of falling back to the
offline check", and the gate repeats it at the call site: "The offline check
is for a decider that failed or timed out, not one that answered nonsense."

nemotron and gemini-decision kept that promise; structured, jev and the
OpenAI Decisions adapter let a bare ValueError or KeyError out, which lands
on the gate's "decider failed" branch and allows the action.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.commands import parse_line
from freefall.decide.base import MalformedDecision, Question
from freefall.decide.jev import JevDecider
from freefall.decide.openai_decisions import OpenAIDecisions
from freefall.decide.structured import StructuredDecider
from freefall.providers.base import Message, Provider
from freefall.safety.gate import SafetyGate
from brain_host import as_brain_host

QUESTIONS = [Question("risk", "score", "Risk?", levels=5)]


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    as_brain_host(monkeypatch, "macos")


@contextmanager
def server(reply):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: reply))
    with (
        patch("httpx.AsyncClient", return_value=client),
        patch("freefall.decide.openai_decisions.client", return_value=client),
    ):
        yield


class Truncated(Provider):
    """A provider whose reply is cut off mid-object, as a dropped chunk leaves it."""

    name = "fake:truncated"

    async def stream(self, messages: list[Message], images=(), tools=(), max_tokens=600):
        yield '{"answers": [{"name": "risk", "type": "score", "sco'


def deciders():
    return [
        ("structured", StructuredDecider(Truncated()), None),
        ("jev", JevDecider(api_key="test"), httpx.Response(200, json={"answers": "not an object"})),
        ("openai_decisions", OpenAIDecisions(api_key="test"), httpx.Response(200, json={"no_answers": True})),
    ]


@pytest.mark.parametrize("name,decider,reply", deciders(), ids=[d[0] for d in deciders()])
def test_unreadable_reply_raises_malformed_decision(name, decider, reply):
    """A reply the backend cannot parse must raise MalformedDecision, not a
    bare ValueError or KeyError, so the gate can tell it apart from a backend
    that could not be reached."""
    with server(reply) if reply is not None else _nothing():
        with pytest.raises(MalformedDecision):
            asyncio.run(decider.decide(QUESTIONS, text="hi"))


@pytest.mark.parametrize("name,decider,reply", deciders(), ids=[d[0] for d in deciders()])
def test_gate_asks_instead_of_allowing(name, decider, reply):
    """The gate must ask. Falling through to the offline check scores a click
    with no risk word in the task at 0.0 and allows it, so a click that lands
    on Empty Trash would run with no confirmation."""
    gate = SafetyGate(decider, platform="macos")
    with server(reply) if reply is not None else _nothing():
        verdict = asyncio.run(gate.assess(parse_line("click 812 640"), context="tidy up my photo library"))
    assert verdict.action == "confirm", f"{name} allowed the click: {verdict!r}"
    assert verdict.risk is None


@contextmanager
def _nothing():
    yield


# ------------------------------------------------------------------ HTTP

# A status is the server declining to answer, like a timeout: it stays the
# gate's "decider failed" case (offline check), which this fork keeps. Only a
# 200 whose body cannot be read is a malformed answer.
HTTP_DECIDERS = [
    ("jev", lambda: JevDecider(api_key="test"), "Decisions server"),
    ("openai_decisions", lambda: OpenAIDecisions(api_key="test"), "Decisions"),
]
HTTP_IDS = [d[0] for d in HTTP_DECIDERS]


@pytest.mark.parametrize("name,build,words", HTTP_DECIDERS, ids=HTTP_IDS)
@pytest.mark.parametrize("status", [429, 503])
def test_an_http_status_is_a_failed_decider_not_a_malformed_reply(name, build, words, status):
    with server(httpx.Response(status, json={"answers": [{"name": "risk", "type": "score", "score": 0}]})):
        with pytest.raises(httpx.HTTPStatusError) as e:
            asyncio.run(build().decide(QUESTIONS, text="hi"))
    assert not isinstance(e.value, MalformedDecision)


# Every envelope shape that is not an object. `response.json()["answers"]`
# raised TypeError on each of these, and TypeError is not a ValueError, so it
# escaped the adapter as a bare exception and reached the gate's "decider
# failed" branch, which is the one that allows.
NOT_AN_OBJECT = ['[1, 2]', '"ok"', "5", "null", "true", '[{"name": "risk"}]']


@pytest.mark.parametrize("name,build,words", HTTP_DECIDERS, ids=HTTP_IDS)
@pytest.mark.parametrize("raw", NOT_AN_OBJECT, ids=["list", "string", "number", "null", "bool", "list of answers"])
def test_an_envelope_that_is_not_an_object_fails_closed(name, build, words, raw):
    with server(httpx.Response(200, content=raw.encode(), headers={"content-type": "application/json"})):
        with pytest.raises(MalformedDecision) as e:
            asyncio.run(build().decide(QUESTIONS, text="hi"))
    assert "no usable answers" in str(e.value), str(e.value)


@pytest.mark.parametrize("name,build,words", HTTP_DECIDERS, ids=HTTP_IDS)
@pytest.mark.parametrize(
    "raw",
    ["", "not json at all", "{", '{"answers": 1}', '{"answers": "x"}', '{"answers": [1]}', '{"answers": []}'],
    ids=["empty", "prose", "cut off", "a number", "a string", "a list of numbers", "no rows"],
)
def test_a_body_that_cannot_be_read_fails_closed(name, build, words, raw):
    with server(httpx.Response(200, content=raw.encode(), headers={"content-type": "application/json"})):
        with pytest.raises(MalformedDecision) as e:
            asyncio.run(build().decide(QUESTIONS, text="hi"))
    assert "no usable answers" in str(e.value), str(e.value)


@pytest.mark.parametrize("name,build,words", HTTP_DECIDERS, ids=HTTP_IDS)
def test_a_transport_failure_is_not_a_malformed_reply(name, build, words):
    """The distinction the file is about. A server that cannot be reached said
    nothing, so there is nothing malformed to report: that is the gate's
    "decider failed or timed out" case and it keeps its own exception. Making
    it a MalformedDecision would hide a network problem as a protocol one."""

    def refuse(request):
        raise httpx.ConnectError("no route to host", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    with (
        patch("httpx.AsyncClient", return_value=client),
        patch("freefall.decide.openai_decisions.client", return_value=client),
    ):
        with pytest.raises(httpx.ConnectError) as e:
            asyncio.run(build().decide(QUESTIONS, text="hi"))
    assert not isinstance(e.value, MalformedDecision)


# ---------------------------------------------------------------- controls

GOOD = {"answers": [{"name": "risk", "type": "score", "score": 1}]}


@pytest.mark.parametrize("name,build,words", HTTP_DECIDERS, ids=HTTP_IDS)
def test_a_good_reply_still_answers(name, build, words):
    """The control: none of the checks above gets in the way of a reply that
    is fine. jev reads its answers as an object keyed by name, Decisions as a
    list, so each gets the shape it speaks."""
    body = {"answers": {"risk": {"type": "score", "score": 1}}} if name == "jev" else GOOD
    with server(httpx.Response(200, json=body)):
        out = asyncio.run(build().decide(QUESTIONS, text="hi"))
    assert len(out) == 1 and out[0].name == "risk" and out[0].score == 1
