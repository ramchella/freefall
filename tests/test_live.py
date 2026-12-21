"""Live mode: offline tests (fake backend, local session, no network)."""

import array
import asyncio
import base64
import json
import math
from io import BytesIO
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from freefall.config import Config
from freefall.elements import ElementStore
from freefall.live import Resolver, make_backend, match_ax
from freefall.live.agent import ACT_LINE_LIMIT, QUEUED_AFTER_DENY, WAIT_FOR_USER, LiveAgent, act_failed, voiced
from freefall.live.base import LiveEvent, Usage, resample_pcm16
from freefall.live.fake import FakeLiveBackend
from freefall.live.gemini import GeminiLiveBackend, usage_from
from freefall.live.openai import OpenAIRealtimeBackend
from freefall.live.openai import usage_from as oa_usage
from freefall.live.qwen import QwenOmniBackend
from freefall.server.session import Session
from freefall.types import Frame

FIXTURE = [
    dict(role="AXStaticText", value="Fixture", x=907, y=526, w=54, h=20),
    dict(role="AXTextField", placeholder="Search", id="search-field", x=907, y=558, w=259, h=20),
    dict(role="AXButton", label="Search", id="search-button", x=1172, y=558, w=57, h=20),
    dict(role="AXStaticText", id="result-label", value="Results for Jev", x=907, y=590, w=120, h=15),
    dict(role="AXButton", title="Jev result 1", id="result-1", x=907, y=612, w=90, h=16),
    dict(role="AXButton", title="Jev result 2", id="result-2", x=907, y=632, w=90, h=16),
    dict(role="AXButton", title="Jev result 3", id="result-3", x=907, y=652, w=90, h=16),
]


def tone(seconds, amp=0.3, rate=24000):
    a = array.array(
        "h", (int(amp * 32767 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(int(seconds * rate)))
    )
    return a.tobytes()


def silence(seconds, rate=24000):
    return b"\0" * (int(seconds * rate) * 2)


def jpeg(w=1280, h=831):
    b = BytesIO()
    Image.new("RGB", (w, h), "black").save(b, "JPEG")
    return b.getvalue()


@pytest.mark.parametrize(
    "target, other, label",
    [
        ("保存 button", "取消", "保存"),
        ("СОХРАНИТЬ", "Отмена", "Сохранить"),
        ("Cafe\u0301", "Cafe", "Café"),
        ("दीन", "दिन", "दीन"),  # The vowel signs distinguish the two labels.
        ("Plan保存", "Plan取消", "Plan保存"),
    ],
)
def test_match_ax_preserves_unicode_labels(target, other, label):
    first = dict(role="AXButton", title=other, x=20, y=10, w=60, h=20)
    second = dict(first, title=label, y=40)
    match = match_ax(target, [first, second])
    assert match and match[0] is second
    assert match_ax(target, [first]) is None


def test_match_ax_ignores_a_shared_emoji_variation_selector():
    warning = dict(role="AXButton", title="\u26a0\ufe0f", x=20, y=10, w=60, h=20)
    assert match_ax("\u2764\ufe0f", [warning]) is None


def test_match_ax_targets_and_ordinals():
    get = lambda t: (match_ax(t, FIXTURE) or ({},))[0].get("id")  # noqa: E731
    assert get("search field") == "search-field"
    assert get("the Search button") == "search-button"
    assert get("second result") == "result-2"
    assert get("the second result in the list") == "result-2"
    assert get("last result") == "result-3"
    assert get("send button") is None
    assert get("the text box") == "search-field"
    assert match_ax("the text box", [*FIXTURE, dict(FIXTURE[1], id="other")]) is None


def test_field_lookup_requires_an_editable_role_and_preserves_recipient_names():
    button = dict(FIXTURE[2], title="Recipient")
    assert match_ax("recipient text field", [button]) is None
    to = dict(FIXTURE[1], title="To")
    body = dict(FIXTURE[1], title="Message")
    assert match_ax("the To field", [body, to])[0] == to
    lee = dict(FIXTURE[1], title="李", id="contact-a")
    lin = dict(FIXTURE[1], title="林", id="contact-b")
    assert match_ax("林", [lee, lin])[0] == lin


def test_live_screenshot_check_never_treats_an_uninformed_verdict_as_success():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            agent.decider.name = "local"
            assert not (await agent.tool_check("Is the message delivered?"))["ok"]
            grounder = AsyncMock()
            grounder.verify.return_value = "no"
            agent.resolver.grounder = grounder
            result = await agent.tool_check("Is the message delivered?")
            assert result == {"ok": True, "answer": "no"}
            grounder.verify.assert_awaited_once_with("Is the message delivered?", s.ring.newest())
        finally:
            await s.close()
    asyncio.run(run())


def test_delegate_request_keeps_the_spoken_words_across_turn_completion():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            text = "Open Chat and send Robin a message saying the train is ready."
            await agent._on_event(LiveEvent("transcript_in", text=text, final=True))
            await agent._on_event(LiveEvent("turn_complete"))
            s.start = AsyncMock(return_value={"task_id": 1, "state": "running"})
            agent._watch_delegate = AsyncMock()
            assert (await agent.tool_task("delegate_request", "send something else"))["ok"]
            s.start.assert_awaited_once_with(text, user=False)
            await agent._on_event(LiveEvent("activity", active=True))
            assert not (await agent.tool_task("delegate_request"))["ok"]
        finally:
            await s.close()
    asyncio.run(run())


def test_voiced_and_resample():
    assert voiced(tone(0.04)) and not voiced(silence(0.04))
    out = resample_pcm16(tone(0.1), 24000, 16000)
    assert abs(len(out) // 2 - 1600) <= 1


def test_usage_cost():
    u = usage_from(
        {
            "promptTokensDetails": [
                {"modality": "AUDIO", "tokenCount": 1000},
                {"modality": "IMAGE", "tokenCount": 2000},
                {"modality": "TEXT", "tokenCount": 500},
            ],
            "responseTokenCount": 30,
            "thoughtsTokenCount": 20,
        }
    )
    assert (u.in_audio, u.in_image, u.in_text, u.out_text) == (1000, 2000, 500, 50)
    assert abs(u.cost("gemini-4-live") - (1000 * 3 + 2000 * 1 + 500 * 0.75 + 50 * 4.5) / 1e6) < 1e-12
    o = oa_usage(
        {"input_token_details": {"audio_tokens": 10, "image_tokens": 5}, "output_token_details": {"text_tokens": 3}}
    )
    assert (o.in_audio, o.in_image, o.out_text) == (10, 5, 3)
    assert Usage().cost("unknown-model") == 0.0


class StubGeminiSession:
    def __init__(self, msgs):
        self.msgs = list(msgs)

    async def recv_message(self):
        if not self.msgs:
            from freefall.providers.base import ProviderError

            raise ProviderError("closed")
        return self.msgs.pop(0)


def test_gemini_events_parsing():
    b = GeminiLiveBackend(api_key="k")
    b.session = StubGeminiSession(
        [
            {"voiceActivity": {"type": "ACTIVITY_START"}},
            {"serverContent": {"inputTranscription": {"text": "search for Jev"}}},
            {"toolCall": {"functionCalls": [{"id": "c1", "name": "act", "args": {"lines": ["press enter"]}}]}},
            {"serverContent": {"interrupted": True}},
            {
                "serverContent": {"outputTranscription": {"text": "Done."}, "turnComplete": True},
                "usageMetadata": {"promptTokenCount": 10, "responseTokenCount": 2},
            },
        ]
    )

    async def run():
        return [e async for e in b.events()]

    kinds = [(e.kind, e.name or e.text) for e in asyncio.run(run())]
    assert ("activity", "") in kinds
    assert ("transcript_in", "search for Jev") in kinds
    assert ("tool_call", "act") in kinds
    assert ("interrupted", "") in kinds
    assert ("transcript_out", "Done.") in kinds and ("turn_complete", "") in kinds
    assert kinds[-1][0] == "closed"


def _gemini_events(msgs):
    b = GeminiLiveBackend(api_key="k")
    b.session = StubGeminiSession(msgs)

    async def run():
        return [e async for e in b.events()]

    return asyncio.run(run())


def _heard(msgs):
    return [(e.text, e.final) for e in _gemini_events(msgs) if e.kind == "transcript_in"]


def test_gemini_final_transcript_is_the_whole_utterance():
    # Google's own transcription test (#1807): "finished" marks the last piece.
    said = [
        {"serverContent": {"inputTranscription": {"text": "hello", "finished": False}}},
        {"serverContent": {"inputTranscription": {"text": " world", "finished": True}}},
    ]
    assert _heard(said) == [("hello", False), ("hello world", True)]


def test_gemini_final_transcript_with_no_text_closes_the_utterance():
    said = [
        {"serverContent": {"inputTranscription": {"text": "open"}}},
        {"serverContent": {"inputTranscription": {"text": " mail"}}},
        {"serverContent": {"inputTranscription": {"finished": True}}},
        {"serverContent": {"inputTranscription": {"finished": True}}},
    ]
    assert _heard(said) == [("open", False), (" mail", False), ("open mail", True)]


def test_gemini_utterances_never_run_together():
    said = [
        {"serverContent": {"inputTranscription": {"text": "one", "finished": True}}},
        {"serverContent": {"inputTranscription": {"text": "two"}}},
        {"voiceActivity": {"type": "ACTIVITY_START"}},
        {"serverContent": {"inputTranscription": {"text": "three", "finished": True}}},
    ]
    finals = [text for text, final in _heard(said) if final]
    assert finals == ["one", "three"]


def test_gemini_words_sent_before_turn_complete_stay_in_the_caption():
    # Input transcription has no guaranteed ordering with the other server
    # messages (Live API reference): talking over the model, the first words
    # can arrive before the interrupted turn's turnComplete.
    said = [
        {"serverContent": {"interrupted": True}},
        {"serverContent": {"inputTranscription": {"text": "wait,"}}},
        {"serverContent": {"turnComplete": True}},
        {"serverContent": {"inputTranscription": {"text": " stop", "finished": True}}},
    ]
    finals = [text for text, final in _heard(said) if final]
    assert finals == ["wait, stop"]


def _live_captions(events):
    """(text, final) of each user caption LiveAgent sends the app for these backend events."""

    async def run():
        s = Session(Config(provider="fake:scripted", decider="local", grounder=""), ws=AsyncMock())
        agent = LiveAgent(s, FakeLiveBackend(), None, None)
        try:
            for ev in events:
                if ev.kind in ("transcript_in", "turn_complete"):
                    await agent._on_event(ev)
        finally:
            await s.close()
        return [json.loads(c.args[0]) for c in s.ws.send.await_args_list]

    return [
        (e["data"]["text"], e["data"]["final"])
        for e in asyncio.run(run())
        if e["type"] == "live.transcript" and e["data"]["role"] == "user"
    ]


def test_live_agent_shows_the_whole_gemini_caption():
    """The last caption the Mac overlay shows keeps the first word (#1807)."""
    said = _gemini_events(
        [
            {"serverContent": {"inputTranscription": {"text": "hello", "finished": False}}},
            {"serverContent": {"inputTranscription": {"text": " world", "finished": True}}},
        ]
    )
    assert _live_captions(said) == [("hello", False), ("hello world", True)]


def test_a_new_utterance_never_shows_the_last_ones_words():
    """A final caption ends the utterance: the next partial starts a new caption,
    even when no ACTIVITY_START comes in between."""
    said = _gemini_events(
        [
            {"serverContent": {"inputTranscription": {"text": "上句。", "finished": True}}},
            {"serverContent": {"turnComplete": True}},
            {"serverContent": {"inputTranscription": {"text": "下"}}},
            {"serverContent": {"inputTranscription": {"text": "句。", "finished": True}}},
        ]
    )
    assert _live_captions(said) == [("上句。", True), ("下", False), ("下句。", True)]


@pytest.mark.parametrize("backend", [GeminiLiveBackend, OpenAIRealtimeBackend])
def test_live_uses_system_socks_proxy(backend, monkeypatch):
    from python_socks.async_.asyncio import Proxy

    # macOS reports a system SOCKS proxy with an http:// prefix.
    monkeypatch.setattr("urllib.request.getproxies", lambda: {"socks": "http://127.0.0.1:1080"})
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: False)
    dial = AsyncMock(side_effect=OSError("mock SOCKS dial"))
    monkeypatch.setattr(Proxy, "connect", dial)

    async def run():
        # Stay offline even if a backend stops using the system proxy.
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "create_connection", AsyncMock(side_effect=AssertionError("unexpected network")))
        with pytest.raises(OSError, match="mock SOCKS dial"):
            await backend(api_key="k", base_url="https://live.invalid").connect("sys", [])

    asyncio.run(run())
    dial.assert_awaited_once()
    assert dial.await_args.args == ("live.invalid", 443)


@pytest.mark.parametrize("site", ["gemini-live", "openai-live", "openai-realtime-planner"])
@pytest.mark.parametrize("base_url", ["https://127.0.0.1:9/v1", "https://localhost:9/v1", "https://[::1]:9/v1"])
def test_loopback_base_url_never_goes_through_the_proxy(site, base_url, monkeypatch):
    # With SOCKS_PROXY set and no NO_PROXY, a local server's key and frames
    # must not be handed to the proxy (the httpx clients and dexter skip it too).
    from python_socks.async_.asyncio import Proxy

    from freefall.providers.openai_realtime import OpenAIRealtime

    monkeypatch.setattr("urllib.request.getproxies", lambda: {"socks": "http://127.0.0.1:1080"})
    monkeypatch.setattr("urllib.request.proxy_bypass", lambda host: False)
    proxied = AsyncMock(side_effect=AssertionError("dialed the proxy"))
    monkeypatch.setattr(Proxy, "connect", proxied)

    async def run():
        loop = asyncio.get_running_loop()
        monkeypatch.setattr(loop, "create_connection", AsyncMock(side_effect=OSError("direct dial")))
        with pytest.raises(OSError, match="direct dial"):
            if site == "gemini-live":
                await GeminiLiveBackend(api_key="k", base_url=base_url).connect("sys", [])
            elif site == "openai-live":
                await OpenAIRealtimeBackend(api_key="k", base_url=base_url).connect("sys", [])
            else:
                async for _ in OpenAIRealtime(api_key="k", base_url=base_url).stream([]):
                    pass

    asyncio.run(run())
    proxied.assert_not_awaited()


def test_openai_session_update_has_tools_and_vad():
    b = OpenAIRealtimeBackend(api_key="k")
    from freefall.live import TOOLS

    s = b.session_update("sys", TOOLS)["session"]
    assert {t["name"] for t in s["tools"]} == {
        "act",
        "find",
        "check",
        "say",
        "task",
        "draw",
        "scroll_page",
        "open_browser_tab",
    }
    assert s["audio"]["input"]["turn_detection"]["interrupt_response"] is True
    assert b.prefers_crops and b.max_fps <= 1


def openai_sent_types(backend: OpenAIRealtimeBackend) -> list[str]:
    """Event types written to the fake Realtime socket, in send order."""
    return [json.loads(call.args[0])["type"] for call in backend._ws.send.await_args_list]


def test_openai_dispatches_only_completed_function_calls():
    def call(call_id, status):
        fields = dict(call_id=call_id, name="say", arguments='{"text":"hello"}')
        yield dict(type="response.function_call_arguments.done", **fields)
        yield dict(type="response.output_item.done", item=dict(type="function_call", status=status, **fields))

    messages = [
        *call("c1", "completed"),
        *call("c2", "incomplete"),
        dict(type="response.done", response=dict(status="cancelled")),
        *call("c3", "completed"),
        dict(type="response.done", response=dict(status="completed")),
    ]

    async def run():
        b = OpenAIRealtimeBackend(api_key="k")
        b._ws = Mock(recv=AsyncMock(side_effect=map(json.dumps, messages)))
        events = b.events()
        assert await anext(events) == LiveEvent("tool_call", call_id="c1", name="say", args={"text": "hello"})
        assert await anext(events) == LiveEvent("interrupted")
        assert await anext(events) == LiveEvent("turn_complete")
        assert await anext(events) == LiveEvent("tool_call", call_id="c3", name="say", args={"text": "hello"})
        assert await anext(events) == LiveEvent("turn_complete")

    asyncio.run(run())


def test_openai_reports_a_failed_or_incomplete_response():
    messages = [dict(type="response.done", response=dict(status=st)) for st in ("failed", "incomplete")]

    async def run():
        b = OpenAIRealtimeBackend(api_key="k")
        b._ws = Mock(recv=AsyncMock(side_effect=map(json.dumps, messages)))
        events = b.events()
        return [await anext(events) for _ in range(4)]

    assert asyncio.run(run()) == [
        LiveEvent("error", text="Realtime response: failed"),
        LiveEvent("turn_complete"),
        LiveEvent("error", text="Realtime response: incomplete"),
        LiveEvent("turn_complete"),
    ]


def test_openai_defers_response_create_while_a_response_is_active():
    """#1634: a fast tool result used to send response.create over the
    response that asked for it -> conversation_already_has_active_response."""
    from freefall.live.base import LiveEvent

    async def run():
        b = OpenAIRealtimeBackend(api_key="k")
        b._ws = AsyncMock()
        b._response_active = True  # the agent's events loop saw response.created
        b._ws.recv = AsyncMock(
            side_effect=map(json.dumps, [dict(type="response.done", response=dict(status="completed"))])
        )
        await b.send_tool_result("c1", "say", {"ok": True})
        # While the response was active only the item went out, no create.
        assert openai_sent_types(b) == ["conversation.item.create"]
        events = b.events()
        assert await anext(events) == LiveEvent("turn_complete")
        await events.aclose()
        # response.done flushed the queued create for the follow-up turn.
        assert openai_sent_types(b) == ["conversation.item.create", "response.create"]

    asyncio.run(run())


def test_openai_a_rejected_create_becomes_the_queued_follow_up():
    """#1634: a create racing a server-started response was reported as an
    error and the follow-up turn dropped; it retries after response.done."""
    from freefall.live.base import LiveEvent

    async def run():
        b = OpenAIRealtimeBackend(api_key="k")
        b._ws = AsyncMock()
        b._ws.recv = AsyncMock(
            side_effect=map(
                json.dumps,
                [
                    dict(type="error", error=dict(code="conversation_already_has_active_response")),
                    dict(type="response.done", response=dict(status="completed")),
                ],
            )
        )
        await b.send_text("hi")  # optimistic: the server had already started one
        assert openai_sent_types(b).count("response.create") == 1  # the racing create
        events = b.events()
        assert await anext(events) == LiveEvent("turn_complete")  # the race is not an error
        await events.aclose()
        assert openai_sent_types(b).count("response.create") == 2  # the retried follow-up

    asyncio.run(run())


def test_openai_two_requests_while_active_still_send_one_follow_up():
    """#1634: several queued creates collapse into one deferred request."""
    from freefall.live.base import LiveEvent

    async def run():
        b = OpenAIRealtimeBackend(api_key="k")
        b._ws = AsyncMock()
        b._response_active = True
        b._ws.recv = AsyncMock(
            side_effect=map(json.dumps, [dict(type="response.done", response=dict(status="completed"))])
        )
        await b.send_text("one")
        await b.send_tool_result("c1", "act", {"ok": True})
        await b.send_text("two")
        assert "response.create" not in openai_sent_types(b)
        events = b.events()
        assert await anext(events) == LiveEvent("turn_complete")
        await events.aclose()
        assert openai_sent_types(b).count("response.create") == 1

    asyncio.run(run())


def test_openai_next_text_starts_a_response_after_a_create_that_never_completes():
    """A create that never left, or was rejected with no completion, must not
    leave the client thinking a response is still active. A genuine in-flight
    response still keeps its follow-up queued until response.done."""
    from freefall.live.base import LiveEvent

    async def run():
        creates = {"n": 0}

        async def flaky_send(payload):
            if json.loads(payload)["type"] == "response.create":
                creates["n"] += 1
                if creates["n"] == 1:
                    raise OSError("send failed")

        failed = OpenAIRealtimeBackend(api_key="k")
        failed._ws = AsyncMock()
        failed._ws.send = AsyncMock(side_effect=flaky_send)
        with pytest.raises(OSError, match="send failed"):
            await failed.send_text("first")
        await failed.send_text("second")
        # The failed create did not stick: the next text started a response.
        assert openai_sent_types(failed).count("response.create") == 2

        rejected = OpenAIRealtimeBackend(api_key="k")
        rejected._ws = AsyncMock()
        rejected._ws.recv = AsyncMock(
            side_effect=map(
                json.dumps,
                [
                    dict(type="error", error=dict(code="invalid_request_error")),
                    dict(type="response.created"),
                    dict(type="response.output_text.delta", delta="ok"),
                    dict(type="response.done", response=dict(status="completed")),
                ],
            )
        )
        await rejected.send_text("hi")
        assert openai_sent_types(rejected).count("response.create") == 1
        events = rejected.events()
        assert await anext(events) == LiveEvent("error", text="invalid_request_error")
        await rejected.send_text("again")
        # The rejection produced no completion, so this text starts a response.
        assert openai_sent_types(rejected).count("response.create") == 2
        assert await anext(events) == LiveEvent("transcript_out", text="ok")
        await rejected.send_text("follow-up")
        # A genuine active response still queues the follow-up.
        assert openai_sent_types(rejected).count("response.create") == 2
        assert await anext(events) == LiveEvent("turn_complete")
        await events.aclose()
        assert openai_sent_types(rejected).count("response.create") == 3

    asyncio.run(run())


def test_qwen_dispatches_on_arguments_done():
    b = QwenOmniBackend(api_key="k")
    call = dict(type="response.function_call_arguments.done", call_id="c1", name="say", arguments='{"text":"hi"}')
    b._ws = Mock(recv=AsyncMock(side_effect=[json.dumps(call)]))
    assert asyncio.run(anext(b.events())) == LiveEvent("tool_call", call_id="c1", name="say", args={"text": "hi"})


def test_qwen_decodes_its_text_transcript_and_audio_events():
    # DashScope uses the beta event names; the shared decoder used to drop them,
    # so Qwen Live showed no reply text and played no audio.
    b = QwenOmniBackend(api_key="k")
    messages = [
        dict(type="response.text.delta", delta="hi "),
        dict(type="response.audio_transcript.delta", delta="there"),
        dict(type="response.audio.delta", delta=base64.b64encode(b"\x01\x02").decode()),
    ]
    b._ws = Mock(recv=AsyncMock(side_effect=map(json.dumps, messages)))

    async def run():
        events = b.events()
        return [await anext(events) for _ in messages]

    assert asyncio.run(run()) == [
        LiveEvent("transcript_out", text="hi "),
        LiveEvent("transcript_out", text="there"),
        LiveEvent("audio_out", audio=b"\x01\x02"),
    ]


@pytest.mark.parametrize(("limit", "expected"), [(1, "FFFFF"), (2, "FCFFC"), (3, "FCCFC")])
def test_openai_crops_keep_a_full_screen_in_context(limit, expected):
    from freefall.live.agent import LiveAgent

    # F = full screen, C = crop. Two small changes, a new screen, then a small change.
    screen = Image.new("RGB", (320, 160))
    frames = []
    boxes = [None, (16, 16, 48, 48), (256, 96, 288, 128), (0, 0, 320, 160), (80, 64, 112, 96)]
    for seq, box in enumerate(boxes, 1):
        if box:
            screen.paste("black" if seq == 5 else "white", box)
        buf = BytesIO()
        screen.save(buf, "JPEG")
        frames.append(Frame(buf.getvalue(), *screen.size, t=float(seq), seq=seq))

    async def run():
        session = Mock()
        session.ring.wait_for = AsyncMock(side_effect=frames)
        session.ring.newest.side_effect = frames
        session.frame_hold.return_value = None  # no frame is held
        backend = OpenAIRealtimeBackend(api_key="k")
        backend.keep_images = limit
        backend._ws = AsyncMock()
        agent = LiveAgent(session, backend, None, None)
        agent.frame_gap = lambda: 0
        with pytest.raises(StopAsyncIteration):
            await agent._frames()
        return [json.loads(call.args[0]) for call in backend._ws.send.await_args_list]

    # Replay the wire messages. Even between deletes a crop needs its full screen.
    retained = {}
    sent = ""
    for message in asyncio.run(run()):
        if message["type"] == "conversation.item.delete":
            del retained[message["item_id"]]
        else:
            assert len(retained) <= limit
            item = message["item"]
            content = item["content"]
            kind = "C" if content[0]["type"] == "input_text" else "F"
            if kind == "F":
                assert content[-1]["image_url"] == frames[len(sent)].data_url()
            retained[item["id"]] = kind
            sent += kind
        assert next(iter(retained.values())) == "F"
    assert sent == expected
    assert len(retained) <= limit


def test_openai_crops_cannot_outlive_their_screen(monkeypatch):
    cm = AsyncMock()
    first, second = AsyncMock(), AsyncMock()
    cm.__aenter__.side_effect = [first, second]
    monkeypatch.setattr("freefall.live.openai.connect", Mock(return_value=cm))

    async def run():
        backend = OpenAIRealtimeBackend(api_key="k")
        full = Frame(jpeg(320, 160), 320, 160, 0)
        crop = Frame(jpeg(16, 16), 16, 16, 1, meta={"crop": [8, 8, 16, 16]})
        await backend.connect("sys", [])
        assert await backend.send_frame(full)
        assert await backend.send_frame(crop, "update")
        assert not await backend.send_frame(crop, "update")
        await backend.close()
        await backend.connect("sys", [])
        assert not await backend.send_frame(crop, "update")
        assert await backend.send_frame(full)
        await backend.close()

    asyncio.run(run())
    # No deletes referencing image IDs from the old connection.
    assert [json.loads(c.args[0])["type"] for c in second.send.await_args_list] == [
        "session.update",
        "conversation.item.create",
    ]


def local_session():
    cfg = Config(provider="fake:scripted", decider="local", grounder="", live_provider="fake:fixture")
    s = Session(cfg)
    s.capabilities = {"ax.query"}
    s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now()))
    seen = []

    async def ax_query():
        seen.append(1)
        return FIXTURE

    s.ax_query = ax_query
    return s, seen


@pytest.mark.parametrize("in_flight", [False, True])
def test_live_wakes_on_a_matching_table_but_uses_fresh_coordinates(monkeypatch, in_flight):
    # Make polling too late to pass, without relying on sub-250 ms scheduling.
    monkeypatch.setattr("freefall.live.resolve.AX_POLL_S", 30)

    async def run():
        s, _ = local_session()
        s.local, s.target_app = False, "FixtureApp"
        asked, release = asyncio.Event(), asyncio.Event()
        results = [dict(e, n=i) for i, e in enumerate(FIXTURE[4:], 1)]

        async def query():
            if not asked.is_set():
                asked.set()
                await release.wait()
                return []
            # The button moved between the push and the next AX read.
            return [results[0], dict(results[1], x=400)]

        s.ax_query = AsyncMock(side_effect=query)
        await s.live_start()
        try:
            if not in_flight:
                release.set()
            lookup = asyncio.create_task(s.live.resolver.find("second result", wait_s=30))
            await asyncio.wait_for(asked.wait(), 2)
            data = dict(table="t1", frame_seq=1, frame=[1280, 831], elements=results)
            await s.receive(json.dumps(dict(type="ax.elements", data=data)))
            release.set()
            found = await asyncio.wait_for(lookup, 2)
            assert (found.x, found.y) == (445, 640)
            assert s.ax_query.await_count == 2
        finally:
            await s.close()

    asyncio.run(run())


def test_live_start_keeps_a_command_started_during_connect(monkeypatch):
    async def run():
        s, _ = local_session()
        s.local = False
        pending = asyncio.Event()

        async def emit(kind, **data):
            if kind == "computer.commands":
                pending.set()

        s.emit = emit
        monkeypatch.setattr(FakeLiveBackend, "connect", lambda *_: asyncio.wait_for(pending.wait(), 2))
        action = asyncio.create_task(s.call("act", lines=["hold shift"]))
        try:
            await s.live_start()
            assert s.live is not None and s.status == "Working"
            assert s.held == {"shift"}
            s.resolve(s.cmd_id, {"ok": True})
            assert "(ok" in (await asyncio.wait_for(action, 2))[-1]
            assert s.status == "Listening" and not s.held
        finally:
            await s.close()
            await asyncio.gather(action, return_exceptions=True)

    asyncio.run(run())


def test_voice_diagnostics_follow_client_toggle_and_omit_tool_arguments():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        try:
            ev = LiveEvent("tool_call", name="say", args={"text": "private-test-phrase"}, call_id="first")
            await s.live._tool(ev)

            def diagnostics():
                return [c.kwargs for c in s.emit.await_args_list if c.args == ("live.diagnostic",)]

            assert not diagnostics()
            await s.receive(json.dumps({"type": "client.state", "data": {"voice_diagnostics": True}}))
            await s.live._tool(ev)
            assert [d["stage"] for d in diagnostics()] == ["tool_start", "tool_end"]
            assert "private-test-phrase" not in str(diagnostics())
            await s.receive(json.dumps({"type": "client.state", "data": {}}))
            await s.live._tool(ev)
            assert len(diagnostics()) == 2
        finally:
            await s.close()

    asyncio.run(run())


def test_failed_live_audio_stream_closes_the_microphone_session():
    async def run():
        s, _ = local_session()
        s.state["voice_diagnostics"] = True
        s.emit = AsyncMock()
        await s.live_start()
        agent = s.live
        agent.backend.send_audio = AsyncMock(side_effect=OSError("private exception details"))
        agent.feed_audio(silence(0.04))
        await asyncio.wait_for(asyncio.gather(*agent.loops, return_exceptions=True), 2)
        assert s.live is None
        s.emit.assert_any_await("live.diagnostic", stage="stream_failed", outcome="audio")
        assert any(c.args == ("live.state",) and c.kwargs.get("on") is False for c in s.emit.await_args_list)
        assert "private exception details" not in str(s.emit.await_args_list)
        await s.close()

    asyncio.run(run())


def test_provider_disconnect_releases_live_session_for_restart():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        old = s.live
        old.backend.close = AsyncMock(wraps=old.backend.close)
        try:
            await old.backend.q.put(LiveEvent("closed"))
            await asyncio.wait_for(old.loops[0], 2)
            assert s.live is None
            assert all(task.done() for task in old.loops)
            old.backend.close.assert_awaited_once()
            await s.live_stop()  # A late client stop must not notify twice.
            await s.live_start()
            assert s.live is not None and s.live is not old
            states = [c.kwargs for c in s.emit.await_args_list if c.args[0] == "live.state"]
            assert [state["on"] for state in states] == [True, False, True]
            assert states[1]["error"] == "live session closed"
        finally:
            await s.live_stop()

    asyncio.run(run())


@pytest.mark.parametrize("text", ["draft notes", "scroll down"])
@pytest.mark.parametrize("disconnect", [False, True])
@pytest.mark.parametrize("in_flight", [False, True])
def test_live_close_finishes_cancelled_delegate(monkeypatch, text, disconnect, in_flight):
    from freefall.providers.fake import FakeProvider

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: FakeProvider(script="wait 100\n"))

    async def run():
        s, _ = local_session()
        sent = asyncio.Event()
        states = []

        async def emit(kind, **data):
            if kind == "computer.commands":
                sent.set()  # Leave the command waiting for its acknowledgement.
            elif kind == "task.updated":
                states.append(data["state"])

        s.local = False
        s.emit = emit
        s.ws = object()  # publish_tasks sends only to a connected client
        try:
            await s.live_start()
            agent = s.live
            assert (await agent.tool_task("delegate", text))["ok"]
            # Without this wait, close runs before the job or its watcher gets a turn.
            if in_flight:
                await sent.wait()
            if disconnect:
                await agent.backend.q.put(LiveEvent("closed"))
                await agent.loops[0]
            else:
                await s.live_stop()
            await asyncio.wait({s.job})
            assert sent.is_set() == in_flight
            assert s.job.cancelled() and s.tasks.active() is None
            # Closed before the job's first step: no "active" update was ever sent.
            assert states == (["active", "stopped"] if in_flight else ["stopped"])
            assert s.current is None and not s.turn_busy() and not s.pending
            assert s.status == "Listening"
        finally:
            await s.close()

    asyncio.run(asyncio.wait_for(run(), 2))


@pytest.mark.parametrize(("text", "code"), [("draft notes", "timeout"), ("click", "instant")])
def test_live_close_while_reporting_delegate_error(text, code):
    # Upstream #947: Live closing while the job's error handler is still
    # sending its reply left the task active and the label on Thinking.
    async def run():
        s, _ = local_session()
        if code == "timeout":
            s.fresh_after = s.ring.newest().t  # Time out waiting for a newer frame.
            s.cfg.max_seconds = 0
        # A click without a pointer fails before the first task update.
        sending = asyncio.Event()
        updates = []

        async def emit(kind, **data):
            if kind == "error" and data["code"] == code:
                sending.set()
                await asyncio.Event().wait()
            elif kind == "task.updated":
                updates.append(data)

        s.local, s.ws, s.emit = False, object(), emit
        try:
            await s.live_start()
            assert (await s.live.tool_task("delegate", text))["ok"]
            await sending.wait()
            await s.live_stop()
            await asyncio.wait({s.job})
            assert s.job.cancelled()
            assert s.current is None and s.tasks.active() is None
            assert [u["state"] for u in updates] == (["active", "stopped"] if code == "timeout" else ["stopped"])
            assert s.status == "Listening"
        finally:
            await s.close()

    asyncio.run(asyncio.wait_for(run(), 2))


def test_live_ignores_unchanged_and_unrelated_tables(monkeypatch):
    monkeypatch.setattr("freefall.live.resolve.AX_POLL_S", 30)

    async def run():
        store = ElementStore()
        store.receive(dict(table="a", frame_seq=1, frame=[1280, 831], elements=[dict(FIXTURE[2], n=1)]))
        query = AsyncMock(return_value=[])
        resolver = Resolver(query, None, lambda: None, elements=store)
        lookup = asyncio.create_task(resolver.find("Search button", wait_s=30))
        await asyncio.sleep(0)
        store.receive(dict(table="a", frame_seq=2, frame=[1280, 831], unchanged=True))
        await asyncio.sleep(0)
        store.receive(dict(table="b", frame_seq=3, frame=[1280, 831], elements=[dict(FIXTURE[4], n=1)]))
        await asyncio.sleep(0)
        lookup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await lookup
        assert query.await_count == 1

    asyncio.run(run())


def test_live_ax_poll_still_finds_a_target_missing_from_the_table():
    async def run():
        store = ElementStore()
        query = AsyncMock(side_effect=[[], FIXTURE])
        resolver = Resolver(query, None, lambda: None, elements=store)
        found = await resolver.find("second result", wait_s=0.05)
        assert found.via == "ax" and query.await_count == 2

    asyncio.run(run())


def test_late_disconnect_cleanup_does_not_turn_off_replacement():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        old = s.live
        closing, release = asyncio.Event(), asyncio.Event()

        async def slow_close():
            closing.set()
            await release.wait()

        old.backend.close = slow_close
        await old.backend.q.put(LiveEvent("closed"))
        try:
            await asyncio.wait_for(closing.wait(), 2)
            await s.live_stop()
            await s.live_start()
            replacement = s.live
            release.set()
            await asyncio.wait_for(old.loops[0], 2)
            assert replacement is not None and s.live is replacement and replacement is not old
            states = [c.kwargs["on"] for c in s.emit.await_args_list if c.args[0] == "live.state"]
            assert states[-1] is True and states.count(False) <= 1
        finally:
            release.set()
            await s.live_stop()

    asyncio.run(run())


def test_live_agent_end_to_end_with_fake_backend():
    async def run():
        s, seen = local_session()
        await s.live_start()
        assert isinstance(s.live.backend, FakeLiveBackend)
        # utterance 1, pause, utterance 2, pause: sent like a client mic
        for chunk in (tone(0.6), silence(0.5), tone(0.6), silence(0.5)):
            for i in range(0, len(chunk), 1920):
                s.media(bytes([2]) + b"\0" * 12 + chunk[i : i + 1920])
            await asyncio.sleep(0.05)
        for _ in range(100):
            if len(s.live.backend.results) >= 3:
                break
            await asyncio.sleep(0.05)
        results = s.live.backend.results
        trace = s.live.trace
        await s.live_stop()
        return results, trace, seen

    results, trace, seen = asyncio.run(run())
    acts = [r for n, r in results if n == "act"]
    assert len(acts) == 2 and all(a["ok"] for a in acts), results
    assert acts[0]["done"][0].startswith("click 1036 568")  # search field center
    assert acts[1]["done"][0].startswith("click 952 640")  # second result center
    assert seen and any(t.get("vad") == "end" for t in trace)


def test_live_scroll_requires_a_current_private_window_at_the_frame_centre():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            assert not (await agent.tool_scroll_page("down"))["ok"]
            s.local, s.capture_mode, s.target_app = False, "app", "FixtureApp"
            s.ax_query = AsyncMock(return_value=[])
            f = s.ring.newest()
            s.ax_frame, s.ax_windows = [f.width, f.height], [[0, 0, f.width, f.height]]
            line, err = await agent._resolve_line("scroll down")
            assert not err and line == f"scroll {f.width // 2} {f.height // 2} 0 {round(f.height * 0.85)}"
            s.capture_mode, s.mode, s.target_app = "screen", "drive", None
            s.ax_app, s.ax_windows = "Google Chrome for Testing", [[100, 50, 400, 300]]
            assert await agent._resolve_line("scroll down") == ("press pagedown", None)
            s.ax_app = "FixtureApp"
            assert await agent._resolve_line("scroll down") == ("scroll 300 200 0 255", None)
            s.ax_windows *= 2
            assert not (await agent.tool_scroll_page("up"))["ok"]
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_live_browser_shortcuts_stay_in_the_shared_browser():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            s.local, s.capture_mode, s.target_app = False, "app", "Google Chrome for Testing"
            s.platform, s.mode = "macos", "background"
            s.ax_query = AsyncMock(return_value=[])
            f = s.ring.newest()
            s.ax_frame, s.ax_windows = [f.width, f.height], [[0, 0, f.width, f.height]]
            assert await agent._resolve_line("scroll up") == ("press pageup", None)
            # Drive with the shared browser in front: page keys, not a wheel at the
            # window centre that a nested pane there would take (final sanity run).
            s.mode = "drive"
            s.state["frontmost_app"] = "Google Chrome for Testing"
            assert await agent._resolve_line("scroll up") == ("press pageup", None)
            s.state["ax_focus"] = {"role": "AXTextArea"}  # keys would move the caret
            assert (await agent._resolve_line("scroll up"))[0].startswith("scroll ")
            s.state.pop("ax_focus")
            s.state["frontmost_app"] = "Finder"  # keys would go to another app
            assert (await agent._resolve_line("scroll up"))[0].startswith("scroll ")
            s.mode = "background"
            agent.tool_act = AsyncMock(return_value={"ok": True})
            for platform, key in (("macos", "cmd+t"), ("windows", "control+t")):
                s.platform = platform
                assert (await agent.tool_open_browser_tab())["ok"]
                agent.tool_act.assert_awaited_with(["press " + key])
            s.target_app = "FixtureApp"
            assert not (await agent.tool_open_browser_tab())["ok"]
        finally:
            await s.close()

    asyncio.run(run())


def test_one_spoken_page_request_runs_once_until_the_next_utterance():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            agent._resolve_line = AsyncMock(return_value=("press pagedown", None))
            s.live_act = AsyncMock(return_value=["press pagedown (ok)"])
            for count in (1, 2):
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="Scroll down.", final=True))
                # A second provider spelling of the same page command still
                # goes through the per-request gate.
                await agent.tool_act(["press pagedown", "press pagedown"])
                agent._resolve_line.assert_awaited_with("scroll down")
                await agent._on_event(LiveEvent("turn_complete"))
                await agent.tool_scroll_page("down")
                assert s.live_act.await_count == count
        finally:
            await s.close()

    asyncio.run(run())


def test_live_pauses_repeated_target_searches_and_keeps_listening():
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        try:
            agent = s.live
            agent.tool_find = AsyncMock(return_value={"ok": True, "found": False})
            ev = LiveEvent("tool_call", name="find", args={"target": "absent"})
            await agent._tool(ev)
            await agent._on_event(LiveEvent("activity", active=True))
            await agent._tool(ev)
            await agent._tool(ev)
            assert s.live is agent
            await agent._tool(ev)
            assert s.live is agent and agent.declined_turn == agent.speech_turn
            assert "Target not found" in agent.backend.results[-1][1]["note"]
        finally:
            await s.close()

    asyncio.run(run())


def test_spoken_stop_cancels_queued_page_scrolls(monkeypatch):
    monkeypatch.setattr("freefall.live.agent.PAGE_INTERVAL_S", 10.0)

    async def run():
        s, _ = local_session()
        s.local, s.capture_mode, s.target_app = False, "app", "FixtureApp"
        f = s.ring.newest()
        s.ax_frame, s.ax_windows = [f.width, f.height], [[0, 0, f.width, f.height]]
        first_scroll = asyncio.Event()

        async def post(lines):
            first_scroll.set()
            return [f"{lines[0]} (ok)"]

        s.live_act = AsyncMock(side_effect=post)
        await s.live_start()
        try:
            agent = s.live
            for i in range(3):
                await agent._on_event(
                    LiveEvent("tool_call", call_id=str(i), name="scroll_page", args={"direction": "down"})
                )
            await asyncio.wait_for(first_scroll.wait(), timeout=2)
            await agent._on_event(LiveEvent("transcript_in", text="Stop.", final=False))
            assert s.live_act.await_count == 1
            assert s.status == "Paused"
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_punctuated_live_stop_pauses_even_without_a_final_transcript_flag():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            await agent._on_event(LiveEvent("transcript_in", text="Stop the timer.", final=False))
            assert not agent.heard_stop
            await agent._on_event(LiveEvent("turn_complete"))
            await agent._on_event(LiveEvent("transcript_in", text="Stop.", final=False))
            assert agent.heard_stop and s.status == "Paused"
        finally:
            await s.live_stop()

    asyncio.run(run())


def test_spoken_stop_without_punctuation_waits_for_end_of_speech():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            agent = s.live
            await agent._on_event(LiveEvent("activity", active=True))
            await agent._on_event(LiveEvent("transcript_in", text="stop", final=False))
            assert not agent.heard_stop
            await agent._on_event(LiveEvent("activity", active=False))
            assert agent.heard_stop and s.status == "Paused"
        finally:
            await s.close()

    asyncio.run(run())


def test_act_rejects_raw_coordinates_and_unknown_refs():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        raw = await a.tool_act(["click 100 100"])
        ref = await a.tool_act(["click @t9"])
        found = await a.tool_find("Search button")
        by_ref = await a.tool_act([f"click @{found['ref']}"])
        near = await a.tool_act(["click 1200 567"])  # within 16 px of a find result
        await s.live_stop()
        return raw, ref, found, by_ref, near

    raw, ref, found, by_ref, near = asyncio.run(run())
    assert not raw["ok"] and "raw coordinates" in raw["error"]
    assert not ref["ok"] and "unknown ref" in ref["error"]
    assert found["found"] and found["via"] == "ax"
    assert by_ref["ok"] and near["ok"]


def test_draw_tool_draws_at_found_targets_and_never_acts():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        circle = await a.tool_draw(['circle @"Search button" 30'])
        click = await a.tool_draw(["click 10 10"])
        boxed = await a.tool_draw(["box 1 1 5 5 @x"])  # this local session has no overlay to draw it
        await s.live_stop()
        return circle, click, boxed, s.acted

    circle, click, boxed, acted = asyncio.run(run())
    assert circle["ok"] and circle["done"][0].startswith("circle ") and circle["done"][0].split()[3] == "30"
    assert not click["ok"] and "not a draw line" in click["error"]
    assert not boxed["ok"] and "not drawn" in boxed["done"][0]
    assert not acted


def test_draw_tool_refuses_more_lines_than_it_runs():
    async def run():
        s, _ = local_session()
        await s.live_start()
        result = await s.live.tool_draw(["circle 20 20 5"] * (ACT_LINE_LIMIT + 1))
        await s.live_stop()
        return result

    result = asyncio.run(run())
    assert not result["ok"] and result["done"] == [] and "No lines ran" in result["error"]


def test_draw_tool_judges_by_outcome_not_drawn_text():
    """A drawn label reading "error" or "denied" was reported failed, so the
    model drew it again; a held frame (nothing drawn) was reported ok."""

    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            real_act = s.live_act
            s.live_act = AsyncMock(side_effect=lambda lines: [f"{l} (ok)" for l in lines])
            lbl = await a.tool_draw(['label 10 20 "Fix the error"'])
            ans = await a.tool_draw(['answer "Access denied: check permissions"'])
            s.live_act = AsyncMock(return_value=["busy: another action is running (task stop to cancel it)"])
            busy = await a.tool_draw(["clear"])
            s.live_act = real_act
            s.note_frames_held("focused password field has no bounds")
            held = await a.tool_draw(["circle 10 10 20"])
            return lbl, ans, busy, held
        finally:
            await s.live_stop()

    lbl, ans, busy, held = asyncio.run(run())
    assert lbl["ok"] is True and ans["ok"] is True
    assert busy["ok"] is False
    assert held["ok"] is False and held["done"][0].startswith("held")


def test_draw_tool_skips_when_act_denied_during_target_resolution():
    async def run():
        s, _ = local_session()
        await s.live_start()
        try:
            a = s.live
            real_find = a.resolver.find

            async def find_with_deny(desc, **kw):
                a.denials += 1
                return await real_find(desc, **kw)

            a.resolver.find = find_with_deny
            s.live_act = AsyncMock()
            res = await a.tool_draw(['circle @"Search button" 30'])
            s.live_act.assert_not_awaited()
            return res
        finally:
            await s.live_stop()

    assert asyncio.run(run()) == {"ok": False, "done": [], "error": QUEUED_AFTER_DENY}


def test_frame_pacing_fast_when_speaking_slow_when_idle():
    async def run():
        s, _ = local_session()
        await s.live_start()
        a = s.live
        idle = a.frame_gap()
        a.last_voice_t = s.clock.now()
        talking = a.frame_gap()
        await s.live_stop()
        return idle, talking

    idle, talking = asyncio.run(run())
    assert idle == 3.0 and talking == 1.0


def test_live_protocol_events_route_audio_and_stop():
    class WS:
        def __init__(self):
            self.sent = []

        async def send(self, m):
            self.sent.append(m)

    async def run():
        s, _ = local_session()
        s.ws, s.local = WS(), False
        await s.receive(json.dumps({"type": "live.start", "data": {}}))
        s.media(bytes([2]) + b"\0" * 12 + tone(0.04))
        await asyncio.sleep(0.05)
        heard = s.live.metrics.audio_s
        await s.receive(
            json.dumps({"type": "computer.input.nack", "data": {"scope": "escape", "cmd_ids": [], "released": []}})
        )
        types = [json.loads(m)["type"] for m in s.ws.sent if isinstance(m, str)]
        return heard, s.live, types, len(s.audio)

    heard, live, types, buffered = asyncio.run(run())
    assert heard > 0 and buffered == 0  # live audio is not buffered for push-to-talk
    assert live is None  # Esc twice ends the live session
    assert types.count("live.state") == 2


@pytest.mark.parametrize(
    ("data", "voiced"),
    [({}, False), ({"speak": False}, False), ({"speak": "yes"}, False), ({"speak": True}, True)],
)
def test_live_voice_reaches_the_client_only_when_it_asked_for_it(data, voiced):
    # Spoken replies are opt-in and off by default: the model's voice (0x03)
    # goes out only after live.start with speak: true. Transcripts always do.
    class WS:
        def __init__(self):
            self.sent = []

        async def send(self, m):
            self.sent.append(m)

    async def run():
        s, _ = local_session()
        s.ws, s.local = WS(), False
        await s.receive(json.dumps({"type": "live.start", "data": data}))
        try:
            await s.live.backend.q.put(LiveEvent("audio_out", audio=b"\x01\x02" * 8))
            await s.live.backend.q.put(LiveEvent("transcript_out", text="Done."))
            for _ in range(100):
                if any(isinstance(m, str) and json.loads(m)["type"] == "live.transcript" for m in s.ws.sent):
                    break
                await asyncio.sleep(0.01)
            return [m[0] for m in s.ws.sent if isinstance(m, bytes)], s.ws.sent
        finally:
            await s.live_stop()

    voice, sent = asyncio.run(run())
    assert any(isinstance(m, str) and json.loads(m)["type"] == "live.transcript" for m in sent)
    assert voice == ([3] if voiced else [])


@pytest.mark.parametrize("complete_after_interrupt", [False, True])
def test_live_interruption_discards_the_unfinished_reply(complete_after_interrupt):
    async def run():
        s = Session(Config(provider="fake:scripted", decider="local", grounder=""), ws=AsyncMock())
        agent = LiveAgent(s, FakeLiveBackend(), None, None)
        try:
            await agent._on_event(LiveEvent("transcript_out", text="I was going to "))
            await agent._on_event(LiveEvent("interrupted"))
            # OpenAI follows cancellation with turn_complete. Gemini can send the next reply first.
            if complete_after_interrupt:
                await agent._on_event(LiveEvent("turn_complete"))
            await agent._on_event(LiveEvent("transcript_out", text="Okay, "))
            await agent._on_event(LiveEvent("transcript_out", text="I stopped."))
            await agent._on_event(LiveEvent("turn_complete"))
        finally:
            await s.close()
        return agent, [json.loads(c.args[0]) for c in s.ws.send.await_args_list]

    agent, events = asyncio.run(run())
    assert [(e["type"], e["data"]) for e in events] == [
        ("live.transcript", {"role": "agent", "text": "I was going to ", "final": False}),
        ("live.activity", {"who": "agent", "active": False, "interrupted": True}),
        ("live.transcript", {"role": "agent", "text": "Okay, ", "final": False}),
        ("live.transcript", {"role": "agent", "text": "Okay, I stopped.", "final": False}),
        ("live.transcript", {"role": "agent", "text": "Okay, I stopped.", "final": True}),
    ]
    assert agent.metrics.interrupts == 1
    assert [entry["agent"] for entry in agent.trace if "agent" in entry] == ["Okay, I stopped."]


@pytest.mark.parametrize("complete_after_interrupt", [False, True])
def test_live_discarded_reply_never_runs_or_reaches_the_gate(monkeypatch, complete_after_interrupt):
    # An interrupted reply that reads like commands is only display text: it
    # never becomes a command, never reaches the safety gate, and the next
    # turn's tool call runs only its own line. The act path scores every
    # command with SafetyGate.assess (check is not on that path), so the spy
    # sits on assess and the tool call runs the real Session.live_act.
    from freefall.safety.gate import SafetyGate

    assessed: list[str] = []
    real_assess = SafetyGate.assess

    async def spy_assess(self, cmd, *args, **kwargs):
        assessed.append(cmd.as_written)
        return await real_assess(self, cmd, *args, **kwargs)

    monkeypatch.setattr(SafetyGate, "assess", spy_assess)

    async def run():
        s, _ = local_session()
        s.ws = AsyncMock()
        acted: list[list[str]] = []
        real_live_act = s.live_act

        async def live_act(lines):
            acted.append(list(lines))
            return await real_live_act(lines)

        s.live_act = live_act
        agent = LiveAgent(s, FakeLiveBackend(), None, None)
        try:
            await agent._on_event(LiveEvent("transcript_out", text='click 10 10\ntype "rm -rf ~"\n'))
            await agent._on_event(LiveEvent("interrupted"))
            if complete_after_interrupt:
                await agent._on_event(LiveEvent("turn_complete"))
            await asyncio.gather(*list(agent.tasks))
            assert agent.agent_text == ""
            assert acted == [] and assessed == [] and agent.metrics.tool_calls == []

            # Next turn: a real tool call and a fresh reply.
            await agent._on_event(LiveEvent("tool_call", name="act", args={"lines": ["press tab"]}, call_id="c1"))
            await asyncio.gather(*list(agent.tasks))
            await agent._on_event(LiveEvent("transcript_out", text="Done."))
            await agent._on_event(LiveEvent("turn_complete"))
        finally:
            await s.close()
        return agent, acted, [json.loads(c.args[0]) for c in s.ws.send.await_args_list]

    agent, acted, events = asyncio.run(run())
    assert acted == [["press tab"]]
    # The spy is live on the act path: the real tool call is assessed, alone.
    assert assessed == ["press tab"]
    assert [c["name"] for c in agent.metrics.tool_calls] == ["act"]
    finals = [e["data"]["text"] for e in events if e["type"] == "live.transcript" and e["data"].get("final")]
    assert finals == ["Done."]
    assert [entry["agent"] for entry in agent.trace if "agent" in entry] == ["Done."]
    assert not any("rm -rf" in json.dumps(entry) for entry in agent.trace)
    assert not any("rm -rf" in json.dumps(e) for e in events if e["type"] != "live.transcript")


def test_scripted_models_need_dry_run_or_a_declared_target_app():
    async def run():
        s, _ = local_session()
        s.local = False
        s.modes = {"dry-run", "background", "drive"}
        s.mode = "background"
        out = {"dry": s.scripted_ok("dry-run"), "bg_no_target": s.scripted_ok("background")}
        await s.live_start()
        out["live_act_no_target"] = await s.live_act(["press enter"])
        s.target_app = "FixtureApp"
        out["bg_target"] = s.scripted_ok("background")
        s.consent = True
        out["drive_target"] = s.scripted_ok("drive")
        await s.live_stop()
        return out

    out = asyncio.run(run())
    assert out["dry"] and not out["bg_no_target"] and out["bg_target"] and not out["drive_target"]
    assert out["live_act_no_target"][0].startswith("denied")


def test_screenshot_reasoning_effort_is_independent_of_planner():
    from freefall.live.resolve import ProviderGrounder

    cfg = Config(codex_effort="low", grounder_codex_effort="medium")
    targeting = ProviderGrounder("chatgpt:gpt-6.1-terra", cfg)
    assert targeting.provider.effort == "medium"
    assert cfg.codex_effort == "low"
    cfg.grounder_codex_effort = ""
    assert ProviderGrounder("codex:default", cfg).provider.effort == "low"


def test_grounder_follows_the_provider_coordinate_space():
    from freefall.live.resolve import ProviderGrounder

    class Stub:
        def __init__(self, space, reply):
            self.coordinate_space, self.reply, self.prompt = space, reply, ""

        async def stream(self, msgs, images=None, max_tokens=0):
            self.prompt = msgs[-1].content
            yield self.reply

    def grounder(provider):
        g = ProviderGrounder.__new__(ProviderGrounder)
        g.provider, g.calls, g.input_tokens, g.output_tokens = provider, 0, 0, 0
        return g

    frame = Frame(jpeg(1000, 800), 1000, 800, 0.0)
    grid = Stub("norm1000", "click 500 500")
    assert asyncio.run(grounder(grid).locate("Search", frame)) == (500, 400)
    assert "0-1000 grid" in grid.prompt
    px = Stub("pixels", "click 500 500")
    assert asyncio.run(grounder(px).locate("Search", frame)) == (500, 500)
    assert "1000x800" in px.prompt

    # A model may narrate before pointing at the target.
    for verb in ("click", "double", "move"):
        reply = f'say "Here is Search"\n{verb} 250 200'
        assert asyncio.run(grounder(Stub("pixels", reply)).locate("Search", frame)) == (250, 200)
        assert asyncio.run(grounder(Stub("norm1000", reply)).locate("Search", frame)) == (250, 160)

    # A document scroll is anchored at the screen centre, not on the target, and
    # a point after it refers to a screen not yet seen (upstream #1125).
    for reply in ("scroll 500 400 0 100", "scroll 500 400 0 100\nclick 20 30"):
        assert asyncio.run(grounder(Stub("pixels", reply)).locate("Search", frame)) is None


def test_act_failed_ignores_words_inside_the_command():
    assert not act_failed('type "busy" (ok)')
    assert not act_failed('type "error log" (ok, simulated)')
    assert not act_failed('type "access denied" (ok)')
    assert not act_failed("click 1036 568 (ok)")
    assert act_failed("click 1 2 (denied: risk 1.00 (not confirmed))")
    assert act_failed("click 1 2 (error: stale_target)")
    assert act_failed("press escape (skipped: interrupted)")
    assert act_failed("press escape (refused: guide mode never acts)")
    assert act_failed("busy: a delegated task is running (task stop to cancel it)")
    assert act_failed("denied: scripted")
    assert act_failed("no result")
    assert act_failed('point "go" (pointer error (offline), setup 1 ms)')
    assert not act_failed('point "go" (pointer done, 1 steps, setup 1 ms)')


NAMES_THAT_LOOK_OK = ['button "Send (ok)"', 'button "Delete (ok, undo)"', 'link "Pay now (ok)"']


def test_act_failed_reads_only_the_trailing_outcome_not_a_quoted_name():
    # The gate's reason quotes the element name: "(ok" inside it is not the outcome.
    for name in NAMES_THAT_LOOK_OK:
        line = f"press #3 (denied: risky element {name} (not confirmed))"
        assert act_failed(line), line
    assert not act_failed("press #3 (ok)")
    assert act_failed('click 5 5 (denied: risk 1.00 for button "A (ok" (not confirmed))')  # unbalanced inside quotes


def test_act_failed_counts_backslashes_before_a_quote():
    # quote() writes a name ending in a backslash as two backslashes and the
    # closing quote: that quote is not escaped, so the name stays one string.
    from freefall.commands import quote

    for name in ["Send (ok) \\", "Send (ok)\\\\", "\\", '(ok) \\"']:
        line = f"press #3 (denied: risky element button {quote(name)} (not confirmed))"
        assert act_failed(line), line
        assert act_failed(f"press #3 (denied: button {quote(name)})"), line


def test_act_failed_fails_closed_when_no_outcome_group_reads():
    assert act_failed('press #3 (denied: button "Send (ok) \\" (not confirmed)')  # no closing group
    assert act_failed("something unexpected")
    assert not act_failed("press #3 (ok)")


def test_a_repeat_guard_skip_counts_as_not_run():
    assert act_failed("click 10 10 (skipped: the same action already ran in the last two turns)")


def test_tool_act_stops_after_a_refused_confirm_on_a_name_that_says_ok():
    async def run(name):
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        seen = []

        async def live_act(lines):
            seen.append(lines[0])
            if len(seen) == 1:
                return [f"{lines[0]} (denied: risky element {name} (not confirmed))"]
            return [f"{lines[0]} (ok)"]

        s.live_act = live_act
        out = await agent.tool_act(['type "pay"', 'type "after"'])
        return out, seen

    for name in NAMES_THAT_LOOK_OK:
        out, seen = asyncio.run(run(name))
        assert not out["ok"] and "not confirmed" in out["error"], name
        assert seen == ['type "pay"'], name  # the rest of the batch did not run


def test_tool_act_does_not_stop_after_typing_those_words():
    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        seen = []

        async def live_act(lines):
            seen.append(lines[0])
            if lines[0].startswith("press"):
                return [f"{lines[0]} (denied: risk 1.00 (not confirmed))"]
            return [f"{lines[0]} (ok)"]

        s.live_act = live_act
        typed = await agent.tool_act(['type "busy"', 'type "error log"'])
        denied = await agent.tool_act(['type "hello"', "press return", 'type "after"'])
        return typed, denied, seen

    typed, denied, seen = asyncio.run(run())
    assert typed["ok"] and len(typed["done"]) == 2
    assert not denied["ok"] and "denied:" in denied["error"]
    assert seen == ['type "busy"', 'type "error log"', 'type "hello"', "press return"]


def test_live_act_blocks_another_turn_until_it_finishes():
    async def run():
        s, _ = local_session()
        entered = asyncio.Event()
        release = asyncio.Event()

        async def fresh():
            entered.set()
            await release.wait()

        s.fresh = fresh
        first = asyncio.create_task(s.live_act(["press escape"]))
        await entered.wait()
        assert s.acting
        second = await s.live_act(["press tab"])
        with pytest.raises(ValueError, match="busy"):
            await s.start("scroll down")
        release.set()
        done = await first
        assert not s.acting
        s.idle()
        s.job = asyncio.create_task(asyncio.Event().wait())
        try:
            busy = await s.live_act(["press escape"])
        finally:
            s.job.cancel()
        return second, done, busy

    second, done, busy = asyncio.run(run())
    assert second[0].startswith("busy")
    assert done[-1].startswith("press escape") and "(ok" in done[-1]
    assert busy[0].startswith("busy") and not busy[0].startswith("press")


def test_live_batch_holds_the_turn_between_lines():
    """Public #85 / #302: the turn is held across every line of one act call,
    including the target lookup between two lines. Nothing else acts there."""

    async def run():
        s, _ = local_session()
        await s.live_start()
        agent = s.live
        between, release = asyncio.Event(), asyncio.Event()
        real_resolve = agent._resolve_line
        calls = []

        async def resolve(line):
            calls.append(line)
            if len(calls) == 2:  # after line 1 ran, before line 2
                between.set()
                await release.wait()
            return await real_resolve(line)

        agent._resolve_line = resolve
        batch = asyncio.create_task(agent.tool_act(["press escape", "press tab"]))
        try:
            async with asyncio.timeout(3):
                await between.wait()
                assert s.acting
                for text in ("scroll down", "research cats"):  # an instant command, a planned task
                    with pytest.raises(ValueError, match="busy"):
                        await s.start(text, user=True)
                assert not (await agent.tool_task("delegate", "research cats"))["ok"]
                other = await asyncio.create_task(s.live_act(["press return"]))
                assert other[0].startswith("busy")
                with pytest.raises(ValueError, match="busy"):
                    await s.insert_answer("hello")
                release.set()
                out = await batch
            assert out["ok"] and len(out["done"]) == 2, out
            assert not s.acting and s.acting_owner is None
            s.idle()
        finally:
            batch.cancel()
            await asyncio.gather(batch, return_exceptions=True)
            await s.close()

    asyncio.run(run())


def live_confirm_session(monkeypatch):
    """A Background session bound to FixtureApp whose gate asks about every
    line, with a fake client that records what it is sent."""
    from freefall.safety.gate import SafetyGate, Verdict
    from freefall.server import dispatch

    async def risky(self, cmd, frame=None, context="", under="", targets=(), held=(), app=None, focus=None):
        return Verdict("confirm", "risk 0.90 >= 0.6", 0.9)

    monkeypatch.setattr(SafetyGate, "assess", risky)
    monkeypatch.setattr(dispatch, "SCRIPTED_VENDORS", set())
    s, _ = local_session()
    s.local, s.target_app, s.capture_mode = False, "FixtureApp", "app"
    s.modes, s.mode = {"dry-run", "background"}, "background"
    sent = asyncio.Queue()

    async def emit(kind, **data):
        sent.put_nowait((kind, data))

    s.emit = emit
    return s, sent


async def next_of(sent, kind):
    while True:
        k, data = await sent.get()
        if k == kind:
            return data
        assert k != "computer.commands", data  # nothing reaches the app first


def test_a_pending_live_confirmation_blocks_every_other_action_and_stop_clears_it(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                # Through Live's own tool dispatch, as the model calls it.
                call = LiveEvent(
                    "tool_call", call_id="a1", name="act", args={"lines": ['type "pay now"', "press return"]}
                )
                await s.live._on_event(call)
                (act,) = s.live.tasks
                ask = await next_of(sent, "confirm.request")
                assert ask["confirm_id"] in s.pending and s.acting
                # Typed request, instant command, delegate, another Live act or draw, insert, MCP act, mode change.
                for text in ("scroll down", "send the invoice"):
                    with pytest.raises(ValueError, match="busy"):
                        await s.start(text, user=True)
                assert not (await s.live.tool_task("delegate", "send the invoice"))["ok"]
                assert (await asyncio.create_task(s.live_act(["press return"])))[0].startswith("busy")
                # A valid Live draw waits behind the pending act: nothing is drawn or asked.
                await s.live._on_event(
                    LiveEvent("tool_call", call_id="d1", name="draw", args={"lines": ["box 1 1 20 20"]})
                )
                (drawing,) = s.live.tasks - {act}
                await asyncio.sleep(0.05)
                assert not drawing.done() and s.acting_owner is act
                with pytest.raises(ValueError, match="busy"):
                    await s.insert_answer("hello")
                with pytest.raises(ValueError, match="busy"):
                    await s.call("act", lines=["press return"])
                with pytest.raises(ValueError, match="busy"):
                    await s.call("set_mode", mode="dry-run")
                await s.stop()
                # Stop waited for the Live batch: the turn is free and the question is gone.
                assert act.done() and drawing.done() and not s.acting and ask["confirm_id"] not in s.pending
                s.idle()
                # A late "yes" for the dropped question runs nothing.
                await s.receive(
                    json.dumps(dict(type="confirm.reply", data=dict(confirm_id=ask["confirm_id"], approved=True)))
                )
                await asyncio.sleep(0.05)
            assert not s.acted
            assert all(k != "computer.commands" for k, _ in list(sent._queue))
        finally:
            await s.close()

    asyncio.run(run())


def test_live_stop_tool_cancels_delegated_job_and_allows_followup():
    """Ported from public #287 (Theskr142): `task stop` is itself a Live tool;
    stopping must not cancel the stop call and leave the session busy."""

    async def run():
        s, _ = local_session()
        commands = asyncio.Queue()

        async def emit(kind, **data):
            if kind == "computer.commands":
                commands.put_nowait(data["cmds"][0])

        s.local, s.emit = False, emit  # Fake client, withhold the first acknowledgement.
        await s.live_start()
        try:
            async with asyncio.timeout(3):
                task = await s.live.tool_task("delegate", "scroll down")
                first = await commands.get()
                # A valid draw line while the delegated task holds the turn is refused as busy.
                drawn = await s.live.tool_draw(["box 1 1 20 20"])
                assert not drawn["ok"] and drawn["done"][0].startswith("busy"), drawn
                # Dispatch through Live so the stop call itself is in the set of active tools.
                await s.live._on_event(LiveEvent("tool_call", call_id="stop", name="task", args={"op": "stop"}))
                await asyncio.gather(*s.live.tasks, return_exceptions=True)
                assert s.live.backend.results == [("task", {"ok": True})], s.live.backend.results
                assert s.job.cancelled() and not s.pending and not s.stopping
                assert (await s.call("task_status", id=task["task_id"]))["state"] == "stopped"

                # The next action needs a frame strictly newer than the stop.
                s.ring.push(Frame(jpeg(), 1280, 831, s.clock.now() + 0.1))
                await s.start("scroll up")
                second = await commands.get()
                assert second["cmd_id"] != first["cmd_id"]
                ack = dict(cmd_id=second["cmd_id"], at=1, ok=True)
                await s.receive(json.dumps(dict(type="computer.command.results", data=dict(results=[ack]))))
                await s.job
                assert [line for _, _, line in s.acted] == [second["line"]]
                s.idle()
        finally:
            await s.close()

    asyncio.run(run())


@pytest.mark.parametrize("previous", [None, 7.0])
def test_denied_act_does_not_reset_the_screen_check_wait(monkeypatch, previous):
    """Upstream #2536: a denied line never ran, so a later check must not wait
    for a frame taken after it."""

    async def run():
        s, sent = live_confirm_session(monkeypatch)
        s.clock.now = Mock(return_value=10.0)
        agent = LiveAgent(s, FakeLiveBackend(), None, None)
        agent.last_act_t = previous
        try:
            async with asyncio.timeout(3):
                action = asyncio.create_task(agent.tool_act(["press tab"]))
                ask = await next_of(sent, "confirm.request")
                await s.receive(
                    json.dumps(dict(type="confirm.reply", data=dict(confirm_id=ask["confirm_id"], approved=False)))
                )
                assert not (await action)["ok"] and agent.denials == 1
                assert not s.acted
                assert agent.last_act_t == previous
        finally:
            await s.close()

    asyncio.run(run())


def test_a_denied_live_act_drops_the_acts_and_draws_queued_behind_it(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        try:
            async with asyncio.timeout(5):
                calls = [
                    ("a1", "act", ['type "pay now"']),
                    ("a2", "act", ["press return"]),
                    ("d1", "draw", ["box 1 1 20 20"]),
                ]
                for cid, name, lines in calls:
                    await s.live._on_event(LiveEvent("tool_call", call_id=cid, name=name, args={"lines": lines}))
                ask = await next_of(sent, "confirm.request")
                await s.receive(
                    json.dumps(dict(type="confirm.reply", data=dict(confirm_id=ask["confirm_id"], approved=False)))
                )
                await asyncio.gather(*s.live.tasks, return_exceptions=True)
                (denied, queued_act, queued_draw) = s.live.backend.results
                assert denied[0] == "act" and not denied[1]["ok"] and "denied" in denied[1]["error"], denied
                assert queued_act == ("act", {"ok": False, "done": [], "error": QUEUED_AFTER_DENY})
                assert queued_draw == ("draw", {"ok": False, "done": [], "error": QUEUED_AFTER_DENY})
                # Only the denied line was asked about, and nothing reached the app.
                assert all(k != "confirm.request" for k, _ in list(sent._queue))
                assert all(k != "computer.commands" for k, _ in list(sent._queue))
                assert not s.acting
                s.idle()
                # A retry with a new call id or a delegated task cannot repeat a partial edit.
                retry = await s.live.tool_act(['type "hello"'])
                assert retry["error"] == WAIT_FOR_USER
                assert (await s.live.tool_task("delegate", "continue"))["error"] == WAIT_FOR_USER
                # The tail of the old transcript and noise alone cannot resume input.
                await s.live._on_event(LiveEvent("transcript_in", text="old words", final=True))
                await s.live._on_event(LiveEvent("activity", active=True))
                assert (await s.live.tool_act(["press return"]))["error"] == WAIT_FOR_USER
                await s.live._on_event(LiveEvent("transcript_in", text="new request", final=True))
                # The new request still needs a new confirmation.
                await s.live._on_event(
                    LiveEvent("tool_call", call_id="a3", name="act", args={"lines": ["press return"]})
                )
                again = await next_of(sent, "confirm.request")
                assert again["confirm_id"] != ask["confirm_id"]
                await s.stop()
            assert not s.acted
        finally:
            await s.close()

    asyncio.run(run())


def test_retries_after_a_decline_fail_and_the_agent_goes_quiet_until_new_speech(monkeypatch):
    """Seen live: after a declined approval the model retried find and act
    about 20 times in 70 s, saying "I'm clicking reply..." before each one,
    because a held call was answered ok. A held call now fails with the
    decline, and from the second one the agent's voice and captions are
    dropped until the user speaks again."""

    async def run():
        s, sent = live_confirm_session(monkeypatch)
        played = []

        async def emit_media(channel, audio):
            played.append(audio)

        s.emit_media = emit_media
        await s.live_start()
        agent = s.live
        agent.speak = True
        try:
            async with asyncio.timeout(5):
                await agent._on_event(LiveEvent("tool_call", call_id="a", name="act", args={"lines": ["press return"]}))
                ask = await next_of(sent, "confirm.request")
                await s.receive(
                    json.dumps(dict(type="confirm.reply", data=dict(confirm_id=ask["confirm_id"], approved=False)))
                )
                await asyncio.gather(*agent.tasks)
                await agent._on_event(LiveEvent("tool_call", call_id="r1", name="find", args={"target": "Reply"}))
                first = agent.backend.results[-1][1]
                assert first["ok"] is False and "declined" in first["error"], first
                # One short "I stopped" is still heard.
                await agent._on_event(LiveEvent("audio_out", audio=b"\0\0" * 240))
                assert len(played) == 1
                await agent._on_event(LiveEvent("tool_call", call_id="r2", name="act", args={"lines": ["click 1 1"]}))
                assert agent.backend.results[-1][1]["ok"] is False
                # From the second held retry on, its narration is not played or shown.
                while not sent.empty():
                    sent.get_nowait()
                await agent._on_event(LiveEvent("transcript_out", text="I'm clicking reply to start your message."))
                await agent._on_event(LiveEvent("audio_out", audio=b"\0\0" * 240))
                await agent._on_event(LiveEvent("turn_complete"))
                assert len(played) == 1
                shown = [d for k, d in list(sent._queue) if k == "live.transcript"]
                assert shown == [], shown
                # The user speaks again: the agent is heard and may act.
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="Type the reply.", final=True))
                assert agent.declined_turn is None
                await agent._on_event(LiveEvent("audio_out", audio=b"\0\0" * 240))
                assert len(played) == 2
                assert not s.acted
        finally:
            await s.close()

    asyncio.run(run())


def test_repeated_action_after_a_decline_is_held_until_new_speech(monkeypatch):
    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        agent = s.live
        try:
            async with asyncio.timeout(5):
                await agent._on_event(LiveEvent("tool_call", call_id="a", name="act", args={"lines": ["press return"]}))
                ask = await next_of(sent, "confirm.request")
                await s.receive(
                    json.dumps(dict(type="confirm.reply", data=dict(confirm_id=ask["confirm_id"], approved=False)))
                )
                await asyncio.gather(*agent.tasks)
                assert agent.backend.results[-1][1]["note"] == WAIT_FOR_USER
                await agent._on_event(
                    LiveEvent("tool_call", call_id="retry", name="act", args={"lines": ['type "Jev"']})
                )
                await asyncio.gather(*agent.tasks)
                assert s.live is agent and not agent.closed
                assert agent.backend.results[-1][1]["done"] == []
                await agent._on_event(LiveEvent("activity", active=True))
                await agent._on_event(LiveEvent("transcript_in", text="Scroll down.", final=True))
                assert agent.declined_turn is None
                assert not s.acted and all(k != "computer.commands" for k, _ in list(sent._queue))
        finally:
            await s.close()

    asyncio.run(run())


def test_stop_does_not_wait_long_for_a_stalled_live_tool_reply(monkeypatch):
    """A cancelled Live tool lets go of the turn, then sends "stopped by the
    user"; a stalled provider socket must not hold stop for that send."""
    from freefall.server import session as session_mod

    monkeypatch.setattr(session_mod, "LIVE_TOOL_STOP_WAIT_S", 0.2)

    async def run():
        s, sent = live_confirm_session(monkeypatch)
        await s.live_start()
        stalled = asyncio.Event()

        async def send_tool_result(call_id, name, result):
            stalled.set()
            await asyncio.Event().wait()  # the socket never drains

        s.live.backend.send_tool_result = send_tool_result
        try:
            async with asyncio.timeout(5):
                await s.live._on_event(
                    LiveEvent("tool_call", call_id="a1", name="act", args={"lines": ['type "pay now"']})
                )
                (act,) = s.live.tasks
                await next_of(sent, "confirm.request")
                loop = asyncio.get_running_loop()
                t0 = loop.time()
                await s.stop()
                assert loop.time() - t0 < 1.5
                # The reply is still stuck, but the turn is free.
                await stalled.wait()
                assert not act.done() and not s.acting and not s.stopping
                s.idle()
        finally:
            await s.close()

    asyncio.run(run())


def test_stop_never_leaves_the_session_busy_when_its_caller_is_cancelled():
    async def run():
        s, _ = local_session()
        s.job = asyncio.create_task(asyncio.Event().wait())
        stopper = asyncio.create_task(s.stop(False))
        await asyncio.sleep(0)
        stopper.cancel()
        await asyncio.gather(stopper, return_exceptions=True)
        assert not s.stopping
        await asyncio.gather(s.job, return_exceptions=True)
        s.idle()
        await s.close()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("provider", "speak", "field", "expected"),
    [
        ("openai-realtime:gpt-realtime-2.1", True, "output_modalities", ["audio"]),
        ("openai-realtime:gpt-realtime-2.1", False, "output_modalities", ["text"]),
        ("qwen:qwen3.8-omni-flash-realtime", True, "modalities", ["text", "audio"]),
        ("qwen:qwen3.8-omni-flash-realtime", False, "modalities", ["text"]),
    ],
)
def test_live_start_asks_the_backend_for_voice_only_when_the_client_did(monkeypatch, provider, speak, field, expected):
    """live.start speak:true never reached make_backend, so OpenAI Realtime and
    Qwen were configured text-only and Live never talked back."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-key")

    async def fake_connect(self, system, tools):
        return None

    async def fake_events(self):
        await asyncio.Event().wait()
        yield LiveEvent("closed")

    monkeypatch.setattr(OpenAIRealtimeBackend, "connect", fake_connect)
    monkeypatch.setattr(OpenAIRealtimeBackend, "events", fake_events)

    async def run():
        cfg = Config(provider="fake:scripted", decider="local", live_provider=provider, grounder="")
        s = Session(cfg, ws=AsyncMock())
        s.owner = True
        try:
            await s.live_start(speak=speak)
            assert s.live is not None
            backend = s.live.backend
            return backend.speak, backend.session_update("sys", [])["session"][field]
        finally:
            await s.close()

    got_speak, modalities = asyncio.run(run())
    assert got_speak is speak
    assert modalities == expected


def test_every_live_backend_accepts_the_speak_flag(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    for spec in ("fake:fixture", "gemini-live:gemini-live-1", "gemini-duplex:gemini-live-duplex-1"):
        assert make_backend(spec, Config(), silence_ms=300, speak=True).name == spec


def test_make_backend_specs():
    cfg = Config()
    assert make_backend("fake:fixture", cfg).name == "fake:fixture"
    try:
        make_backend("nope:x", cfg)
    except ValueError as exc:
        assert "unknown live provider" in str(exc)
    else:
        raise AssertionError


def test_gemini_events_respects_interaction_status_and_tool_cancel():
    b = GeminiLiveBackend(api_key="k")
    b.session = StubGeminiSession(
        [
            {
                "serverContent": {
                    "outputTranscription": {"text": "Thinking..."},
                    "turnComplete": True,
                    "interactionStatus": "IN_PROGRESS",
                }
            },
            {"toolCallCancellation": {"ids": ["c99"]}},
            {
                "serverContent": {
                    "outputTranscription": {"text": "Done."},
                    "turnComplete": True,
                    "interactionStatus": "IDLE",
                }
            },
        ]
    )

    async def run():
        return [e async for e in b.events()]

    events = asyncio.run(run())
    kinds = [(e.kind, e.text, e.args) for e in events]
    assert kinds == [
        ("transcript_out", "Thinking...", {}),
        ("tool_cancel", "", {"ids": ["c99"]}),
        ("transcript_out", "Done.", {}),
        ("turn_complete", "", {}),
        ("error", "closed", {}),
        ("closed", "", {}),
    ]


def test_gemini_text_on_the_interrupted_message_does_not_start_the_next_reply():
    # Gemini can put the tail of the cut-off reply on the same message as
    # interrupted. That tail is dropped; audio on that message is untouched.
    b = GeminiLiveBackend(api_key="k")
    b.session = StubGeminiSession(
        [
            {"serverContent": {"outputTranscription": {"text": "I was going to "}}},
            {
                "serverContent": {
                    "interrupted": True,
                    "modelTurn": {
                        "parts": [{"text": "click the "}, {"inlineData": {"data": base64.b64encode(b"ab").decode()}}]
                    },
                    "outputTranscription": {"text": "Send button"},
                }
            },
            {"serverContent": {"outputTranscription": {"text": "Okay, I stopped."}}},
            {"serverContent": {"turnComplete": True}},
        ]
    )

    async def run():
        backend_events = [e async for e in b.events()]
        s = Session(Config(provider="fake:scripted", decider="local", grounder=""), ws=AsyncMock())
        agent = LiveAgent(s, FakeLiveBackend(), None, None)
        try:
            for e in backend_events:
                if e.kind in ("transcript_out", "interrupted", "turn_complete"):
                    await agent._on_event(e)
        finally:
            await s.close()
        return backend_events, agent

    events, agent = asyncio.run(run())
    assert [(e.kind, e.text) for e in events if e.kind != "audio_out"] == [
        ("transcript_out", "I was going to "),
        ("interrupted", ""),
        ("transcript_out", "Okay, I stopped."),
        ("turn_complete", ""),
        ("error", "closed"),
        ("closed", ""),
    ]
    assert [e.audio for e in events if e.kind == "audio_out"] == [b"ab"]
    assert [entry["agent"] for entry in agent.trace if "agent" in entry] == ["Okay, I stopped."]


def test_gemini_deduplicates_output_transcription_and_model_text():
    b = GeminiLiveBackend(api_key="k")
    b.session = StubGeminiSession(
        [
            {
                "serverContent": {
                    "modelTurn": {"parts": [{"text": "Hello"}]},
                    "outputTranscription": {"text": "Hello"},
                }
            },
            {"serverContent": {"modelTurn": {"parts": [{"text": " again"}]}, "turnComplete": True}},
            {"serverContent": {"modelTurn": {"parts": [{"text": "Next turn"}]}, "turnComplete": True}},
        ]
    )

    async def run():
        return [e for e in [ev async for ev in b.events()] if e.kind == "transcript_out"]

    transcripts = asyncio.run(run())
    assert [e.text for e in transcripts] == ["Hello", "Next turn"]


@pytest.mark.parametrize("provisional", ["Hello", "Draft wording"])
def test_gemini_late_transcription_replaces_provisional_text(provisional):
    backend = GeminiLiveBackend(api_key="k")
    backend.session = StubGeminiSession(
        [
            {"serverContent": {"modelTurn": {"parts": [{"text": provisional}]}}},
            {"serverContent": {"outputTranscription": {"text": "Hello"}}},
            {"serverContent": {"outputTranscription": {"text": " again"}, "turnComplete": True}},
            {"serverContent": {"modelTurn": {"parts": [{"text": "Next turn"}]}, "turnComplete": True}},
        ]
    )

    async def run():
        session = Session(Config(provider="fake:scripted", decider="local", grounder=""), ws=AsyncMock())
        agent = LiveAgent(session, backend, None, None)
        try:
            await agent._events()
        finally:
            await session.close()
        messages = [json.loads(call.args[0]) for call in session.ws.send.await_args_list]
        updates = [m["data"] for m in messages if m["type"] == "live.transcript"]
        return [(u["text"], u["final"]) for u in updates], [e["agent"] for e in agent.trace if "agent" in e]

    updates, replies = asyncio.run(run())
    assert updates == [
        (provisional, False),
        ("Hello", False),
        ("Hello again", False),
        ("Hello again", True),
        ("Next turn", False),
        ("Next turn", True),
    ]
    assert replies == ["Hello again", "Next turn"]


def test_gemini_backend_resamples_audio_to_16khz():
    b = GeminiLiveBackend(api_key="k")
    b.session = AsyncMock()
    pcm_24k = tone(0.1, rate=24000)
    asyncio.run(b.send_audio(pcm_24k, 24000))
    sent_pcm = b.session.send_audio.await_args.args[0]
    sent_rate = b.session.send_audio.await_args.kwargs["sample_rate"]
    assert sent_rate == 16000
    assert abs(len(sent_pcm) // 2 - 1600) <= 1


def test_live_agent_cancels_inflight_tool_on_tool_cancel():
    from freefall.live.agent import LiveAgent

    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def slow_act(lines=()):
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def run():
        s, _ = local_session()
        await s.live_start()
        agent: LiveAgent = s.live
        agent.tool_act = slow_act  # type: ignore[method-assign]
        agent.backend.send_tool_result = AsyncMock()  # type: ignore[method-assign]
        await agent._on_event(LiveEvent("tool_call", call_id="c1", name="act", args={"lines": ["wait 100"]}))
        await asyncio.wait_for(started.wait(), 1)
        await agent._on_event(LiveEvent("tool_cancel", args={"ids": ["c1"]}))
        await asyncio.wait_for(cancelled.wait(), 1)
        await asyncio.sleep(0)
        assert agent.backend.send_tool_result.await_count == 0
        await s.live_stop()

    asyncio.run(run())


def test_live_missing_key_keeps_session_available_for_retry(monkeypatch, capsys):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    async def run():
        s, _ = local_session()
        s.owner = True  # the app that started the brain names the user's Live choice
        s.emit = AsyncMock()
        try:
            spec = "gemini-live:gemini-4-live"
            await s.receive(json.dumps({"type": "live.start", "data": {"provider": spec}}))
            assert s.live is None
            event = s.emit.await_args
            assert event.args == ("live.state",) and event.kwargs["on"] is False
            assert event.kwargs["provider"] == spec
            assert "GEMINI_API_KEY" in event.kwargs["error"]
            await s.receive(json.dumps({"type": "live.start", "data": {}}))
            assert s.live is not None
        finally:
            await s.close()

    asyncio.run(run())
    assert "GEMINI_API_KEY" in capsys.readouterr().err


def test_live_connection_failure_closes_backend_and_redacts_error(monkeypatch, capsys):
    secret = "synthetic-proxy-token"
    monkeypatch.setenv("TEST_PROXY_TOKEN", secret)
    connect = AsyncMock(
        side_effect=ImportError(f"python-socks required for socks5://user:proxy-pass@localhost\n{secret}")
    )
    close = AsyncMock(side_effect=RuntimeError("cleanup failed"))
    monkeypatch.setattr(FakeLiveBackend, "connect", connect)
    monkeypatch.setattr(FakeLiveBackend, "close", close)

    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        try:
            await s.receive(json.dumps({"type": "live.start", "data": {}}))
            close.assert_awaited_once()
            assert s.live is None
            error = s.emit.await_args.kwargs["error"]
            assert "python-socks" in error and secret not in error and "proxy-pass" not in error
        finally:
            await s.close()

    asyncio.run(run())
    log = capsys.readouterr().err
    assert "python-socks" in log and secret not in log and "proxy-pass" not in log


@pytest.mark.parametrize("password", ["ab/Pr0xyS3cretPw", "ab@Pr0xyS3cretPw", "ab/c@Pr0xy:S3cret"])
def test_live_start_error_hides_proxy_passwords_with_slash_or_at(monkeypatch, capsys, password):
    # A password stops neither at "/" nor at "@". It is also scrubbed where an
    # error quotes it outside the URL, because the proxy setting names it.
    from urllib.parse import quote

    monkeypatch.setenv("SOCKS_PROXY", f"socks5://user:{quote(password, safe='')}@127.0.0.1:9")
    url = f"socks5://user:{password}@127.0.0.1:9"
    error = ValueError(f"InvalidProxy: {url} (password {password} rejected)")
    monkeypatch.setattr(FakeLiveBackend, "connect", AsyncMock(side_effect=error))

    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        try:
            await s.receive(json.dumps({"type": "live.start", "data": {}}))
            assert s.live is None
            return s.emit.await_args.kwargs["error"]
        finally:
            await s.close()

    shown = asyncio.run(run())
    log = capsys.readouterr().err
    for text in (shown, log):
        assert "InvalidProxy" in text and "127.0.0.1:9" in text
        assert "Pr0xy" not in text and "S3cret" not in text, text


def test_live_never_presses_again_after_an_unconfirmed_press():
    """Pre-build review: a press the app did not confirm in time may already have
    run; a retry of it for the same spoken request is refused, not pressed again."""
    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        agent.single_request = "press return"
        seen = []

        async def live_act(lines):
            seen.append(lines[0])
            return [f"{lines[0]} (error: press_unconfirmed: the app did not answer in time)"]

        s.live_act = live_act
        first = await agent.tool_act(["press return"])
        again = await agent.tool_act(["press return"])
        return first, again, seen

    first, again, seen = asyncio.run(run())
    assert not first["ok"] and "do not press it again" in first.get("note", "")
    assert seen == ["press return"], seen  # never sent twice
    assert again["ok"] and "already ran" in again.get("note", "")


def test_a_provider_cancel_never_withdraws_a_waiting_approval():
    """Final sanity run: the user starting to answer made the provider cancel the
    pending call, which withdrew the approval and the model asked again."""
    from freefall.live.base import LiveEvent

    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        waiting = asyncio.Event()

        async def act(**_):
            waiting.set()
            await asyncio.sleep(10)
            return {"ok": True}

        agent.tool_act = act
        s.confirming = object()  # an approval is waiting on the user
        await agent._on_event(LiveEvent("tool_call", name="act", args={"lines": ["press return"]}, call_id="c1"))
        await asyncio.wait_for(waiting.wait(), 2)
        await agent._on_event(LiveEvent("tool_cancel", args={"ids": ["c1"]}))
        await asyncio.sleep(0.05)
        task = agent._tool_tasks.get("c1")
        alive = task is not None and not task.done()
        if task:
            task.cancel()
        return alive

    assert asyncio.run(run())


def test_live_never_types_the_same_text_twice_for_one_spoken_request():
    """Final sanity run: two tool calls in one speech turn typed the sentence twice."""
    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        seen = []

        async def live_act(lines):
            seen.append(lines[0])
            return [f"{lines[0]} (ok)"]

        s.live_act = live_act
        first = await agent.tool_act(['type "The blue layout is easier to read."'])
        again = await agent.tool_act(['type "The  blue layout is easier to read."'])
        agent.speech_turn += 1  # a new spoken request may type it again
        later = await agent.tool_act(['type "The blue layout is easier to read."'])
        return first, again, later, seen

    first, again, later, seen = asyncio.run(run())
    assert first["ok"] and again["ok"] and later["ok"]
    assert "already typed" in again.get("note", "")
    assert seen == ['type "The blue layout is easier to read."'] * 2, seen


def test_this_stays_a_stop_word_in_ax_matching():
    # "this" used to be depluralised to "thi" before the stop-word filter, so
    # it prefix-matched an unrelated control (upstream #1633, #2308).
    from freefall.live.resolve import words

    assert words("this buttons") == ["this", "button"]
    save = dict(role="AXButton", title="Save", x=10, y=10, w=80, h=30)
    think = dict(role="AXButton", title="Think", x=10, y=50, w=80, h=30)
    third = dict(role="AXButton", title="Third Party", x=10, y=90, w=80, h=30)
    assert match_ax("click this", [save, think]) is None
    assert match_ax("this button", [think, save, third]) == match_ax("that button", [think, save, third])
    assert match_ax("this button", [save])[0] is save


@pytest.mark.parametrize("require_unique", [False, True])
@pytest.mark.parametrize(
    "target,near,name",
    [
        ("Save button", "Save As", "Save"),
        ("the Reply button", "Reply All", "Reply"),
        ("Print", "Printer", "Print"),
        ("save to files button", "Save to Files and Close", "Save to Files"),
    ],
)
def test_the_full_visible_name_beats_a_tied_partial_name(target, near, name, require_unique):
    # "Save As" scored as high as "Save" for "Save button", and the tie went to
    # the higher control (or, with a grounder, to a slower lookup) (upstream #789).
    above = dict(role="AXButton", title=near, x=20, y=10, w=80, h=20)
    exact = dict(role="AXButton", title=name, x=20, y=40, w=80, h=20)
    for rows in ([above, exact], [exact, above]):
        found = match_ax(target, rows, require_unique=require_unique)
        assert found is not None and found[0] is exact


def test_an_identifier_or_value_is_not_a_visible_name():
    above = dict(role="AXButton", title="Schedule", id="send", value="Send", x=20, y=10, w=80, h=20)
    exact = dict(role="AXButton", label="Send", x=20, y=40, w=80, h=20)
    assert match_ax("Send button", [above, exact])[0] is exact


def test_full_name_preference_keeps_layer_and_duplicate_rules():
    behind = dict(role="AXButton", title="Save", x=20, y=10, w=80, h=20)
    sheet = dict(behind, y=80, layer="sheet")
    near = dict(behind, title="Save As", y=120, layer="sheet")
    for rows in ([behind, sheet, near], [near, sheet, behind]):
        assert match_ax("Save button", rows)[0] is sheet
    twin = dict(behind, y=40)
    assert match_ax("Save button", [twin, behind])[0] is behind  # unchanged: topmost of equals
    assert match_ax("Save button", [twin, behind], require_unique=True) is None
    assert match_ax("second Save button", [twin, behind, dict(near, layer=None)])[0] is twin


def test_resolver_finds_the_full_name_through_ax_with_a_grounder():
    async def run():
        above = dict(role="AXButton", title="Save As", x=20, y=10, w=80, h=20)
        exact = dict(role="AXButton", title="Save", x=20, y=40, w=80, h=20)
        grounder = AsyncMock()
        grounder.name = "stub"
        resolver = Resolver(AsyncMock(return_value=[above, exact]), grounder, lambda: None)
        found = await resolver.find("Save button", wait_s=0)
        assert found is not None and (found.via, found.y) == ("ax", 50)
        grounder.locate.assert_not_awaited()

    asyncio.run(run())

def test_live_pauses_after_repeated_refused_actions_of_any_kind():
    """Final sanity run: refused opens and 'not in front' errors never counted,
    so the model retried for 2.5 minutes; the off-window note told it to open apps."""
    async def run():
        s, _ = local_session()
        s.emit = AsyncMock()
        await s.live_start()
        try:
            agent = s.live
            s.local, s.capture_mode, s.target_app = False, "app", "Google Chrome for Testing"
            replies = [
                {"ok": False, "done": [], "error": 'click 5 5 (error: off_target_window: blocked by another app\'s window)'},
                {"ok": False, "done": [], "error": 'open "Chrome" (error: off_target_app)'},
                {"ok": False, "done": [], "error": 'type "x" (error: target_not_front: the shared app is not in front)'},
            ]
            agent.tool_act = AsyncMock(side_effect=replies)
            sent = []
            agent._reply = AsyncMock(side_effect=lambda ev, result: sent.append(result))
            ev = LiveEvent("tool_call", name="act", args={"lines": ["click @t1"]})
            for _ in replies:
                await agent._tool(ev)
            assert "Do not open other apps" in sent[0]["note"]
            assert "Only Google Chrome for Testing is shared" in sent[1]["note"]
            assert agent.declined_turn == agent.speech_turn  # paused after three
            assert "Wait for the user" in sent[2]["note"]
        finally:
            await s.close()

    asyncio.run(run())


def test_a_target_named_without_its_at_sign_is_still_a_target():
    from freefall.live.agent import with_target_ref

    assert with_target_ref('click "Reply"') == 'click @"Reply"'
    assert with_target_ref('scroll "Changelog" 0 300') == 'scroll @"Changelog" 0 300'
    assert with_target_ref('click @"Reply"') == 'click @"Reply"'
    assert with_target_ref('type "Reply"') == 'type "Reply"'  # text, never a target
    assert with_target_ref("click 10 20") == "click 10 20"


def test_scrolling_a_named_pane_targets_the_pane_not_its_heading():
    """Final sanity run: "scroll the changelog" matched the heading above the
    pane (or nothing), and the wheel there moved the page."""
    from freefall.live.resolve import match_ax, match_scroller

    cands = [
        {"role": "AXStaticText", "value": "Changelog (scrolls on its own)", "x": 141, "y": 690, "w": 248, "h": 21},
        {"role": "AXGroup", "label": "Changelog", "x": 120, "y": 671, "w": 1020, "h": 249},
        {"role": "AXGroup", "label": "Changelog pane", "x": 141, "y": 722, "w": 978, "h": 195},
        {"role": "AXButton", "title": "Send", "x": 10, "y": 10, "w": 40, "h": 20},
    ]
    c, _ = match_scroller("Changelog", cands)
    assert c["label"] == "Changelog pane"  # the innermost: the one that scrolls
    assert match_scroller("Send", cands) is None  # a button is never a scroller
    assert match_scroller("the", cands) is None
    # A click keeps preferring the control or text over a container of that name.
    assert match_ax("Changelog", cands)[0]["role"] == "AXStaticText"


def test_a_spoken_yes_reaches_the_approval_when_the_provider_sends_no_words(monkeypatch):
    """Final sanity run: Gemini heard "yes" as voice activity but sent no
    transcript, and the approval expired. The Mac's own speech model hears it."""
    from types import SimpleNamespace

    import freefall.audio.local_speech as local_speech
    import freefall.audio.stt as stt_mod

    class STT:
        async def transcribe(self, pcm, rate):
            return "Yes."

    monkeypatch.setattr(stt_mod, "make_stt", lambda spec, cfg: STT())
    monkeypatch.setattr(local_speech, "is_local", lambda spec: True)

    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        s.voice_answer = AsyncMock(return_value="answered")
        speech = tone(0.6, rate=24000) + silence(1.0, rate=24000)
        s.confirming = SimpleNamespace(announced_t=None)  # not said out loud yet: not listened for
        agent._approval_audio(speech)
        await asyncio.sleep(0.05)
        assert not s.voice_answer.await_count
        s.confirming = SimpleNamespace(announced_t=0.0)
        for i in range(0, len(speech), 4800):
            agent._approval_audio(speech[i:i + 4800])
        await asyncio.gather(*agent._answer_tasks)
        return s.voice_answer

    answer = asyncio.run(run())
    answer.assert_awaited_once()
    assert answer.await_args.args[0] == "Yes." and answer.await_args.kwargs["path"] == "local_stt"


def test_a_page_scroll_request_scrolls_only_the_pages_it_asks_for():
    """Final sanity run: "Scroll down." heard as "Roll down." got two page-downs
    from two scroll_page calls; the exact-phrase guard never matched it."""
    from freefall.live.agent import pages_asked

    assert pages_asked("Roll down.") == 1
    assert pages_asked("scroll down please") == 1
    assert pages_asked("Scroll down five pages.") == 5
    assert pages_asked("scroll down 3 pages") == 3
    assert pages_asked("go back to the top of the page") == 10
    assert pages_asked("scroll down a couple of pages") == 2
    assert pages_asked("two more pages") == 2

    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        agent._resolve_line = AsyncMock(return_value=("press pagedown", None))
        sent = []

        async def live_act(lines):
            sent.append(lines[0])
            return [f"{lines[0]} (ok)"]

        s.live_act = live_act
        agent.user_text = "Roll down."
        first = await agent.tool_scroll_page("down")
        second = await agent.tool_scroll_page("down")
        agent.speech_turn += 1
        # As the provider delivers it: the words, then turn_complete clears
        # user_text after the first call (last_utterance keeps them).
        agent.user_text = "Scroll down five pages."
        many = [await agent.tool_scroll_page("down")]
        agent.last_utterance, agent.user_text = agent.user_text, ""
        many += [await agent.tool_scroll_page("down") for _ in range(5)]
        return first, second, many, sent

    first, second, many, sent = asyncio.run(run())
    assert first["ok"] and "already scrolled" in second.get("note", "")
    assert len(sent) == 1 + 5, sent  # one page, then five, never a sixth
    assert "already scrolled" in many[-1].get("note", "")


def test_a_scroll_target_not_on_screen_is_not_replaced_by_another():
    from freefall.live.resolve import Found

    """Final sanity run: "Changelog" was off screen, and paragraphs were scrolled instead."""
    async def run():
        s, _ = local_session()
        agent = LiveAgent(s, FakeLiveBackend(), Resolver(None, None, s.ring.newest), None)
        found = {"Paragraph 8": Found(10, 20, "Paragraph 8", "ax", 1.0)}
        agent._find_target = AsyncMock(side_effect=lambda desc, **kw: found.get(desc))
        missing = await agent._resolve_line('scroll @"Changelog" 0 300')
        other = await agent._resolve_line('scroll @"Paragraph 8" 0 300')
        click = await agent._resolve_line('click @"Paragraph 8"')  # clicks are not scrolls
        agent.speech_turn += 1  # a new request may scroll anything again
        later = await agent._resolve_line('scroll @"Paragraph 8" 0 300')
        return missing, other, click, later

    missing, other, click, later = asyncio.run(run())
    assert missing[0] is None and "do not scroll other parts" in missing[1]
    assert other[0] is None and "'Changelog' is not on screen" in other[1]
    assert click[1] is None and later[1] is None
