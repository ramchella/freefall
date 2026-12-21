"""Instant commands: matched before any model call, run through the safety
gate and the session's mode. No TCP, no model, no key, no real input."""

import asyncio
import json
import socket
import statistics
import sys
import time
from contextlib import asynccontextmanager
from io import BytesIO

import pytest
from PIL import Image

from freefall import instant
from freefall.commands import Command, Rejected, parse_line
from freefall.config import Config
from freefall.safety.gate import SafetyGate
from freefall.server import Hub
from freefall.server.session import HEADER
from brain_host import as_brain_host
from ws_test_server import APP_OWNER_TOKEN, owner_fields, socket_dir, ws_connection


# ------------------------------------------------------------------ grammar
@pytest.mark.parametrize(
    "text, kind, extra",
    [
        ("scroll down", "scroll", dict(dy=360)),
        ("type ‘hello’", "type", dict(text="hello")),
        ("type ‘don’t’", "type", dict(text="don't")),
        ("Scroll up 5", "scroll", dict(dy=-600)),
        ("scroll down by 2 notches", "scroll", dict(dy=240)),
        ("scroll down 2 lines", "scroll", dict(dy=80)),
        ("scroll up 1 line", "scroll", dict(dy=-40)),
        ("scroll down a bit", "scroll", dict(dy=120)),
        ("scroll up a lot", "scroll", dict(dy=-960)),
        ("please scroll down.", "scroll", dict(dy=360)),
        ("Scroll down a full page", "scroll", dict(pages=1.0, dy=0)),
        ("scroll down a page", "scroll", dict(pages=1.0)),
        ("scroll up one whole screen", "scroll", dict(pages=-1.0)),
        ("scroll down 2 pages", "scroll", dict(pages=2.0)),
        ("scroll down three pages", "scroll", dict(pages=3.0)),
        ("scroll up half a page", "scroll", dict(pages=-0.5)),
        ("page down", "scroll", dict(pages=1.0)),
        ("Page up.", "scroll", dict(pages=-1.0)),
        ("Another page, please", "scroll", dict(pages=1.0)),
        ("one more page", "scroll", dict(pages=1.0)),
        ("next tab", "press", dict(keys=("control", "tab"))),
        ("go to the previous tab", "press", dict(keys=("control", "shift", "tab"))),
        ("zoom in", "press", dict(keys=("cmd", "="))),
        ("zoom out", "press", dict(keys=("cmd", "-"))),
        ("press cmd+t", "press", dict(keys=("cmd", "t"))),
        # Any whitespace after the verb, not just a literal space (#422):
        # pasted text with a tab or nonbreaking space is still this command.
        ("press\tcmd+t", "press", dict(keys=("cmd", "t"))),
        ("press\u00a0cmd+t", "press", dict(keys=("cmd", "t"))),
        ("press command shift t", "press", dict(keys=("cmd", "shift", "t"))),
        ("press return", "press", dict(keys=("return",))),
        ("click", "click", dict(count=1, button="left")),
        ("double click", "click", dict(count=2)),
        ("double\tclick", "click", dict(count=2)),
        ("right-click here", "click", dict(button="right")),
        ("right\u00a0click", "click", dict(button="right")),
        # A run of whitespace between the modifier and "click" is still that
        # click (#422): pasted text often carries tabs, double spaces or
        # nonbreaking spaces, and none of them may downgrade the action.
        ("double  click", "click", dict(count=2)),
        ("right  click", "click", dict(button="right")),
        ("double\u00a0\u00a0click", "click", dict(count=2)),
        ("right \t click", "click", dict(button="right")),
        ("double \u00a0 click", "click", dict(count=2)),
        ("right\u2003click", "click", dict(button="right")),
        ("type hello world", "type", dict(text="hello world")),
        ('type "see you at 5, ok"', "type", dict(text="see you at 5, ok")),
        ("type\thello", "type", dict(text="hello")),
        ("type\u00a0hello", "type", dict(text="hello")),
        ("open Safari", "open", dict(text="Safari")),
        ("open\tSafari", "open", dict(text="Safari")),
        ("open\u00a0Safari", "open", dict(text="Safari")),
        ("open Messages", "open", dict(text="Messages")),
        ("open the Messages app", "open", dict(text="Messages")),
        ("open the Downloads folder", "open", dict(text="Downloads")),
        ("open System Settings", "open", dict(text="System Settings")),
        ("open ~/Projects", "open", dict(text="~/Projects")),
    ],
)
def test_grammar_matches(text, kind, extra):
    m = instant.match(text, platform="macos")  # cmd zoom; ctrl off macOS (test_platform.py)
    assert m is not None and m.kind == kind
    for k, v in extra.items():
        assert getattr(m, k) == v


@pytest.mark.parametrize(
    "text",
    [
        "find the cheapest flight to Lisbon",
        "open settings and turn on dark mode",
        "open the file in Preview",
        "open the first Gmail message",
        "open first Gmail message",
        "open the latest email",
        "open the result",
        "open unread messages",
        "open first result",
        "type a reply to Anna",
        "type thanks, see you then",
        "press the blue button",
        "scroll down and click buy",
        "scroll down 500",
        "click the Send button",
        "again",  # no scroll yet
        "a little more",
        "",
        "   ",
        "type",
        "open",
    ],
)
def test_everything_else_goes_to_the_model(text):
    assert instant.match(text) is None


@pytest.mark.parametrize("gap", [" \t\u00a0", " " * 600], ids=["mixed", "padded"])
def test_strip_only_the_separators_of_trailing_words(gap):
    assert instant.match(f"open my Rain  Notes{gap}APP,{gap}Please.!") == instant.Intent("open", text="Rain  Notes")
    assert instant.match(f"open the Downloads{gap}folder{gap}application") == instant.Intent("open", text="Downloads")
    assert instant.match(f"press the ctrl+t{gap}keys{gap}please") == instant.Intent("press", keys=("control", "t"))
    assert instant.match(f'type "hello  there"{gap}please') == instant.Intent("type", text="hello  there")
    assert instant.match(f"scroll down,,{gap}please!") is None


def test_padded_requests_match_or_fall_through_promptly():
    # Pasted columns can contain long runs of spaces. As in the safety
    # timing test, take the best of three to tolerate a busy runner.
    gap = " " * 1900
    elapsed = []
    for _ in range(3):
        start = time.perf_counter()
        assert instant.match(f'type "A{gap}B"') == instant.Intent("type", text=f"A{gap}B")
        assert instant.match(f"press ctrl{gap}t") == instant.Intent("press", keys=("control", "t"))
        assert instant.match(f"open Downloads{gap}folder") == instant.Intent("open", text="Downloads")
        assert instant.match(f"open Notes{gap}and type hello") is None
        assert instant.match(f"scroll down,{gap}please continue") is None
        elapsed.append(time.perf_counter() - start)
    assert min(elapsed) < 0.05, elapsed


def test_again_and_a_little_more_only_within_15_s_of_a_scroll():
    last = (100.0, 0, 360)
    again = instant.match("again", last_scroll=last, now=114.9)
    assert again.kind == "repeat" and again.scale == 1.0
    more = instant.match("a little more", last_scroll=last, now=101)
    assert more.kind == "repeat" and more.scale == 0.5
    assert instant.plan(more, 200, 100) == ["scroll 100 50 0 180"]
    assert instant.plan(again, 200, 100) == ["scroll 100 50 0 360"]
    assert instant.match("again", last_scroll=last, now=115.1) is None
    assert instant.match("keep going", last_scroll=(0, 0, -120), now=3).dy == -120
    # Half of a one-line scroll is still one line, same direction.
    assert instant.plan(instant.match("a bit more", last_scroll=(0, 0, -40), now=1), 10, 10) == ["scroll 5 5 0 -40"]


def test_a_page_is_most_of_the_frame_height_and_another_page_repeats_it():
    """Demo parity: "Scroll down a full page" then "Another page, please" run
    with no model call, so they fit a 3 to 4 second budget."""
    page = instant.match("Scroll down a full page")
    assert instant.plan(page, 1280, 800) == ["scroll 640 400 0 680"]  # 85% of 800
    assert instant.plan(instant.match("scroll up 2 pages"), 1280, 800) == ["scroll 640 400 0 -1360"]
    assert instant.plan(instant.match("scroll down half a page"), 1280, 800, (10, 20)) == ["scroll 10 20 0 340"]
    # Within 15 s of a scroll, "another page" repeats that scroll, direction included.
    up = instant.match("Another page, please", last_scroll=(100.0, 0, -680), now=105.0)
    assert up.kind == "repeat" and instant.plan(up, 1280, 800) == ["scroll 640 400 0 -680"]
    # Later than that, or with no scroll before, it is one page down.
    late = instant.match("another page", last_scroll=(100.0, 0, -680), now=130.0)
    assert late.kind == "scroll" and late.pages == 1.0
    assert instant.match("another one", last_scroll=(100.0, 0, 680), now=101.0).kind == "repeat"
    # Not page scrolls: these still go to the model.
    for text in (
        "another",
        "another one",
        "scroll down 40 pages",
        "scroll down a page and click the link",
        "go to the next page of results",
        "another tab",
    ):
        assert instant.match(text) is None, text


def test_plan_lines_parse_and_pass_through_the_gate():
    lines = []
    for text in ["scroll down", "next tab", "zoom in", "press cmd+t", "type hi", "open Safari"]:
        lines += instant.plan(instant.match(text, platform="macos"), 640, 400)
    assert lines == [
        "scroll 320 200 0 360",
        "press control+tab",
        "press cmd+=",
        "press cmd+t",
        'type "hi"',
        'open "Safari"',
    ]
    for line in lines:
        assert isinstance(parse_line(line, width=640, height=400), Command)
    # The click needs the pointer; outside the frame it is refused.
    click = instant.match("click")
    assert instant.plan(click, 640, 400, (10, 20)) == ["click 10 20"]
    assert instant.plan(instant.match("right click"), 640, 400, (10, 20)) == ["click 10 20 right"]
    assert instant.plan(instant.match("double click"), 640, 400, (10, 20)) == ["double 10 20"]
    with pytest.raises(instant.InstantError):
        instant.plan(click, 640, 400, None)
    with pytest.raises(instant.InstantError):
        instant.plan(click, 640, 400, (700, 20))
    # Scrolls land at the pointer when it is over the frame.
    assert instant.plan(instant.match("scroll up"), 640, 400, (5, 6)) == ["scroll 5 6 0 -360"]


@pytest.mark.parametrize(
    "chord, expected",
    [
        ("Ctrl++", ("control", "+")),
        ("Command + +", ("cmd", "+")),
        ("control shift++", ("control", "shift", "+")),
        ("ctrl + c", ("control", "c")),
        ("ctrl t", ("control", "t")),
        ("ctrl plus", ("control", "+")),
        ("ctrl+period", ("control", ".")),
    ],
)
def test_press_keeps_every_spoken_key_through_command_parsing(chord, expected):
    intent = instant.match("press " + chord)
    assert intent is not None and intent.keys == expected
    (line,) = instant.plan(intent, 640, 400)
    cmd = parse_line(line)
    assert isinstance(cmd, Command) and cmd.args["keys"] == list(expected)


# An incomplete chord goes to the model instead of pressing what is left
# (Ctrl alone). "ctrl+." is the period key: see test_press_punctuation_keys.
@pytest.mark.parametrize("chord", ["ctrl+", "shift +", "+x", "ctrl++c", "ctrl+alt+cmd+shift+fn++"])
def test_press_never_runs_an_incomplete_or_oversize_chord(chord):
    assert instant.match("press " + chord) is None


@pytest.mark.parametrize("platform", ["macos", "windows"])
def test_open_is_a_gated_command(monkeypatch, platform):
    # The client's own platform, with its brain on the same machine.
    as_brain_host(monkeypatch, platform)
    gate = SafetyGate(platform=platform)
    cmd = parse_line('open "Safari"')
    assert isinstance(cmd, Command) and cmd.verb == "open" and cmd.args["text"] == "Safari"
    assert isinstance(parse_line('open ""'), Rejected)
    assert gate.needs_risk_check(cmd)
    # Scrolls and the tab and zoom combos are navigation: no risk call.
    for text in ["scroll down", "next tab", "previous tab", "zoom in", "zoom out"]:
        line = instant.plan(instant.match(text, platform=platform), 640, 400)[0]
        assert not gate.needs_risk_check(parse_line(line, width=640, height=400)), line
    # Dangerous text typed instantly is still denied by the gate's rules.
    typed = instant.plan(instant.match('type "sudo rm -rf /"', platform=platform), 10, 10)[0]
    assert asyncio.run(gate.check(parse_line(typed))).action == "deny"


def test_pointer_maps_through_region_or_display():
    class F:
        width, height = 128, 96
        meta = {"display": 7}

    displays = {7: {"id": 7, "width_pt": 64, "height_pt": 48, "scale": 2, "origin": [100, 50]}}
    assert instant.pointer_in_frame(110, 60, F, displays) == (20, 20)
    assert instant.pointer_in_frame(99, 60, F, displays) is None
    assert instant.pointer_in_frame(110, 60, F, {}) is None
    F.meta = {"display": 7, "region": [0, 0, 256, 192]}
    assert instant.pointer_in_frame(128, 96, F, displays) == (64, 48)
    assert instant.pointer_in_frame(float("nan"), 1, F, displays) is None


# ------------------------------------------------------------- session wire
def frame(seq=17, color="white", ts=0.5):
    buf = BytesIO()
    Image.new("RGB", (128, 96), color).save(buf, "JPEG")
    return HEADER.pack(1, ts, seq) + buf.getvalue()


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


async def until(ws, kind, **fields):
    async with asyncio.timeout(3):
        while True:
            event = json.loads(await ws.recv())
            data = event["data"]
            if event["type"] == kind and fields.items() <= data.items():
                return data


class NoNetwork:
    """Fails and counts any attempt to reach the network (unix sockets pass).

    On Windows only, a connection to a socket this process listens on passes
    too: it never leaves the process, asyncio builds its self-pipe that way
    there, and the test server listens on loopback TCP (ws_test_server).
    The Windows proactor connects with ConnectEx, not socket.connect, so there
    an asyncio connection to an IP literal is not seen by this guard."""

    def __init__(self, monkeypatch):
        self.calls = []
        real_connect = socket.socket.connect
        real_connect_ex = socket.socket.connect_ex
        real_listen = socket.socket.listen
        listening = set()
        me = self

        def listen(sock, *args):
            result = real_listen(sock, *args)
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                listening.add(sock.getsockname()[:2])
            return result

        def leaves_process(sock, address):
            return sock.family in (socket.AF_INET, socket.AF_INET6) and tuple(address[:2]) not in listening

        def connect(sock, address):
            if leaves_process(sock, address):
                me.calls.append(("connect", address))
                raise AssertionError(f"network call to {address}")
            return real_connect(sock, address)

        def connect_ex(sock, address):
            if leaves_process(sock, address):
                me.calls.append(("connect_ex", address))
                raise AssertionError(f"network call to {address}")
            return real_connect_ex(sock, address)

        def getaddrinfo(*args, **kwargs):
            me.calls.append(("getaddrinfo", args[:2]))
            raise AssertionError("DNS lookup")

        def no_model(*args, **kwargs):
            me.calls.append(("model", args[:1]))
            raise AssertionError("a model was built")

        if sys.platform == "win32":
            monkeypatch.setattr(socket.socket, "listen", listen)
        monkeypatch.setattr(socket.socket, "connect", connect)
        monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
        monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
        monkeypatch.setattr("freefall.server.session.get_provider", no_model)


@asynccontextmanager
async def client(mode="dry-run", platform=None, **cfg):
    # A real provider and decider spec with no key set: instant commands must
    # not need either.
    config = Config(**{"provider": "openai:gpt-6-luna", "decider": "openai:gpt-6-luna", "stt": "fake:search", **cfg})
    hub = Hub(config, owner_token=APP_OWNER_TOKEN)  # the app that started the brain
    with socket_dir() as tmp:
        async with ws_connection(hub.websocket, tmp + "/ws") as ws:
            await send(
                ws,
                "session.create",
                mode=mode,
                modes=["dry-run", "background", "drive"],
                drive_consent=True,
                **({"platform": platform} if platform else {}),
                **owner_fields(),
                displays=[dict(id=7, width_pt=64, height_pt=48, scale=2, origin=[100, 50])],
            )
            await until(ws, "computer.label.updated", label="Listening")
            await ws.send(frame())
            await send(ws, "media.frame.meta", seq=17, display=7)
            s = next(iter(hub.sessions))
            await s.ring.wait_first()
            yield ws, s


async def page_moved(ws, s, color):
    """The client's next frame after an action: `color` differs from the last
    frame's when the screen moved, and is the same picture when it did not."""
    await asyncio.sleep(0.05)
    seq = s.ring.seq + 1
    await ws.send(frame(seq, color=color, ts=1.0 + seq))
    await send(ws, "media.frame.meta", seq=seq, display=7)


async def ack(ws, c, ok=True, error=None):
    r = dict(cmd_id=c["cmd_id"], at=1, ok=ok)
    if error:
        r["error"] = error
    await send(ws, "computer.command.results", results=[r])


@pytest.mark.parametrize("platform", ["win32", "darwin"])
def test_no_network_passes_only_this_process_listeners_and_only_on_windows(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    net = NoNetwork(monkeypatch)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        own = server.getsockname()
        blocked = [("127.0.0.1", 9), ("127.0.0.2", own[1])]  # a local model server; same port, other host
        if platform == "win32":
            with socket.socket() as inside:
                inside.connect(own)
        else:
            blocked.insert(0, own)  # macOS and Linux stay as strict as before
        for address in blocked:
            with socket.socket() as outside, pytest.raises(AssertionError, match="network call"):
                outside.connect(address)
    assert net.calls == [("connect", a) for a in blocked]


def test_done_check_scroll_down_text_to_posted_event_under_50_ms_no_network(monkeypatch):
    """Done check: typed "scroll down" -> `computer.commands` posted to the
    client and acknowledged, under 50 ms, with zero network calls."""
    for name in ("OPENAI_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    net = NoNetwork(monkeypatch)
    to_command, to_ack = [], []

    async def run():
        async with client("dry-run") as (ws, s):
            for _ in range(7):
                t0 = time.perf_counter()
                await send(ws, "input.text.append", text="scroll down")
                c = (await until(ws, "computer.commands"))["cmds"][0]
                to_command.append((time.perf_counter() - t0) * 1000)
                assert c["line"] == "scroll 64 48 0 360" and c["mode"] == "dry-run"
                await ack(ws, c)
                report = await until(ws, "clock.report", cmd_id=c["cmd_id"])
                to_ack.append((time.perf_counter() - t0) * 1000)
                # No model wrote the line: not measured, never a made-up 0 ms.
                assert report["inf"] is None and report["net"] is None and report["line"] is None
                assert report["obs"] is not None
                await until(ws, "computer.label.updated", label="Listening")
                await asyncio.wait_for(s.job, 1)

    asyncio.run(run())
    print(
        f"\ninstant scroll: text->posted median {statistics.median(to_command):.1f} ms "
        f"(max {max(to_command):.1f}), text->acknowledged median {statistics.median(to_ack):.1f} ms "
        f"(max {max(to_ack):.1f}), network calls {len(net.calls)}"
    )
    assert net.calls == []
    assert statistics.median(to_command) < 50
    assert statistics.median(to_ack) < 50


def test_instant_runs_through_gate_and_mode(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "input.text.append", text="next tab")
            safety = await until(ws, "computer.safety.finished")
            assert safety["outcome"] == "allow"  # control+tab is a safe navigation combo
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+tab" and c["mode"] == "background"
            await ack(ws, c)
            done = await until(ws, "task.updated", state="done")
            assert done["title"] == "next tab"
            await asyncio.wait_for(s.job, 1)

            # The gate's rules apply: dangerous text is denied, nothing is sent.
            await send(ws, "input.text.append", text='type "sudo rm -rf ~"')
            assert (await until(ws, "computer.safety.finished"))["outcome"] == "block"
            err = await until(ws, "error", code="instant")
            assert "did not run" in err["message"]
            await asyncio.wait_for(s.job, 1)
            assert not any(v == "type" for _, v, _ in s.acted)

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["background", "drive"])
def test_scroll_down_is_done_only_when_the_screen_moves(monkeypatch, mode):
    """Public benchmark: "scroll down" was reported done while the page stayed
    still. The client accepting the scroll is not enough: the next frames must
    show a change, else the task stops and says nothing moved."""
    NoNetwork(monkeypatch)

    async def scroll(ws, s, then_frame):
        await send(ws, "input.text.append", text="scroll down")
        c = (await until(ws, "computer.commands"))["cmds"][0]
        assert c["line"] == "scroll 64 48 0 360"
        await ack(ws, c)
        if then_frame is not None:
            await page_moved(ws, s, then_frame)

    async def run():
        async with client(mode) as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            # The page moved: a changed frame after the scroll.
            await scroll(ws, s, "gray")
            await until(ws, "task.updated", title="scroll down", state="done")
            await asyncio.wait_for(s.job, 2)
            # The page stayed still: the next frame is the same picture.
            await scroll(ws, s, "gray")
            err = await until(ws, "error", code="instant")
            assert "nothing on screen moved" in err["message"]
            await asyncio.wait_for(s.job, 2)
            assert s.stopped
            # No new frame at all: it cannot say it scrolled either.
            s.stopped.clear()
            await scroll(ws, s, None)
            err = await until(ws, "error", code="instant")
            assert "no new screen frame" in err["message"]
            await asyncio.wait_for(s.job, 2)
            assert s.stopped

    asyncio.run(run())


def test_dry_run_scroll_does_not_wait_for_the_screen(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("dry-run") as (ws, s):
            await send(ws, "input.text.append", text="scroll down")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await until(ws, "task.updated", title="scroll down", state="done")
            await asyncio.wait_for(s.job, 1)
            assert not s.stopped

    asyncio.run(run())


def test_again_repeats_the_last_scroll_and_click_uses_the_pointer(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, s):
            await send(ws, "input.text.append", text="scroll down 2", pointer=dict(x=110, y=60))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 20 20 0 240" and c["mode"] == "drive"
            await ack(ws, c)
            await page_moved(ws, s, "gray")
            await asyncio.wait_for(s.job, 1)
            # No pointer with this request (typed): the frame centre.
            await send(ws, "input.text.append", text="a little more")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 64 48 0 120"
            await ack(ws, c)
            await page_moved(ws, s, "silver")
            await asyncio.wait_for(s.job, 1)
            assert not s.stopped
            # A typed "click" has no pointer: nothing is clicked.
            await send(ws, "input.text.append", text="click")
            assert "pointer" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)
            await send(ws, "input.text.append", text="click", pointer=dict(x=110, y=60))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 20 20" and c["target"] == dict(x=20, y=20, display=7)
            await ack(ws, c)
            await asyncio.wait_for(s.job, 1)
            # Outside the frame: no click, a plain-words error.
            await send(ws, "input.text.append", text="click", pointer=dict(x=10, y=10))
            assert "pointer" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)
            # A client refusal ends the instant task with its reason.
            await send(ws, "input.text.append", text="open Nonexistent App")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'open "Nonexistent"'
            await ack(ws, c, ok=False, error="open_not_found")
            assert "no app or folder" in (await until(ws, "error", code="instant"))["message"]

    asyncio.run(run())


class ClickingPlanner:
    """A stand-in planner: clicks once for "pick the pricing result", else
    just answers. `tasks` records each task it was asked to plan."""

    name = "fake:test"
    timing = None

    def __init__(self):
        self.tasks = []
        self.clicked = False

    async def stream(self, messages, *a, **kw):
        text = messages[-1].content
        self.tasks.append(text.split("Task: ", 1)[-1].split("\n", 1)[0])
        if "pick the pricing result" in text and not self.clicked:
            self.clicked = True
            yield 'click 10 10\ndone "opened"\n'
        else:
            yield 'done "answered"\n'


async def request(ws, s, text, refuse_clicks=False):
    """Send one typed request, ack what the client is asked to run, and return
    those lines once the task ends."""
    lines = []
    await send(ws, "input.text.append", text=text, pointer=dict(x=110, y=60))
    async with asyncio.timeout(5):
        while True:
            event = json.loads(await ws.recv())
            if event["type"] == "computer.commands":
                for c in event["data"]["cmds"]:
                    lines.append(c["line"])
                    refused = refuse_clicks and c["line"].startswith("click")
                    await ack(ws, c, ok=not refused, error="stale_target" if refused else None)
                    if refused:  # the planner looks again at a newer frame
                        seq = s.ring.newest().seq + 1
                        await ws.send(frame(seq))
                        await send(ws, "media.frame.meta", seq=seq, display=7)
            data = event["data"]
            if event["type"] == "task.updated" and data["title"] == text and data["state"] != "active":
                break
    while s.job and not s.job.done():
        await asyncio.sleep(0)
    return lines


AGAIN_AFTER = {
    # case: (requests between "scroll down" and the repeat, repeat phrase, seconds later, replays the scroll)
    "right after": ([], "again", 0, True),
    "after 16 s": ([], "again", 16, False),
    "after a planner click": (["pick the pricing result"], "again", 0, False),
    "after a click that failed": (["pick the pricing result!refuse"], "again", 0, False),
    "after a key": (["press tab"], "again", 0, False),
    "after typed text": (['type "hello"'], "again", 0, False),
    "a little more after a click": (["pick the pricing result"], "a little more", 0, False),
    "keep going after a click": (["pick the pricing result"], "keep going", 0, False),
    # The planner only answered: no input went out, so the scroll still repeats.
    "after a request that sent no input": (["summarize this page"], "again", 0, True),
}


@pytest.mark.parametrize("case", list(AGAIN_AFTER))
def test_again_repeats_a_scroll_only_while_no_other_input_went_out(monkeypatch, case):
    """Once a click, key or typed text has gone out (even a refused one), the
    scroll is not what the user is looking at any more: "again" goes to the
    planner, which sees the screen."""
    between, phrase, later, replays = AGAIN_AFTER[case]
    net = NoNetwork(monkeypatch)
    planner = ClickingPlanner()
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *a, **kw: planner)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")  # stand-in planner: a task's start checks that one is set

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            assert await request(ws, s, "scroll down") == ["scroll 20 20 0 360"]
            for text in between:
                await request(ws, s, text.removesuffix("!refuse"), refuse_clicks=text.endswith("!refuse"))
            if later:
                now = s.clock.now
                monkeypatch.setattr(s.clock, "now", lambda: now() + later)
            planned = len(planner.tasks)
            return await request(ws, s, phrase), planner.tasks[planned:]

    lines, planned = asyncio.run(run())
    if replays:
        assert lines == ["scroll 20 20 0 360"] and planned == []
    else:
        assert not any(line.startswith("scroll") for line in lines)
        assert planned == [phrase]
    assert [c for c in net.calls if c[0] != "model"] == []


def test_another_page_after_a_click_is_a_page_not_the_old_scroll(monkeypatch):
    NoNetwork(monkeypatch)
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *a, **kw: ClickingPlanner())
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await request(ws, s, "scroll down 5")
            right_after = await request(ws, s, "another page")
            await request(ws, s, "pick the pricing result")
            return right_after, await request(ws, s, "another page")

    right_after, after_click = asyncio.run(run())
    assert right_after == ["scroll 20 20 0 600"]  # the same scroll again
    assert len(after_click) == 1 and after_click[0].startswith("scroll ") and after_click != right_after


def test_spoken_click_lands_at_the_pointer_from_push_to_talk(monkeypatch):
    """Voice: synthesized PCM and a fake recognizer, never the microphone."""
    NoNetwork(monkeypatch)

    async def run():
        async with client("dry-run", stt="fake:click") as (ws, s):
            await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 1200)  # a square wave, not silence
            await send(ws, "input.audio.end", pointer=dict(x=132, y=74))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 64 48" and c["mode"] == "dry-run"
            await ack(ws, c)
            await until(ws, "task.updated", title="click", state="done")

    asyncio.run(run())


def test_unmatched_text_still_goes_to_the_model(monkeypatch):
    built = []

    class Planner:
        name = "fake:test"
        timing = None

        async def stream(self, *a, **kw):
            yield 'done "ok"\n'

    def provider(*args, **kwargs):
        built.append(args[0])
        return Planner()

    monkeypatch.setattr("freefall.server.session.get_provider", provider)
    monkeypatch.setenv(
        "OPENAI_API_KEY", "test-key"
    )  # stand-in planner: no real key, but a task's start checks that one is set (missing_key)

    async def run():
        async with client("dry-run", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="find the cheapest flight")
            await until(ws, "computer.label.updated", label="Thinking")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])  # the model's done line
            await asyncio.wait_for(s.job, 3)
            # "again" with no scroll in the last 15 s is not instant either.
            await send(ws, "input.text.append", text="again")
            await until(ws, "computer.label.updated", label="Thinking")
            await ack(ws, (await until(ws, "computer.commands"))["cmds"][0])
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())
    assert built == ["openai:gpt-6-luna", "openai:gpt-6-luna"]


def test_linux_background_instant_commands_go_to_the_planner(monkeypatch):
    # Linux Background refuses pointer/key lines, so "type hello" must reach
    # the planner (which can use type #N), not the instant path. `open`
    # stays instant: the client answers it itself.
    as_brain_host(monkeypatch, "linux")
    built = []

    class Planner:
        name = "fake:test"
        timing = None

        async def stream(self, *a, **kw):
            yield 'done "ok"\n'

    def provider(*args, **kwargs):
        built.append(args[0])
        return Planner()

    monkeypatch.setattr("freefall.server.session.get_provider", provider)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run():
        async with client("background", platform="linux", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text="type hello")
            await until(ws, "computer.label.updated", label="Thinking")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'done "ok"'
            await ack(ws, c)
            await asyncio.wait_for(s.job, 3)

            await send(ws, "input.text.append", text="open Nonexistent App")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == 'open "Nonexistent"'
            await ack(ws, c, ok=False, error="open_not_found")
            assert "no app or folder" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 3)

    asyncio.run(run())
    assert built == ["openai:gpt-6-luna"]


@pytest.mark.parametrize(
    "request_text, expected_line, refusal, expected_err",
    [
        ("open Nonexistent App", 'open "Nonexistent"', "open_not_found", "no app or folder"),
        ("open example.com", 'open "https://example.com"', "open_not_found", "no app or folder"),
        # Public #923 with the lead's rule: an app name with a spoken full
        # stop stays an app, and a host keeps its https link.
        ("Open Notes.", 'open "Notes"', "open_not_found", "no app or folder"),
        ("Open Amazon.com.", 'open "https://Amazon.com"', "open_not_found", "no app or folder"),
        ("open YouTube", 'open "YouTube"', "off_target_app", "only acts in its target app"),
    ],
)
def test_open_refusals_stay_instant_and_never_call_planner(
    monkeypatch, request_text, expected_line, refusal, expected_err
):
    as_brain_host(monkeypatch, "macos")
    net = NoNetwork(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run():
        async with client("background", decider="fake") as (ws, s):
            await send(ws, "input.text.append", text=request_text)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == expected_line
            await ack(ws, c, ok=False, error=refusal)
            err = await until(ws, "error", code="instant")
            assert expected_err in err["message"]
            await until(ws, "computer.label.updated", label="Listening")
            await asyncio.wait_for(s.job, 3)
            assert s.stopped

    asyncio.run(run())
    assert net.calls == []


@pytest.mark.parametrize(
    "text,keys",
    [
        ("press cmd+.", ("cmd", ".")),
        ("press cmd + .", ("cmd", ".")),
        ("press ctrl+. please", ("control", ".")),
        ("press cmd+..", ("cmd", ".")),  # the key, then the end of the sentence
        ("press cmd++", ("cmd", "+")),
        ("press cmd++.", ("cmd", "+")),
        ("press cmd++ key", ("cmd", "+")),
    ],
)
def test_press_punctuation_keys(text, keys):
    assert instant.match(text) == instant.Intent("press", keys=keys)


@pytest.mark.parametrize("text", ["press cmd+", "press cmd +", "press cmd+!", "press shift+!"])
def test_half_a_chord_never_presses_the_modifier_alone(text):
    assert instant.match(text) is None

@pytest.mark.parametrize(("request_text", "app"), [
    ("Could you open Free Fall Test Chat and send a message to Robin", "Free Fall Test Chat"),
    ("Open Messages, then draft a message", "Messages"),
    ("Open Messages and send a message if Robin agrees", None),
    ("Open https://example.com and send a message", None),
    ("Ask Robin to open Messages and send a reply", None),
    ("Open Messages", None),
])
def test_explicit_messaging_app_keeps_the_full_request_on_the_planner_path(request_text, app):
    assert instant.messaging_app(request_text) == app


# ------------------------------------------- "again" stays in the scroll's app
def test_a_repeat_stays_in_the_app_the_scroll_ran_in():
    """(upstream #1378) Once another app has input, "again" is not that
    scroll any more: it goes to the planner, which looks at the screen."""
    made = (100.0, 0, 120, "Safari")
    same = instant.match("again", last_scroll=made, now=105.0, app="Safari")
    assert same is not None and same.kind == "repeat" and same.dy == 120
    assert instant.match("a little more", last_scroll=made, now=105.0, app="safari.app").kind == "repeat"
    assert instant.match("again", last_scroll=made, now=105.0, app="Notes") is None
    assert instant.match("keep going", last_scroll=made, now=105.0, app="Notes") is None
    # "another page" falls back to a page in the app that has input now,
    # never to the other app's scroll.
    other = instant.match("another page", last_scroll=(100.0, 0, -680, "Safari"), now=105.0, app="Notes")
    assert other.kind == "scroll" and other.pages == 1.0
    # A client that reports no app: nothing to compare, the 15 s window decides.
    assert instant.match("again", last_scroll=(100.0, 0, 120, None), now=105.0, app=None).kind == "repeat"
    assert instant.match("again", last_scroll=(100.0, 0, 120, None), now=105.0, app="Notes").kind == "repeat"


@pytest.mark.parametrize(
    "front, during, after, repeats",
    [
        ("Safari", None, "Safari", True),
        ("Safari", None, "Notes", False),
        ("Safari", "Notes", "Notes", False),  # switched while the scroll was in flight
        ("Safari", "", "Safari", False),  # the client stopped naming the app
        (None, None, None, True),  # a client that never names one
    ],
)
def test_a_scroll_remembers_the_app_it_was_sent_to(front, during, after, repeats):
    from unittest.mock import AsyncMock

    from freefall.server.dispatch import WireSink
    from freefall.server.session import Session

    async def run():
        s = Session(Config(provider="fake", decider="fake"), ws=AsyncMock())  # over the wire
        s.mode = "dry-run"
        s.cmd_id = "c_000000000001"
        if front:
            s.state["frontmost_app"] = front

        async def request(*args, **kwargs):
            if during is not None:
                s.state.pop("frontmost_app", None)
                if during:
                    s.state["frontmost_app"] = during
            return {"ok": True}

        async def label(_):
            pass

        s.request, s.label = request, label
        try:
            s.media(HEADER.pack(1, 0.5, 1) + _jpeg())
            result = await WireSink(s).execute(parse_line("scroll 1 1 0 120"), s.ring.newest())
            assert result.error is None
            s.state.pop("frontmost_app", None)
            if after:
                s.state["frontmost_app"] = after
            intent = instant.match("again", last_scroll=s.last_scroll, now=s.clock.now(), app=after)
            assert (intent is not None and intent.kind == "repeat") is repeats
        finally:
            await s.close()

    asyncio.run(run())


def _jpeg():
    buf = BytesIO()
    Image.new("RGB", (128, 96), "white").save(buf, "JPEG")
    return buf.getvalue()


# ------------------------------------- each request keeps its own pointer
@pytest.mark.parametrize("first", [dict(pointer=dict(x=110, y=60)), {}], ids=["pointer", "none"])
def test_a_request_refused_as_busy_cannot_move_a_pending_click(monkeypatch, first):
    """(upstream #283) The pending click lands where its own request pointed."""
    NoNetwork(monkeypatch)

    async def run():
        async with client() as (ws, s):
            ready = asyncio.Event()

            async def fresh(*, allow_held=False):
                await ready.wait()

            monkeypatch.setattr(s, "fresh", fresh)
            await send(ws, "input.text.append", text="click", **first)
            # A History replay never supersedes the running task, so it is
            # refused as busy (a new typed request would replace the click).
            await send(ws, "input.text.append", text="click", pointer=dict(x=140, y=80), replay=True)
            await until(ws, "error", code="bad_event")
            ready.set()
            if first:
                c = (await until(ws, "computer.commands"))["cmds"][0]
                assert c["line"] == "click 20 20"
                await ack(ws, c)
            else:
                # Nor can the refused request supply a pointer it lacked.
                assert "pointer" in (await until(ws, "error", code="instant"))["message"]
            await asyncio.wait_for(s.job, 1)

    asyncio.run(run())


def test_a_spoken_click_keeps_its_pointer_while_it_is_transcribed(monkeypatch):
    """(upstream #283) A typed request while speech is being recognized does
    not move the spoken click."""
    NoNetwork(monkeypatch)
    started, finish = asyncio.Event(), asyncio.Event()

    async def transcribe(self, pcm, rate):
        started.set()
        await finish.wait()
        return "click"

    monkeypatch.setattr("freefall.audio.stt.FakeSTT.transcribe", transcribe)

    async def run():
        async with client(stt="fake:click") as (ws, s):
            await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x10\x00\xf0" * 1200)
            await send(ws, "input.audio.end", pointer=dict(x=110, y=60))
            await asyncio.wait_for(started.wait(), 2)
            await send(ws, "input.text.append", text="scroll down", pointer=dict(x=140, y=80))
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "scroll 80 60 0 360"
            await ack(ws, c)
            await page_moved(ws, s, "gray")
            await asyncio.wait_for(s.job, 2)
            finish.set()
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "click 20 20"
            await ack(ws, c)
            await asyncio.wait_for(s.job, 2)

    asyncio.run(run())


@pytest.mark.parametrize(
    ("text", "keys", "line"),
    [
        ("press cmd++", ("cmd", "+"), "press cmd++"),
        ("press plus", ("+",), "press plus"),
        ("press cmd + shift + t", ("cmd", "shift", "t"), "press cmd+shift+t"),
        ("press ctrl+f 4", ("control", "f", "4"), "press control+f+4"),
        ("press ctrl+f 4++", ("control", "f", "4", "+"), "press control+f+4++"),
    ],
)
def test_press_keeps_a_literal_plus_key(text, keys, line):
    # upstream #1161, #2293: "press cmd +" posted a bare cmd (the Windows key opens Start).
    intent = instant.match(text, platform="macos")
    assert intent is not None and intent.keys == keys
    assert instant.plan(intent, 640, 400) == [line]
    parsed = parse_line(line)
    assert isinstance(parsed, Command) and parsed.args["keys"] == list(keys)


# A spoken "cmd +" reads as an unfinished "cmd+" (main): it goes to the model
# rather than pressing a bare modifier.
@pytest.mark.parametrize(
    "text",
    ["press +", "press cmd +", "press ctrl +", "press cmd+++", "press +cmd++", "press cmd++shift++", "press a b c d e f"],
)
def test_press_with_an_empty_or_extra_key_goes_to_the_model(text):
    assert instant.match(text, platform="macos") is None


@pytest.mark.parametrize(
    "text",
    [
        'type "Ada" then press Tab and type "Lovelace"',
        'type "Ada" into "First Name"',
        "type ‘Ada’ into ‘First Name’",
        "type 'Ada' into John's 'First Name'",
        r'type "Say \"yes\"" then type "no"',
        "type “Ada”, THEN type “Lovelace”",
    ],
)
def test_two_quoted_values_with_a_task_between_go_to_the_model(text):
    # upstream #869: the first and last quote were paired, so this typed 'Ada" then press Tab ...'.
    assert instant.match(text) is None


@pytest.mark.parametrize(
    ("text", "typed"),
    [
        ('type "Meet at 5, then call"', "Meet at 5, then call"),
        ("type 'Don't stop, we'll call'", "Don't stop, we'll call"),
        ('type "Say "yes" and "no""', 'Say "yes" and "no"'),
        ('type "["yes", "no"]"', '["yes", "no"]'),
    ],
)
def test_one_quoted_value_with_inner_quotes_is_still_typed(text, typed):
    intent = instant.match(text)
    assert intent is not None and intent.kind == "type" and intent.text == typed


@pytest.mark.parametrize("text", ["rıght click", "zoom ın", "scroll up fıve pages", "ſcroll down", "ſcroll up 2"])
def test_unicode_command_lookalikes_fall_through(text):
    # upstream #1675: re.I case folding read "rıght click" as a left click and "zoom ın" as zoom out.
    assert instant.match(text, platform="macos") is None


def test_repeat_lookalike_falls_through_after_a_scroll():
    last = (100.0, 0, 360)
    assert instant.match("again", last_scroll=last, now=101).kind == "repeat"
    assert instant.match("agaın", last_scroll=last, now=101) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("RIGHT CLICK", instant.Intent("click", button="right")),
        ("right\u00a0click", instant.Intent("click", button="right")),
        ("Zoom In", instant.Intent("press", keys=("cmd", "="))),
        ("Scroll Up Five Pages", instant.Intent("scroll", pages=-5.0)),
    ],
)
def test_command_case_still_matches(text, expected):
    assert instant.match(text, platform="macos") == expected


def test_a_quoted_app_or_folder_name_still_opens():
    """upstream #1251: open "Safari" matches like open Safari."""
    for text, name in (
        ('open "Safari"', "Safari"),
        ("open 'System Settings'", "System Settings"),
        ('open "the Downloads folder"', "Downloads"),
        ("open \u201cActivity Monitor\u201d", "Activity Monitor"),
    ):
        assert instant.match(text, platform="macos") == instant.Intent("open", text=name), text
    assert instant.match('open "the first message"', platform="macos") is None
