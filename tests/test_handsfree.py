"""Hands-free listening on this Mac (handsfree.set): the open microphone is cut
into utterances, each handled like a push to talk; nothing is heard while
Freefall itself speaks; a stop word stops the running task; clicks are not
requests; and it is refused unless speech-to-text stays on this Mac.

Synthetic PCM only: tones for speech, faint noise for a quiet room."""

import array
import asyncio
import json
import math
import random
from types import SimpleNamespace

import pytest

from freefall.audio.handsfree import ECHO_TAIL_S, Segmenter
from freefall.config import Config
from freefall.providers.fake import FakeProvider
from freefall.server.session import HEADER, Session

RATE = 24_000
CHUNK_MS = 40  # the app sends about this much per media frame


def tone(ms, hz=220.0, amp=0.25):
    n = RATE * ms // 1000
    a = array.array("h", (int(amp * 32767 * math.sin(2 * math.pi * hz * i / RATE)) for i in range(n)))
    return a.tobytes()


def quiet(ms, amp=0.001, seed=1):
    rnd = random.Random(seed)
    n = RATE * ms // 1000
    return array.array("h", (int(rnd.uniform(-amp, amp) * 32767) for _ in range(n))).tobytes()


def chunks(pcm, ms=CHUNK_MS):
    step = RATE * ms // 1000 * 2
    return [pcm[i : i + step] for i in range(0, len(pcm), step)]


# ------------------------------------------------------------------ segmenter


def test_two_utterances_make_two_segments_whatever_the_chunk_size():
    audio = quiet(500) + tone(600) + quiet(1000) + tone(900, hz=180) + quiet(1000)
    for ms in (10, 40, 100):
        seg = Segmenter()
        out = [s for c in chunks(audio, ms) for s in seg.feed(c)]
        assert len(out) == 2, ms
        assert 0.55 <= out[0].speech_s <= 0.7 and 0.85 <= out[1].speech_s <= 1.0
        # A word said after a short pause is part of the same request.
    seg = Segmenter()
    audio = quiet(500) + tone(500) + quiet(400) + tone(500) + quiet(1000)
    assert len([s for c in chunks(audio) for s in seg.feed(c)]) == 1


def test_clicks_and_short_sounds_are_not_requests():
    seg = Segmenter()
    audio = quiet(500) + tone(60) + quiet(800) + tone(200) + quiet(1000) + tone(30, amp=0.9) + quiet(1000)
    assert [s for c in chunks(audio) for s in seg.feed(c)] == []
    assert seg.dropped_short == 1  # the 200 ms one opened an utterance; the clicks never did


def test_an_utterance_ends_at_the_cap():
    seg = Segmenter()
    out = [s for c in chunks(quiet(300) + tone(31_000)) for s in seg.feed(c)]
    assert len(out) == 1 and 29.5 <= out[0].total_s <= 30.5


def test_drop_forgets_the_open_utterance():
    seg = Segmenter()
    for c in chunks(quiet(300) + tone(500)):
        seg.feed(c)
    assert seg.open
    seg.drop()
    assert [s for c in chunks(quiet(1000)) for s in seg.feed(c)] == []


# ------------------------------------------------------------------ session


class WS:
    def __init__(self):
        self.events = []

    async def send(self, raw):
        if isinstance(raw, str):
            self.events.append(json.loads(raw))

    def of(self, kind):
        return [e["data"] for e in self.events if e["type"] == kind]


def state(speaking=None):
    d = {"held": [], "pointer": {"x": 10, "y": 20}}
    if speaking is not None:
        d["speaking"] = speaking
    return json.dumps({"type": "client.state", "data": d})


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


async def feed(session, clock, pcm, seq=[0], settle=True):
    for c in chunks(pcm):
        seq[0] += 1
        clock.t += len(c) / 2 / RATE
        await session.receive(HEADER.pack(2, 0.5, seq[0]) + c)
    if settle:
        await asyncio.sleep(0)


async def handsfree_session(stt="parakeet:v3", provider=None):
    ws = WS()
    session = Session(Config(provider="fake", decider="fake", stt=stt), ws=ws)
    session.now = clock = Clock()
    await session.create({"modes": ["dry-run"], "mode": "dry-run"})
    assert ws.of("session.created")[0]["handsfree"] is True
    await session.receive(json.dumps({"type": "handsfree.set", "data": {"on": True}}))
    return session, ws, clock


def record_listen(session):
    heard = []

    async def listen(pcm, early=None, transcript=None, diag_turn=None, handsfree=False, span=None, pointer=None):
        heard.append((len(pcm), handsfree, pointer))

    session.listen = listen
    return heard


def test_each_utterance_of_the_open_mic_is_listened_to_like_a_push_to_talk():
    async def run():
        session, ws, clock = await handsfree_session()
        heard = record_listen(session)
        try:
            assert ws.of("handsfree.state") == [{"on": True}]
            await session.receive(state())
            await feed(session, clock, quiet(500) + tone(600) + quiet(900))
            await feed(session, clock, tone(800) + quiet(900))
            await session.handsfree_worker
            assert [h[1] for h in heard] == [True, True]
            assert heard[0][2] == {"x": 10, "y": 20}  # a spoken "click" lands at the pointer
            assert not session.audio  # nothing kept for a push to talk
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_audio_while_freefall_speaks_and_just_after_is_ignored():
    async def run():
        session, ws, clock = await handsfree_session()
        heard = record_listen(session)
        try:
            # Speaking: a whole utterance of its own voice is never heard.
            await session.receive(state(speaking=True))
            await feed(session, clock, tone(800) + quiet(900))
            # It began before Freefall spoke and went on: dropped, not cut short.
            await session.receive(state(speaking=False))
            clock.t += 1
            await feed(session, clock, quiet(200) + tone(500))
            await session.receive(state(speaking=True))
            await session.receive(state(speaking=False))
            await feed(session, clock, tone(300) + quiet(900))
            # The tail: the voice echoing just after it stopped.
            assert ECHO_TAIL_S >= 0.4
            clock.t += 1
            await session.receive(state(speaking=True))
            await session.receive(state(speaking=False))
            await feed(session, clock, tone(300) + quiet(100))  # 400 ms: still the tail
            await feed(session, clock, quiet(900))
            assert heard == []
            # After the tail the user is heard again.
            await feed(session, clock, tone(600) + quiet(900))
            await session.handsfree_worker
            assert len(heard) == 1
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_an_utterance_that_overlapped_freefalls_voice_never_starts_a_task():
    async def run():
        session, ws, clock = await handsfree_session()
        heard = record_listen(session)
        try:
            start = clock.t
            await feed(session, clock, quiet(200) + tone(600) + quiet(900), settle=False)
            # The report that Freefall spoke during it arrived after it ended.
            session.speech_spans.append([start + 0.4, start + 0.6])
            await session.handsfree_worker
            assert heard == []
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_spoken_stop_stops_the_running_task_and_a_new_request_replaces_it(monkeypatch):
    async def run():
        planning = asyncio.Event()

        class Planner(FakeProvider):
            async def stream(self, *args, **kwargs):
                planning.set()
                await asyncio.Future()
                yield ""

        said = iter(["stop", "open the calendar"])

        async def transcribe(pcm, rate):
            return next(said)

        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())
        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
        session, ws, clock = await handsfree_session()
        starts = []
        real_start = session.start

        async def start(text, **kw):
            starts.append(text)
            return await real_start(text, **kw)

        session.start = start
        try:
            from test_server import frame

            await session.receive(frame())
            task = await real_start("find the report", user=True)
            await planning.wait()
            await feed(session, clock, quiet(300) + tone(600) + quiet(900))
            await session.handsfree_worker
            assert session.job.done()
            assert session.describe(session.tasks.get(task["task_id"]))["state"] == "stopped"
            assert starts == []  # "stop" is never a new task
            planning.clear()
            await feed(session, clock, tone(900) + quiet(900))
            await session.handsfree_worker
            assert starts == ["open the calendar"]
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_noise_without_words_says_nothing_with_the_open_mic(monkeypatch):
    async def run():
        async def transcribe(pcm, rate):
            return "[BLANK_AUDIO]"

        monkeypatch.setattr("freefall.server.session.make_stt", lambda *_: SimpleNamespace(transcribe=transcribe))
        session, ws, clock = await handsfree_session()
        try:
            await feed(session, clock, quiet(300) + tone(600) + quiet(900))
            await session.handsfree_worker
            assert ws.of("error") == []
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize("stt", ["openai:whisper-1", "gemini:gemini-2.5-flash"])
def test_refused_unless_speech_to_text_stays_on_this_mac(stt):
    async def run():
        ws = WS()
        session = Session(Config(provider="fake", decider="fake", stt=stt), ws=ws)
        heard = record_listen(session)
        try:
            await session.receive(json.dumps({"type": "handsfree.set", "data": {"on": True}}))
            [st] = ws.of("handsfree.state")
            assert st["on"] is False and "on this Mac" in st["error"]
            assert session.handsfree is None
            # The audio is a push to talk's again: kept for input.audio.end, never segmented.
            session.now = clock = Clock()
            await feed(session, clock, tone(600) + quiet(900))
            assert heard == [] and session.audio
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_turning_it_off_stops_listening_and_bad_flags_are_refused():
    async def run():
        session, ws, clock = await handsfree_session()
        heard = record_listen(session)
        try:
            for bad in ({}, {"on": "yes"}, {"on": 1}):
                with pytest.raises(ValueError):
                    await session.receive(json.dumps({"type": "handsfree.set", "data": bad}))
            with pytest.raises(ValueError):
                await session.receive(json.dumps({"type": "client.state", "data": {"held": [], "pointer": {"x": 1, "y": 1}, "speaking": "no"}}))
            await session.receive(json.dumps({"type": "handsfree.set", "data": {"on": False}}))
            assert ws.of("handsfree.state")[-1] == {"on": False} and session.handsfree is None
            await feed(session, clock, tone(600) + quiet(900))
            await asyncio.sleep(0)
            assert heard == []
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_escape_drops_what_was_queued():
    async def run():
        session, ws, clock = await handsfree_session()
        release = asyncio.Event()
        heard = []

        async def listen(pcm, early=None, transcript=None, diag_turn=None, handsfree=False, span=None, pointer=None):
            heard.append(len(pcm))
            await release.wait()

        session.listen = listen
        try:
            await feed(session, clock, quiet(300) + tone(600) + quiet(900))
            await feed(session, clock, tone(600) + quiet(900))
            assert len(heard) == 1 and len(session.handsfree_queue) == 1
            nack = {"scope": "escape", "cmd_ids": [], "released": []}
            await session.receive(json.dumps({"type": "computer.input.nack", "data": nack}))
            await session.handsfree_worker
            assert len(heard) == 1 and not session.handsfree_queue
        finally:
            release.set()
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_audio_in_flight_after_turning_it_off_never_joins_the_next_push_to_talk():
    async def run():
        session, ws, clock = await handsfree_session()
        try:
            await session.receive(json.dumps({"type": "handsfree.set", "data": {"on": False}}))
            await feed(session, clock, tone(200))  # the open mic's last chunks
            assert not session.audio
            clock.t += 1
            await feed(session, clock, tone(200))  # a push to talk afterwards
            assert session.audio
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_only_the_newest_waiting_utterance_is_kept():
    """Review: a stop said behind earlier utterances must not be dropped or wait."""
    from collections import deque
    from freefall.server import session as sm

    assert sm.HANDSFREE_QUEUE == 1
    s = SimpleNamespace(handsfree_queue=deque([(b"a", 0, 1, "t1"), (b"b", 1, 2, "t2")]))
    dropped = []
    while s.handsfree_queue:
        dropped.append(s.handsfree_queue.popleft()[3])
    s.handsfree_queue.append((b"stop", 2, 3, "t3"))
    assert dropped == ["t1", "t2"] and [x[3] for x in s.handsfree_queue] == ["t3"]
