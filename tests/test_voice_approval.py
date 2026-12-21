"""A spoken yes or no answers the approval pill (hands-free use).

While a confirm.request waits, a whole utterance that is only an answer
("yes", "go ahead", "no", "cancel") approves or declines it through the same
pending future a click resolves. A no always counts. A yes counts only after
the app said the line out loud itself (confirm.announced), from speech that
began at least ANSWER_AFTER_S after that, never while Freefall was speaking
and never in the last second of the app's countdown. The first answer wins.
Just after an approval closed, a bare "yes" answers nothing and is no task.
Typed text is never an answer.
"""

import asyncio
import json

import pytest

from brain_host import as_brain_host
from freefall.audio.utterance import bare_answer, confirm_answer
from freefall.live.base import LiveEvent
from freefall.server import session as session_mod
from freefall.server.session import ANSWER_AFTER_S, HEADER, NO_QUESTION, NOT_COUNTED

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


@pytest.mark.parametrize("text", ["yes", "No.", "ok", "Okay.", "sure thing", "thanks", "yes yes"])
def test_bare_reply_words(text):
    assert bare_answer(text)


@pytest.mark.parametrize("text", ["open Mail", "ok, open Mail", "yes and send it", ""])
def test_requests_are_not_bare_reply_words(text):
    assert not bare_answer(text)


async def events_until(ws, kind, **fields):
    """Every (type, data) up to and including the first `kind` with `fields`."""
    seen = []
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            seen.append((event["type"], event["data"]))
            if event["type"] == kind and fields.items() <= event["data"].items():
                return seen


async def talk(ws, s, heard, talk_ms=50, wait=True):
    """One push to talk the speech-to-text hears as `heard`: the talk keys
    held `talk_ms` (None: the app does not say)."""
    s.cfg.stt = "fake:" + heard
    await ws.send(HEADER.pack(2, 0.6, 1) + SPEECH)
    end = {} if talk_ms is None else {"talk_ms": talk_ms}
    await send(ws, "input.audio.end", **end)


async def announce(ws, q, remaining_s=30):
    """The app finished saying the line out loud; the user then waits a
    moment before answering, as a person does."""
    await send(ws, "confirm.announced", confirm_id=q["confirm_id"], remaining_s=remaining_s)
    await asyncio.sleep(ANSWER_AFTER_S + 0.15)


async def pending_delete(ws, s):
    """A deleting line waiting on its approval pill, and the act running it."""
    work = asyncio.create_task(s.call("act", lines=[DELETE]))
    seen = await events_until(ws, "confirm.request")
    q = seen[-1][1]
    assert q["confirm_id"] in s.pending and s.confirming.key == q["confirm_id"]
    return work, q


def kinds(seen, *names):
    return [k for k, _ in seen if k in names]


def test_a_spoken_yes_after_the_line_was_said_approves_it_like_a_click(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await announce(ws, q)
            await talk(ws, s, "Yes.")
            seen = await events_until(ws, "computer.commands")
            assert ("confirm.resolved", {"confirm_id": q["confirm_id"], "approved": True, "source": "voice"}) in seen
            # Never a new task named "yes".
            assert not kinds(seen, "task.updated"), seen
            command = seen[-1][1]["cmds"][0]
            assert command["line"] == DELETE
            await ack(ws, command)
            assert await work == [f"{DELETE} (ok)"]
            assert not s.pending and s.confirming is None
            assert s.confirms_closed[q["confirm_id"]][1:] == ("approved", "voice")

    asyncio.run(run())


def test_a_spoken_yes_before_the_line_was_said_is_not_counted(monkeypatch):
    """Nothing Freefall controls named the line yet: the user may only have
    heard the model, which can name something else."""
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await asyncio.sleep(ANSWER_AFTER_S + 0.15)
            await talk(ws, s, "yes")
            seen = await events_until(ws, "error", code="voice_answer", message=NOT_COUNTED)
            assert not kinds(seen, "confirm.resolved", "computer.commands", "task.updated"), seen
            # The pill still waits for a real answer, and a click still works.
            assert q["confirm_id"] in s.pending and not work.done()
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            assert not s.acted

    asyncio.run(run())


@pytest.mark.parametrize("talk_ms", [2000, None])
def test_a_yes_that_began_while_the_line_was_said_is_not_counted(monkeypatch, talk_ms):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            # The talk keys went down (and audio came) while the line played.
            s.cfg.stt = "fake:yes"
            await ws.send(HEADER.pack(2, 0.6, 1) + SPEECH)
            await asyncio.sleep(0.05)
            await announce(ws, q)
            await send(ws, "input.audio.end", **({} if talk_ms is None else {"talk_ms": talk_ms}))
            seen = await events_until(ws, "error", code="voice_answer")
            assert not kinds(seen, "confirm.resolved", "computer.commands", "task.updated"), seen
            # Said over the "Not counted" line too: the app announces again first.
            assert s.confirming.announced_t is None
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]

    asyncio.run(run())


def test_a_spoken_no_declines_it_whatever_the_timing(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            # Not announced yet, and the talk keys went down before the pill.
            await talk(ws, s, "no", talk_ms=5000)
            seen = await events_until(ws, "confirm.resolved")
            assert seen[-1][1] == {"confirm_id": q["confirm_id"], "approved": False, "source": "voice"}
            assert "denied" in (await work)[-1]
            assert not s.acted and not s.pending
            assert not kinds(seen, "computer.commands", "task.updated"), seen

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
            assert not kinds(seen, "confirm.resolved")

    asyncio.run(run())


def test_a_bare_yes_just_after_an_approval_closed_answers_nothing(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            for word in ("yes", "ok"):
                await talk(ws, s, word)
                seen = await events_until(ws, "say", text=NO_QUESTION)
                assert not kinds(seen, "task.updated", "confirm.resolved", "computer.commands"), seen
            # Later it is a request again (refused here only because the
            # scripted model does not plan in Background).
            monkeypatch.setattr(session_mod, "AFTER_CONFIRM_S", 0.0)
            await talk(ws, s, "yes")
            seen = await events_until(ws, "error")
            # The demo model names why it cannot plan here (a lane fix made the
            # refusal specific); what matters is that it is a request again.
            assert seen[-1][1]["message"].startswith("The Demo model is scripted") and ("say", {"text": NO_QUESTION}) not in seen

    asyncio.run(run())


def test_a_voice_yes_after_the_app_declined_or_expired_it_is_refused(monkeypatch):
    """The app's countdown ran out (or Cancel): its confirm.reply came
    first. A spoken yes after it answers nothing, and is logged."""
    as_brain_host(monkeypatch, "macos")
    events = []

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await announce(ws, q)
            original = s.diag.ev
            s.diag.ev = lambda stage, *a, **kw: (events.append((stage, kw)), original(stage, *a, **kw))
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            await talk(ws, s, "yes")
            seen = await events_until(ws, "say", text=NO_QUESTION)
            assert not kinds(seen, "confirm.resolved", "computer.commands", "task.updated"), seen
            assert not s.acted
            late = [kw for stage, kw in events if stage == "approval.voice_late"]
            assert late and late[0]["closed"] == "declined" and late[0]["closed_by"] == "client"
            # The one place answers land: a voice yes that arrives after the
            # client closed it changes nothing.
            assert s.answer_confirm(q["confirm_id"], True, "voice") is False
            assert [kw for stage, kw in events if stage == "approval.answer_late"]

    asyncio.run(run())


def test_the_first_answer_wins_a_click_after_a_spoken_yes_changes_nothing(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await announce(ws, q)
            await talk(ws, s, "yes")
            seen = await events_until(ws, "computer.commands")
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            await ack(ws, seen[-1][1]["cmds"][0])
            assert await work == [f"{DELETE} (ok)"]
            assert s.confirms_closed[q["confirm_id"]][1:] == ("approved", "voice")
            # The same yes heard a second time (the Mac's own speech model after
            # the provider's transcript) is no new answer: nothing is said.
            assert await s.voice_answer("Yes.", None, s.clock.now(), path="local_stt") == "duplicate"
            assert await s.voice_answer("No.", None, s.clock.now(), path="local_stt") == "stale"

    asyncio.run(run())


def test_a_spoken_yes_as_the_apps_countdown_ends_is_not_counted(monkeypatch):
    """The app may already have declined it on its way here."""
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await announce(ws, q, remaining_s=0.5)
            await talk(ws, s, "yes")
            seen = await events_until(ws, "error", code="voice_answer")
            assert not kinds(seen, "confirm.resolved", "computer.commands"), seen
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]

    asyncio.run(run())


def test_an_announcement_for_an_approval_that_closed_changes_nothing(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            await send(ws, "confirm.announced", confirm_id=q["confirm_id"])
            await send(ws, "confirm.announced", confirm_id="nothing")
            await asyncio.sleep(0.05)
            assert s.confirming is None and not s.pending

    asyncio.run(run())


def test_freefall_speaking_during_the_recording_blocks_a_spoken_yes(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await announce(ws, q)
            await ws.send(HEADER.pack(2, 0.6, 1) + SPEECH)
            # A say line goes out while the user talks: the app speaks it, and
            # the microphone may hear Freefall say "yes".
            await s.emit("say", text="Yes, deleting it.")
            s.cfg.stt = "fake:yes"
            await send(ws, "input.audio.end", talk_ms=50)
            seen = await events_until(ws, "error", code="voice_answer")
            assert not kinds(seen, "confirm.resolved", "computer.commands"), seen
            assert q["confirm_id"] in s.pending
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]

    asyncio.run(run())


def test_typed_yes_is_never_an_answer(monkeypatch):
    as_brain_host(monkeypatch, "macos")

    async def run():
        async with client("background") as (ws, s):
            work, q = await pending_delete(ws, s)
            await announce(ws, q)
            await send(ws, "input.text.append", text="yes")
            # As before: not an approval. The MCP act is not the user's own
            # task, so the typed request is refused and the pill still waits.
            seen = await events_until(ws, "error")
            assert not kinds(seen, "confirm.resolved", "computer.commands"), seen
            await send(ws, "confirm.reply", confirm_id=q["confirm_id"], approved=False)
            assert "denied" in (await work)[-1]
            assert not s.acted

    asyncio.run(run())


def test_bad_talk_ms_and_remaining_s_are_refused():
    async def run():
        async with client() as (ws, s):
            for bad in ("1", -1, True):
                with pytest.raises(ValueError):
                    await s.receive(json.dumps({"type": "input.audio.end", "data": {"talk_ms": bad}}))
                with pytest.raises(ValueError):
                    s.confirm_announced({"confirm_id": "x", "remaining_s": bad if bad != -1 else float("nan")})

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


async def drain_until(sent, kind, **fields):
    seen = []
    while True:
        k, data = await sent.get()
        seen.append((k, data))
        if k == kind and fields.items() <= data.items():
            return seen


async def live_announce(s, ask):
    s.confirm_announced({"confirm_id": ask["confirm_id"], "remaining_s": 30})
    await asyncio.sleep(ANSWER_AFTER_S + 0.1)


def queued(sent):
    return [k for k, _ in list(sent._queue)]


def live_test(monkeypatch, body, **start):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start(**start)
        try:
            async with asyncio.timeout(5):
                await body(s, sent, s.live)
        finally:
            await s.close()

    asyncio.run(run())


def test_live_final_transcript_approve_after_the_line_was_said_approves(monkeypatch):
    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)
        await live_announce(s, ask)
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="Approve.", final=True))
        seen = await drain_until(sent, "computer.commands")
        assert ("confirm.resolved", {"confirm_id": ask["confirm_id"], "approved": True, "source": "voice"}) in seen
        assert seen[-1][1]["cmds"][0]["line"] == "press return"
        assert ask["confirm_id"] not in s.pending

    live_test(monkeypatch, body)


def test_live_yes_before_the_line_was_said_is_not_counted_and_the_user_is_told(monkeypatch):
    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)
        await asyncio.sleep(ANSWER_AFTER_S + 0.1)
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
        seen = await drain_until(sent, "error", code="voice_answer", message=NOT_COUNTED)
        assert not [k for k, _ in seen if k in ("confirm.resolved", "computer.commands")], seen
        assert ask["confirm_id"] in s.pending and not act.done()
        # The VAD end of the same words is not a second refusal.
        await agent._on_event(LiveEvent("activity", active=False))
        await asyncio.sleep(0.02)
        assert "error" not in queued(sent)

    live_test(monkeypatch, body)


def test_live_a_complete_looking_partial_never_approves(monkeypatch):
    """"Yes." is punctuated like a whole sentence, but the user goes on."""

    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)
        await live_announce(s, ask)
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=False))
        await asyncio.sleep(0.02)
        assert ask["confirm_id"] in s.pending and "confirm.resolved" not in queued(sent)
        await agent._on_event(LiveEvent("transcript_in", text=" No wait, don't.", final=False))
        await agent._on_event(LiveEvent("activity", active=False))
        await agent._on_event(LiveEvent("transcript_in", text="Yes. No wait, don't.", final=True))
        await asyncio.sleep(0.02)
        assert ask["confirm_id"] in s.pending and not act.done()
        assert not {"confirm.resolved", "computer.commands"} & set(queued(sent))

    live_test(monkeypatch, body)


def test_live_no_after_vad_end_declines_whatever_the_timing(monkeypatch):
    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)  # never announced
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="no", final=False))
        await agent._on_event(LiveEvent("activity", active=False))
        seen = await drain_until(sent, "confirm.resolved")
        assert seen[-1][1] == {"confirm_id": ask["confirm_id"], "approved": False, "source": "voice"}
        await act
        assert not s.acted
        assert agent.declined_turn == agent.speech_turn  # the model cannot retry it by itself
        # A bare "yes" just after answers nothing: the model still may not retry.
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="yes", final=True))
        await drain_until(sent, "say", text=NO_QUESTION)
        assert agent.declined_turn is not None

    live_test(monkeypatch, body)


def test_live_speech_that_began_before_the_line_was_said_never_approves(monkeypatch):
    async def body(s, sent, agent):
        # The user was already talking when the model's act asked.
        await agent._on_event(LiveEvent("activity", active=True))
        act, ask = await live_pending(s, sent)
        await live_announce(s, ask)
        await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
        await drain_until(sent, "error", code="voice_answer")
        assert ask["confirm_id"] in s.pending and not act.done()
        assert not {"confirm.resolved", "computer.commands"} & set(queued(sent))

    live_test(monkeypatch, body)


def test_live_only_words_after_the_line_count_in_an_utterance_that_began_before(monkeypatch):
    """No VAD from the provider: the transcript runs on across the line. The
    words before it never answer; the words after, from their own run of
    speech, do."""

    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)
        agent.voice_run_t = s.clock.now()
        await agent._on_event(LiveEvent("transcript_in", text="open mail", final=False))
        await live_announce(s, ask)
        agent.voice_run_t = s.clock.now()  # the microphone hears a new run of speech
        await agent._on_event(LiveEvent("transcript_in", text=" yes", final=False))
        await agent._on_event(LiveEvent("transcript_in", text="open mail yes", final=True))
        seen = await drain_until(sent, "computer.commands")
        assert ("confirm.resolved", {"confirm_id": ask["confirm_id"], "approved": True, "source": "voice"}) in seen

    live_test(monkeypatch, body)


def test_live_a_yes_said_before_the_line_never_counts_after_it(monkeypatch):
    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)
        agent.voice_run_t = s.clock.now()
        await agent._on_event(LiveEvent("transcript_in", text="yes", final=False))
        await live_announce(s, ask)
        await agent._on_event(LiveEvent("transcript_in", text="yes", final=True))
        await asyncio.sleep(0.02)
        assert ask["confirm_id"] in s.pending and not {"confirm.resolved", "computer.commands"} & set(queued(sent))

    live_test(monkeypatch, body)


def test_live_freefall_speaking_blocks_voice_approval(monkeypatch):
    async def body(s, sent, agent):
        assert agent.speak
        act, ask = await live_pending(s, sent)
        await live_announce(s, ask)
        # The model's reply is playing (2 s of voice) when the microphone
        # hears "yes": its own echo must not approve.
        await agent._on_event(LiveEvent("audio_out", audio=b"\x00\x00" * 48000))
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
        await drain_until(sent, "error", code="voice_answer")
        assert ask["confirm_id"] in s.pending and not act.done()
        # Even after an interruption cut the voice short, that utterance
        # began while it played.
        await agent._on_event(LiveEvent("interrupted"))
        await agent._on_event(LiveEvent("activity", active=False))
        await asyncio.sleep(0.05)
        assert ask["confirm_id"] in s.pending
        assert not {"confirm.resolved", "computer.commands"} & set(queued(sent))

    live_test(monkeypatch, body, speak=True)


def test_live_duplex_barge_in_keeps_the_waiting_call_for_a_spoken_answer(monkeypatch):
    async def body(s, sent, agent):
        agent.duplex = True
        act, ask = await live_pending(s, sent)
        await live_announce(s, ask)
        await agent._on_event(LiveEvent("activity", active=True))  # barge-in
        await asyncio.sleep(0.02)
        assert not act.done() and ask["confirm_id"] in s.pending
        await agent._on_event(LiveEvent("transcript_in", text="go ahead", final=True))
        seen = await drain_until(sent, "computer.commands")
        assert ("confirm.resolved", {"confirm_id": ask["confirm_id"], "approved": True, "source": "voice"}) in seen

    live_test(monkeypatch, body)


def test_live_duplex_barge_in_with_other_words_still_cancels_the_call(monkeypatch):
    async def body(s, sent, agent):
        agent.duplex = True
        act, ask = await live_pending(s, sent)
        await agent._on_event(LiveEvent("activity", active=True))
        await agent._on_event(LiveEvent("transcript_in", text="wait, open the other one", final=True))
        await asyncio.gather(act, return_exceptions=True)
        assert act.done() and ask["confirm_id"] not in s.pending and not s.acted

    live_test(monkeypatch, body)


def test_live_speech_the_microphone_heard_begin_before_the_line_never_approves(monkeypatch):
    """The provider's VAD start comes late: the microphone's own onset of the
    same run of speech, when it is earlier, is when the utterance began."""

    async def body(s, sent, agent):
        act, ask = await live_pending(s, sent)
        s.confirm_announced({"confirm_id": ask["confirm_id"], "remaining_s": 30})
        agent.voice_run_t = s.clock.now()  # the user started talking here, over the line's end
        await asyncio.sleep(ANSWER_AFTER_S + 0.1)
        await agent._on_event(LiveEvent("activity", active=True))  # VAD start only now
        await agent._on_event(LiveEvent("transcript_in", text="Yes.", final=True))
        await drain_until(sent, "error", code="voice_answer")
        assert ask["confirm_id"] in s.pending and not act.done()

    live_test(monkeypatch, body)
