"""A spoken yes or no answers the approval pill (hands-free use).

While a confirm.request waits, a whole utterance that is only an answer
("yes", "go ahead", "no", "cancel") approves or declines it through the same
pending future a click resolves. Only speech that began after the pill was
requested counts, never while Freefall itself was speaking, and typed text is
never an answer. Anything else is handled as before.
"""

import asyncio
import json

import pytest

from brain_host import as_brain_host
from freefall.audio.utterance import confirm_answer
from freefall.live.base import LiveEvent
from freefall.server.session import HEADER

from test_live import live_confirm_session
from test_server import DELETE, ack, client, send

# 50 ms of a loud enough PCM16 tone at 24 kHz (heard_speech passes it).
SPEECH = b"\x00\x10\x00\xf0" * 600


@pytest.mark.parametrize(
    "text, answer",
    [
        ("yes", True),
        ("Yes.", True),
        ("yeah, go ahead", True),
        ("OK, do it", True),
        ("um, approve", True),
        ("yes yes", True),
        ("sure", True),
        ("no", False),
        ("Nope!", False),
        ("don't", False),
        ("do not", False),
        ("cancel", False),
        ("stop", False),
        ("arrête", False),
        ("ok", None),
        ("yes, and then open Mail", None),
        ("no, the other file", None),
        ("delete it", None),
        ("go ahead and send it to Bob", None),
        ("", None),
        ("[BLANK_AUDIO]", None),
    ],
)
def test_only_a_whole_short_answer_is_an_answer(text, answer):
    assert confirm_answer(text) is answer


async def events_until(ws, kind, **fields):
    """Every (type, data) up to and including the first `kind` with `fields`."""
    seen = []
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            seen.append((event["type"], event["data"]))
            if event["type"] == kind and fields.items() <= event["data"].items():
                return seen


async def talk(ws, s, heard):
    """One push to talk the speech-to-text hears as `heard`."""
    s.cfg.stt = "fake:" + heard
    await ws.send(HEADER.pack(2, 0.6, 1) + SPEECH)
    await send(ws, "input.audio.end")


async def pending_delete(ws, s):
    """A deleting line waiting on its approval pill, and the act running it."""
    work = asyncio.create_task(s.call("act", lines=[DELETE]))
    seen = await events_until(ws, "confirm.request")
    q = seen[-1][1]
    assert q["confirm_id"] in s.pending and s.confirming.key == q["confirm_id"]
    # The user hears the pill and answers; real speech starts later than this.
    await asyncio.sleep(0.1)
    return work, q


def test_a_spoken_yes_approves_the_waiting_pill_like_a_click(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await talk(ws, s, "Yes.")
            seen = await events_until(ws, "computer.commands")
            assert ("confirm.resolved", {"confirm_id": q["confirm_id"], "approved": True, "source": "voice"}) in seen
            # Never a new task named "yes".
            assert not [d for k, d in seen if k == "task.updated"], seen
            command = seen[-1][1]["cmds"][0]
            assert command["line"] == DELETE
            await ack(ws, command)
            assert await work == [f"{DELETE} (ok)"]
            assert not s.pending and s.confirming is None

    asyncio.run(run())


def test_a_spoken_no_declines_it_and_runs_nothing(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await talk(ws, s, "no")
            seen = await events_until(ws, "confirm.resolved")
            assert seen[-1][1] == {"confirm_id": q["confirm_id"], "approved": False, "source": "voice"}
            assert "denied" in (await work)[-1]
            assert not s.acted and not s.pending
            assert not [k for k, _ in seen if k in ("computer.commands", "task.updated")], seen

    asyncio.run(run())


def test_a_spoken_stop_declines_and_still_stops_everything(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    stopped = []

    async def run():
        async with client("background") as (ws, s):
            original = s.stop

            async def stop(*a, **kw):
                stopped.append(kw.get("why"))
                return await original(*a, **kw)

            s.stop = stop
            work, q = await pending_delete(ws, s)
            await talk(ws, s, "stop")
            await events_until(ws, "confirm.resolved", approved=False)
            # Declined, then the stop cancels whatever was left of the act.
            (result,) = await asyncio.gather(work, return_exceptions=True)
            assert isinstance(result, ValueError) or "denied" in result[-1]
            await events_until(ws, "computer.label.updated", label="Paused")
            assert stopped == ["spoken_stop"]
            assert not s.acted

    asyncio.run(run())


def test_yes_with_nothing_waiting_is_a_request_as_before():
    async def run():
        async with client() as (ws, s):
            assert s.confirming is None
            await talk(ws, s, "yes")
            seen = await events_until(ws, "task.updated", title="yes")
            assert not [k for k, _ in seen if k == "confirm.resolved"]

    asyncio.run(run())


def test_speech_that_began_before_the_pill_never_approves(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            # The talk keys were down (audio arriving) before the line was asked about.
            await ws.send(HEADER.pack(2, 0.6, 1) + SPEECH)
            await asyncio.sleep(0.1)
            work, q = await pending_delete(ws, s)
            s.cfg.stt = "fake:yes"
            await send(ws, "input.audio.end")
            seen = await events_until(ws, "error", message="Not counted. Say it again now.")
            assert not [k for k, _ in seen if k in ("confirm.resolved", "computer.commands", "task.updated")], seen
            # The pill still waits for a real answer, and a click still works.
            assert q["confirm_id"] in s.pending and not work.done()
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            assert not s.acted

    asyncio.run(run())


def test_freefall_speaking_during_the_recording_blocks_a_spoken_yes(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await ws.send(HEADER.pack(2, 0.6, 1) + SPEECH)
            # A say line goes out while the user talks: the app speaks it, and
            # the microphone may hear Freefall say "yes".
            await s.emit("say", text="Yes, deleting it.")
            s.cfg.stt = "fake:yes"
            await send(ws, "input.audio.end")
            seen = await events_until(ws, "error", message="Not counted. Say it again now.")
            assert not [k for k, _ in seen if k in ("confirm.resolved", "computer.commands")], seen
            assert q["confirm_id"] in s.pending
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]

    asyncio.run(run())


def test_typed_yes_is_never_an_answer(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await send(ws, "input.text.append", text="yes")
            # As before: not an approval. The MCP act is not the user's own
            # task, so the typed request is refused and the pill still waits.
            seen = await events_until(ws, "error")
            assert not [k for k, _ in seen if k in ("confirm.resolved", "computer.commands")], seen
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            assert not s.acted

    asyncio.run(run())


# ------------------------------------------------------------------ Live


async def live_pending(s, sent):
    await s.live._on_event(LiveEvent("tool_call", call_id="a1", name="act", args={"lines": ["press return"]}))
    (act,) = s.live.tasks
    while True:
        kind, data = await sent.get()
        assert kind != "computer.commands", data
        if kind == "confirm.request":
            return act, data


async def drain_until(sent, kind):
    seen = []
    while True:
        k, data = await sent.get()
        seen.append((k, data))
        if k == kind:
            return seen


def test_live_final_transcript_approve_approves(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                act, ask = await live_pending(s, sent)
                await asyncio.sleep(0.01)
                agent = s.live
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="Approve.", final=True))
                seen = await drain_until(sent, "computer.commands")
                assert ("confirm.resolved", {"confirm_id": ask["confirm_id"], "approved": True, "source": "voice"}) in seen
                assert seen[-1][1]["cmds"][0]["line"] == "press return"
                assert ask["confirm_id"] not in s.pending
        finally:
            await s.close()

    asyncio.run(run())


def test_live_no_after_vad_end_declines(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                act, ask = await live_pending(s, sent)
                await asyncio.sleep(0.01)
                agent = s.live
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="no", final=False))
                await agent._on_event(LiveEvent("activity", active=False))
                seen = await drain_until(sent, "confirm.resolved")
                assert seen[-1][1] == {"confirm_id": ask["confirm_id"], "approved": False, "source": "voice"}
                await act
                assert not s.acted
                assert agent.declined_turn == agent.speech_turn  # the model cannot retry it by itself
        finally:
            await s.close()

    asyncio.run(run())


def test_live_speech_that_began_before_the_pill_never_approves(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                agent = s.live
                # The user was already talking when the model's act asked.
                await agent._on_event(LiveEvent("activity", active=True))
                act, ask = await live_pending(s, sent)
                await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
                await asyncio.sleep(0.05)
                assert ask["confirm_id"] in s.pending and not act.done()
                assert all(k not in ("confirm.resolved", "computer.commands") for k, _ in list(sent._queue))
        finally:
            await s.close()

    asyncio.run(run())


def test_live_freefall_speaking_blocks_voice_approval(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start(speak=True)
        try:
            async with asyncio.timeout(5):
                agent = s.live
                assert agent.speak
                act, ask = await live_pending(s, sent)
                await asyncio.sleep(0.01)
                # Freefall's reply is playing (2 s of voice) when the
                # microphone hears "yes": its own echo must not approve.
                await agent._on_event(LiveEvent("audio_out", audio=b"\x00\x00" * 48000))
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
                await asyncio.sleep(0.05)
                assert ask["confirm_id"] in s.pending and not act.done()
                assert all(k not in ("confirm.resolved", "computer.commands") for k, _ in list(sent._queue))
                # Even after an interruption cut the voice short, that utterance
                # began while it played.
                await agent._on_event(LiveEvent("interrupted"))
                await agent._on_event(LiveEvent("activity", active=False))
                await asyncio.sleep(0.05)
                assert ask["confirm_id"] in s.pending
        finally:
            await s.close()

    asyncio.run(run())


def test_live_duplex_barge_in_keeps_the_waiting_call_for_a_spoken_answer(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                agent = s.live
                agent.duplex = True
                act, ask = await live_pending(s, sent)
                await asyncio.sleep(0.01)
                await agent._on_event(LiveEvent("activity", active=True))  # barge-in
                await asyncio.sleep(0.02)
                assert not act.done() and ask["confirm_id"] in s.pending
                await agent._on_event(LiveEvent("transcript_in", text="go ahead", final=True))
                seen = await drain_until(sent, "computer.commands")
                assert ("confirm.resolved", {"confirm_id": ask["confirm_id"], "approved": True, "source": "voice"}) in seen
        finally:
            await s.close()

    asyncio.run(run())


def test_live_duplex_barge_in_with_other_words_still_cancels_the_call(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                agent = s.live
                agent.duplex = True
                act, ask = await live_pending(s, sent)
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="wait, open the other one", final=True))
                await asyncio.gather(act, return_exceptions=True)
                assert act.done() and ask["confirm_id"] not in s.pending and not s.acted
        finally:
            await s.close()

    asyncio.run(run())


def test_live_speech_the_microphone_heard_begin_before_the_pill_never_approves(monkeypatch):
    """The provider's VAD start comes late: the microphone's own onset of the
    same run of speech, when it is earlier, is when the utterance began."""

    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                agent = s.live
                agent.voice_run_t = s.clock.now()  # the user started talking here
                act, ask = await live_pending(s, sent)
                await asyncio.sleep(0.01)
                await agent._on_event(LiveEvent("activity", active=True))  # VAD start only now
                await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
                await asyncio.sleep(0.05)
                assert ask["confirm_id"] in s.pending and not act.done()
                assert all(k not in ("confirm.resolved", "computer.commands") for k, _ in list(sent._queue))
        finally:
            await s.close()

    asyncio.run(run())
