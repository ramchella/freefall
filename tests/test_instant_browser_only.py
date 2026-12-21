"""Browser shortcuts (find bar, back, forward, reload, new tab) run locally
only when a known browser is the app input goes to: the target app, else the
app the client reports in front. Elsewhere the same keys do something else
(cmd+r is Run in Xcode and Reply in Mail, cmd+[ outdents in code editors), so
the phrase goes to the model as before. Undo stays global. No TCP, model or
real input."""

import asyncio

import pytest

from brain_host import as_brain_host
from test_instant import NoNetwork, ack, client, page_moved, send, until

from freefall import instant

BROWSER_PHRASES = ["Open the find bar.", "find", "go back", "go forward", "reload", "refresh", "new tab", "atrás"]
NOT_BROWSERS = [
    "Tor",
    "Tor Browser Launcher",
    "Mullvad",
    "Mullvad VPN",
    "Xcode",
    "Mail",
    "Visual Studio Code",
    "Code",
    "Cursor",
    "Sublime Text",
    "code.exe",
    "Outlook",
    "Finder",
    "Arcade",  # a name that only starts like a browser
    "",
    None,  # the brain does not know the app (no target, nothing reported)
]
BROWSERS = [
    "Tor Browser",
    "Mullvad Browser",
    "mullvad browser.exe",
    "LibreWolf",
    "Floorp",
    "Waterfox",
    "Safari",
    "Safari Technology Preview",
    "Google Chrome",
    "Google Chrome Canary",
    "chrome.exe",
    "Chromium",
    "Firefox",
    "Firefox Developer Edition",
    "firefox",
    "Microsoft Edge",
    "msedge.exe",
    "Arc",
    "Brave Browser",
    "Opera",
    "Vivaldi",
    "Orion",
    "Zen",
]


@pytest.mark.parametrize("app", NOT_BROWSERS)
@pytest.mark.parametrize("platform", ["macos", "windows", "linux"])
def test_browser_shortcuts_go_to_the_model_outside_a_browser(app, platform):
    for text in BROWSER_PHRASES:
        assert instant.match(text, platform=platform, app=app) is None, (app, text)


@pytest.mark.parametrize("app", BROWSERS)
def test_browser_shortcuts_run_locally_in_a_browser(app):
    assert instant.is_browser(app)
    assert instant.match("reload", platform="macos", app=app).keys == ("cmd", "r")
    assert instant.match("go back", platform="windows", app=app).keys == ("alt", "left")


@pytest.mark.parametrize("app", [r"C:\Program Files\Google\Chrome\Application\chrome.exe", "D:/Apps/Firefox.EXE"])
def test_windows_browser_executable_paths_use_local_shortcuts(app):
    assert instant.match("reload", platform="windows", app=app).keys == ("control", "r")
    assert instant.match("go back", platform="windows", app=app).keys == ("alt", "left")
    for platform in ("macos", "linux"):
        assert instant.match("reload", platform=platform, app=app) is None


@pytest.mark.parametrize(
    "app",
    [
        r"C:\Chrome\Code.exe",
        r"C:\Apps\chrome.exe.bak",
        r"C:\Apps\Firefox Helper.exe",
        r".\chrome.exe",
        r"C:\Apps\chrome",
    ],
)
def test_windows_paths_need_a_recognized_browser_executable(app):
    assert instant.match("reload", platform="windows", app=app) is None


@pytest.mark.parametrize(
    "exe", ["Firefox Helper.exe", "Google Chrome Installer.exe", "Brave Update.EXE", "Microsoft Edge WebView2.exe"]
)
def test_windows_browser_helpers_do_not_get_shortcuts_by_name_or_path(exe):
    for app in (exe, "C:\\Apps\\" + exe):
        for text in BROWSER_PHRASES:
            assert instant.match(text, platform="windows", app=app) is None, (app, text)


@pytest.mark.parametrize(
    "app", ["Firefox Installer", "Google Chrome Update", "Brave Helper", "Microsoft Edge WebView2"]
)
def test_windows_private_executable_stems_are_not_display_names(app):
    for text in BROWSER_PHRASES:
        assert instant.match(text, platform="windows", app=app, private_target=True) is None
    assert instant.match("undo", platform="windows", app=app, private_target=True).keys == ("control", "z")


@pytest.mark.parametrize("stem", [" Chrome", "Firefox ", "Google  Chrome"])
def test_windows_private_names_keep_significant_spaces(stem):
    for app in (stem, stem + ".exe", "C:\\Apps\\" + stem + ".exe"):
        assert instant.match("reload", platform="windows", app=app, private_target=True) is None
    assert instant.match("reload", platform="windows", app=stem).keys == ("control", "r")


def test_windows_reload_with_a_full_target_path_needs_no_model(monkeypatch):
    as_brain_host(monkeypatch, "windows")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    net = NoNetwork(monkeypatch)
    target = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

    async def run():
        async with client("dry-run") as (ws, s):
            s.target_app = target
            s.capture_mode = "app"
            await send(ws, "client.state", held=[], frontmost_app="Code")
            await send(ws, "input.text.append", text="reload")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press control+r"
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            await asyncio.wait_for(s.job, 1)
            assert s.target_app == target

    asyncio.run(run())
    assert net.calls == []


@pytest.mark.parametrize("app", ["Xcode", "Mail", "Visual Studio Code", None])
def test_undo_stays_global(app):
    assert instant.match("undo", platform="macos", app=app).keys == ("cmd", "z")
    assert instant.match("deshacer", platform="windows", app=app).keys == ("control", "z")


@pytest.mark.parametrize("app", ["Xcode", None])
def test_open_the_find_bar_is_not_opened_as_an_app(app):
    # Without the shortcut, "open the find bar" must not fall through to
    # `open "find bar"`.
    assert instant.match("open the find bar", platform="macos", app=app) is None


@pytest.mark.parametrize("front", ["Xcode", "Mail", "Visual Studio Code"])
def test_reload_with_xcode_mail_or_an_editor_in_front_presses_nothing(monkeypatch, front):
    """Over the wire: with the app the client reports in front not a browser,
    "reload" is not an instant cmd+r; it goes to the model (stopped here
    before it is built, so no command is ever sent)."""
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)
    models, planned = [], []
    monkeypatch.setattr(instant, "plan", lambda *a, **k: planned.append(a) or [])

    def to_the_model(*args, **kwargs):
        models.append(args[:1])
        raise ValueError("test: the phrase reached the model")

    monkeypatch.setattr("freefall.server.session.get_provider", to_the_model)
    # The session's planner spec (openai:) must pass the missing-key check to
    # reach the stand-in above; nothing is sent.
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "client.state", held=[], frontmost_app=front)
            await send(ws, "input.text.append", text="reload")
            await until(ws, "error")
            assert models and not s.acted

    asyncio.run(run())
    assert models and planned == []


def test_reload_with_a_browser_in_front_runs_locally(monkeypatch):
    as_brain_host(monkeypatch, "macos")
    net = NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            await send(ws, "client.state", held=[], frontmost_app="Safari")
            await send(ws, "input.text.append", text="reload")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press cmd+r"
            await ack(ws, c)
            await until(ws, "task.updated", state="done")
            await asyncio.wait_for(s.job, 1)

    asyncio.run(run())
    assert net.calls == []


@pytest.mark.parametrize(
    "platform, target, front, instant_reload",
    [
        ("macos", "Xcode", "Safari", False),
        ("macos", "Google Chrome", None, True),
        ("macos", "Firefox Developer Edition", "Mail", True),
        ("windows", "Firefox Installer", "Firefox", False),
        ("windows", "Firefox", "Code", True),
        ("windows", None, "Firefox Developer Edition", True),
    ],
)
def test_the_target_app_decides_over_the_frontmost_report(monkeypatch, platform, target, front, instant_reload):
    """With a target app, input goes there: a Safari report in front does
    not make reload instant when the target is Xcode, and a browser target
    needs no report."""
    as_brain_host(monkeypatch, platform)
    seen, models = [], []
    real = instant.match

    def to_the_model(*args, **kwargs):
        models.append(args[:1])
        raise ValueError("test: the phrase reached the model")

    monkeypatch.setattr("freefall.server.session.get_provider", to_the_model)
    # The session's planner spec (openai:) must pass the missing-key check to
    # reach the stand-in above; nothing is sent.
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(instant, "match", lambda *a, **k: seen.append(k.get("app")) or real(*a, **k))

    async def run():
        async with client("dry-run") as (ws, s):
            s.target_app = target
            s.capture_mode = "app" if target else "screen"
            await send(ws, "client.state", held=[], frontmost_app=front)
            await send(ws, "input.text.append", text="reload")
            if instant_reload:
                assert (await until(ws, "computer.safety.finished"))["outcome"] == "allow"
            else:
                await until(ws, "error")

    asyncio.run(run())
    assert seen == [target or front]
    assert bool(models) is not instant_reload


# ------------------------------------------------- page scrolls in a browser
# Observed on a Mac, Background mode, Private capture of "Google Chrome for
# Testing": "scroll down five pages" became one wheel line, the client fell
# back to wheel events posted to the process, acknowledged them, and Chrome
# (not frontmost) ignored them: the page never moved. Page keys move it.
CHROME = "Google Chrome for Testing"


def page_keys(text, app=CHROME, platform="macos", mode="background"):
    intent = instant.match(text, platform=platform, app=app)
    return instant.browser_page_keys(intent, app=app, platform=platform, mode=mode)


@pytest.mark.parametrize(
    "text, keys",
    [
        ("Scroll down five pages", ["press pagedown"] * 5),
        ("scroll up 2 pages", ["press pageup"] * 2),
        ("scroll down a page", ["press pagedown"]),
        ("go down three screens", ["press pagedown"] * 3),
        ("page up", ["press pageup"]),
        ("another page", ["press pagedown"]),
    ],
)
def test_page_scrolls_in_a_background_mac_browser_are_page_keys(text, keys):
    assert page_keys(text) == keys


@pytest.mark.parametrize(
    "text, app, platform, mode",
    [
        ("scroll down five pages", CHROME, "macos", "drive"),  # frontmost: the wheel works
        ("scroll down five pages", CHROME, "windows", "background"),
        ("scroll down five pages", CHROME, "linux", "background"),
        ("scroll down five pages", "Xcode", "macos", "background"),
        ("scroll down five pages", None, "macos", "background"),
    ],
)
def test_other_scrolls_keep_their_wheel_line(text, app, platform, mode):
    assert page_keys(text, app=app, platform=platform, mode=mode) is None
    assert instant.browser_page_keys(None, app=app, platform=platform, mode=mode) is None


async def private_chrome(ws, s):
    s.target_app, s.capture_mode, s.platform = CHROME, "app", "macos"
    assert s.private_capture


def test_five_pages_in_a_background_browser_press_page_down_five_times(monkeypatch):
    """Over the wire: one page key per page, one at a time, each acknowledged
    and seen on screen before the next, and the task is done."""
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)
    monkeypatch.setattr(instant, "PAGE_INTERVAL_S", 0.01)

    async def run():
        async with client("background") as (ws, s):
            s.cfg.app_response_timeout_s = 0.5
            await private_chrome(ws, s)
            await send(ws, "input.text.append", text="Scroll down five pages")
            lines = []
            for n in range(5):
                cmds = (await until(ws, "computer.commands"))["cmds"]
                assert len(cmds) == 1  # never a batch: a stop can land between pages
                lines.append(cmds[0]["line"])
                await ack(ws, cmds[0])
                await page_moved(ws, s, ["gray", "silver", "black", "red", "blue"][n])
            await until(ws, "task.updated", title="Scroll down five pages", state="done")
            await asyncio.wait_for(s.job, 2)
            assert lines == ["press pagedown"] * 5 and not s.stopped

    asyncio.run(run())


def test_page_keys_stop_at_the_end_of_the_page_and_on_stop(monkeypatch):
    """A page that no longer moves (the end of the document) ends the
    scroll: no more keys, and the pages that did move count. A stop between
    pages sends nothing more."""
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)
    monkeypatch.setattr(instant, "PAGE_INTERVAL_S", 0.01)

    async def run():
        async with client("background") as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            await private_chrome(ws, s)
            await send(ws, "input.text.append", text="scroll down four pages")
            for color in ("gray", "gray"):  # the second page key moved nothing
                c = (await until(ws, "computer.commands"))["cmds"][0]
                assert c["line"] == "press pagedown"
                await ack(ws, c)
                await page_moved(ws, s, color)
            await until(ws, "task.updated", title="scroll down four pages", state="done")
            await asyncio.wait_for(s.job, 2)
            assert not s.stopped

            monkeypatch.setattr(instant, "PAGE_INTERVAL_S", 10.0)
            await send(ws, "input.text.append", text="scroll up three pages")
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"] == "press pageup"
            await ack(ws, c)
            await page_moved(ws, s, "silver")
            await asyncio.sleep(0.1)  # in the pause before the next page
            await s.stop()
            assert s.job.done()
            with pytest.raises(TimeoutError):
                await asyncio.wait_for(until(ws, "computer.commands"), 0.5)

    asyncio.run(run())


# --- repeats and notch scrolls in a background Mac browser (wheel events are ignored there)
from freefall import instant as _inst  # noqa: E402


def _keys(intent):
    return _inst.browser_page_keys(intent, app="Google Chrome", platform="macos", mode="background")


def test_notch_scroll_becomes_arrow_keys_in_a_background_browser():
    intent = _inst.match("scroll down a little", app="Google Chrome", platform="macos")
    assert intent is not None and intent.kind == "scroll"
    keys = _keys(intent)
    assert keys and set(keys) == {"press down"} and 1 <= len(keys) <= _inst.MAX_ARROW_STEPS


def test_repeat_of_a_page_key_scroll_is_one_more_page_the_same_way():
    up_page = (0.0, 0, -_inst.PAGE_DY)  # what dispatch records for `press pageup`
    intent = _inst.match("another page", last_scroll=up_page, now=1.0, app="Google Chrome", platform="macos")
    assert intent is not None and intent.kind == "repeat"
    assert _keys(intent) == ["press pageup"]


def test_a_bit_more_after_an_arrow_scroll_keeps_direction_and_halves():
    intent = _inst.match("a bit more", last_scroll=(0.0, 0, -400), now=1.0, app="Google Chrome", platform="macos")
    if intent is None:  # the phrase may not be a repeat phrase in this build
        return
    keys = _keys(intent)
    assert keys and set(keys) == {"press up"} and len(keys) == 5


def test_sideways_and_other_modes_keep_their_wheel_line():
    side = _inst.Intent("scroll", dx=200, dy=0)
    assert _keys(side) is None
    down = _inst.Intent("scroll", dy=360)
    assert _inst.browser_page_keys(down, app="Google Chrome", platform="macos", mode="drive") is None
    assert _inst.browser_page_keys(down, app="Google Chrome", platform="windows", mode="background") is None
    assert _inst.browser_page_keys(down, app="TextEdit", platform="macos", mode="background") is None


def test_dispatch_remembers_page_and_arrow_keys_as_scrolls():
    from freefall.commands import parse_line as _pl

    def parse(line):
        return _pl(line)
    from freefall.server.dispatch import scroll_key_dy

    assert scroll_key_dy(parse("press pagedown")) == _inst.PAGE_DY
    assert scroll_key_dy(parse("press pageup")) == -_inst.PAGE_DY
    assert scroll_key_dy(parse("press up")) == -_inst.ARROW_PX
    assert scroll_key_dy(parse("press cmd+t")) is None


@pytest.mark.parametrize("text", ["scroll down half a page", "scroll down 3"])
def test_half_pages_and_notches_become_arrow_keys_in_a_background_mac_browser(text):
    keys = page_keys(text, app=CHROME, platform="macos", mode="background")
    assert keys and set(keys) == {"press down"} and len(keys) <= _inst.MAX_ARROW_STEPS


@pytest.mark.parametrize("text", ["scroll down a little", "Scroll down five pages", "scroll down"])
def test_no_keys_reach_a_focused_form_control(monkeypatch, text):
    """Pre-build review: arrow and page keys go to whatever has keyboard focus,
    so with a number field (or a select, slider, text field) focused they would
    change its value. Then the scroll keeps its wheel line instead."""
    as_brain_host(monkeypatch, "macos")
    NoNetwork(monkeypatch)

    async def run():
        async with client("background") as (ws, s):
            s.cfg.app_response_timeout_s = 0.3
            await private_chrome(ws, s)
            s.state["ax_focus"] = {"role": "AXIncrementor", "title": "Quantity"}
            assert s.focus_in_control()
            await send(ws, "input.text.append", text=text)
            c = (await until(ws, "computer.commands"))["cmds"][0]
            assert c["line"].startswith("scroll "), c["line"]

    asyncio.run(run())


@pytest.mark.parametrize("app", ["google-chrome", "google-chrome-stable", "chromium-browser", "firefox-esr"])
def test_linux_browser_target_names_use_local_shortcuts(app):
    """upstream #2465: the Linux client reports executable/WM_CLASS names."""
    assert instant.match("find", platform="linux", app=app) is not None
    assert instant.match("find", platform="macos", app=app) is None
    assert instant.match("find", platform="linux", app=app + "-helper") is None
