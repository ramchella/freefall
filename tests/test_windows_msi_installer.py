"""What a Windows user sees after installing the MSI (public #920, #925).

The v0.2.0 MSI had no setup screens and no Start menu entry: it copied files
to Program Files and added bin\\ to PATH, so to a new user it looked like
nothing happened. The installer now shows the license, its progress and a
last page that names the install folder; a Start menu entry starts the brain
and asks for tasks through a cmd launcher (no new program); and Apps and
features lists Freefall. The CI and release msi jobs install the built MSI,
check all of that and remove it (check-msi.ps1). These tests read the files;
the MSI is built and installed on Windows in CI.
"""

import io
import json
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "clients/windows/packaging"
WXS_TEXT = (PKG / "Freefall.wxs").read_text(encoding="utf-8")
SCRIPT = (PKG / "build-msi.ps1").read_text(encoding="utf-8")
START = (PKG / "freefall.cmd").read_text(encoding="utf-8")
CHECK = (PKG / "check-msi.ps1").read_text(encoding="utf-8")
WORKFLOWS = {
    name: (ROOT / ".github/workflows" / name).read_text(encoding="utf-8") for name in ("ci.yml", "release.yml")
}
W = "{http://wixtoolset.org/schemas/v4/wxs}"
UI = "{http://wixtoolset.org/schemas/v4/wxs/ui}"


def wxs() -> ET.Element:
    return ET.fromstring(WXS_TEXT)


def test_the_package_keeps_its_identity():
    pkg = wxs().find(f"{W}Package")
    # The same upgrade code, so a new MSI upgrades the v0.2.0 one in place.
    assert pkg.get("UpgradeCode") == "8CE23E8A-4ACA-422D-93C7-FC73103F1D20"
    assert pkg.get("Scope") == "perMachine" and pkg.get("Name") == pkg.get("Manufacturer") == "Freefall"
    assert pkg.find(f"{W}MajorUpgrade") is not None


def test_a_start_menu_entry_runs_the_launcher():
    pkg = wxs().find(f"{W}Package")
    menu = [d for d in pkg.findall(f"{W}StandardDirectory") if d.get("Id") == "ProgramMenuFolder"]
    assert len(menu) == 1
    (comp,) = menu[0].findall(f"{W}Component")
    (link,) = comp.findall(f"{W}Shortcut")
    assert link.get("Name") == "Freefall" and link.get("Target") == "[INSTALLFOLDER]freefall.cmd"
    assert link.get("WorkingDirectory") == "INSTALLFOLDER"
    key = comp.find(f"{W}RegistryValue")
    assert key.get("KeyPath") == "yes" and key.get("Root") == "HKCU"  # ICE43
    feature = pkg.find(f"{W}Feature")
    assert comp.get("Id") in {r.get("Id") for r in feature.findall(f"{W}ComponentRef")}


def test_the_installer_has_pages_and_says_where_freefall_went():
    pkg = wxs().find(f"{W}Package")
    assert pkg.find(f"{UI}WixUI").get("Id") == "WixUI_Minimal"
    rtf = [v for v in pkg.findall(f"{W}WixVariable") if v.get("Id") == "WixUILicenseRtf"]
    assert rtf and rtf[0].get("Value") == "$(var.LicenseRtf)"
    (last,) = [p for p in pkg.findall(f"{W}SetProperty") if p.get("Id") == "WIXUI_EXITDIALOGOPTIONALTEXT"]
    # Set at run time in the UI sequence, so [INSTALLFOLDER] is the real folder.
    assert last.get("Sequence") == "ui" and last.get("After") == "CostFinalize"
    assert "[INSTALLFOLDER]" in last.get("Value") and "Start menu" in last.get("Value")
    assert len(last.get("Value")) <= 120, "the last page has room for about three short lines"


def test_apps_and_features_lists_it_with_links_and_no_modify():
    pkg = wxs().find(f"{W}Package")
    props = {p.get("Id"): p.get("Value") for p in pkg.findall(f"{W}Property")}
    assert props["ARPURLINFOABOUT"].startswith("https://github.com/")
    assert props["ARPHELPLINK"].startswith("https://github.com/")
    # No Modify button: WixUI_Minimal sets ARPNOMODIFY=1 (and so must not be
    # set here, see below); check-msi.ps1 sees the result on Windows.
    assert pkg.find(f"{UI}WixUI").get("Id") == "WixUI_Minimal"
    assert "ARPNOMODIFY" in WIXUI_MINIMAL_502["Property"]


# What <ui:WixUI Id="WixUI_Minimal"/> links in from the WiX 5.0.2 UI extension
# (wixtoolset/wix tag v5.0.2, src/ext/UI/wixlib: WixUI_Minimal.wxs, Common.wxs,
# Common_Platform.wxi for x64, and the dialogs they reference). A symbol defined
# both there and in Freefall.wxs fails the link: public msi job on 3008523,
# "WIX0091: Duplicate Property with identifier ARPNOMODIFY". Taken from the
# sources by following UIRef, DialogRef, Publish and Show references; update it
# when build-msi.ps1 moves to another WiX version.
WIXUI_MINIMAL_VERSION = "5.0.2"
WIXUI_MINIMAL_502 = {
    "Property": {
        "ARPNOMODIFY",
        "BURNMSIMODIFY",
        "BURNMSIREPAIR",
        "BURNMSIUNINSTALL",
        "DefaultUIFont",
        "ErrorDialog",
        "WixUIRMOption",
    },
    "Dialog": {
        "CancelDlg",
        "ErrorDlg",
        "ExitDialog",
        "FatalError",
        "FilesInUse",
        "MaintenanceTypeDlg",
        "MaintenanceWelcomeDlg",
        "MsiRMFilesInUse",
        "OutOfDiskDlg",
        "OutOfRbDiskDlg",
        "PrepareDlg",
        "ProgressDlg",
        "ResumeDlg",
        "UserExit",
        "VerifyReadyDlg",
        "WaitForCostingDlg",
        "WelcomeDlg",
        "WelcomeEulaDlg",
    },
    "TextStyle": {"WixUI_Font_Bigger", "WixUI_Font_Normal", "WixUI_Font_Title"},
    "Binary": {
        "WixUI_Bmp_Banner",
        "WixUI_Bmp_Dialog",
        "WixUI_Bmp_New",
        "WixUI_Bmp_Up",
        "WixUI_Ico_Exclam",
        "WixUI_Ico_Info",
        "WixUiCa_X64",
    },
    "CustomAction": {"WixUIPrintEula_X64"},
    "UI": {"WixUI_Common", "WixUI_Minimal", "WixUI_Minimal_X64"},
}


def test_freefall_wxs_defines_nothing_wixui_minimal_defines():
    assert f'[string] $WixVersion = "{WIXUI_MINIMAL_VERSION}"' in SCRIPT, "re-read the UI wixlib for the new WiX"
    ours = {kind: set() for kind in WIXUI_MINIMAL_502}
    for el in wxs().iter():
        kind = el.tag.removeprefix(W)
        if kind in ours and el.get("Id"):
            ours[kind].add(el.get("Id").split()[-1])
    # SetProperty is a custom action named Set<Id>; the property it sets is not defined.
    clashes = {kind: ours[kind] & WIXUI_MINIMAL_502[kind] for kind in ours}
    assert not any(clashes.values()), clashes
    assert ours["Property"] == {"ARPURLINFOABOUT", "ARPHELPLINK"}, "the check sees our properties"


def test_the_build_pins_the_ui_extension_and_passes_the_license():
    assert '$UiExt = "WixToolset.UI.wixext/$WixVersion"' in SCRIPT
    assert "& $Wix extension add $UiExt" in SCRIPT and "-ext $UiExt" in SCRIPT
    assert '-d "LicenseRtf=$LicenseRtf"' in SCRIPT
    assert "{\\rtf1\\ansi" in SCRIPT and ".Replace('{', '\\{').Replace('}', '\\}')" in SCRIPT


def test_no_new_program_ships_for_the_start_menu():
    # The only program the build copies in is the client; cmd.exe runs the launchers.
    # The one client Cargo reported (the build refuses anything but exactly
    # one), not a fixed clients\target\release path that ignores
    # CARGO_TARGET_DIR (upstream #455). Every copy is listed, so no other file
    # can be added unseen.
    copied = re.findall(r"Copy-Item -LiteralPath (.+?) -Destination (.+)", SCRIPT)
    assert copied == [
        ("$Client[0]", '(Join-Path $Stage "bin")'),
        ('(Join-Path $Root "LICENSE")', '(Join-Path $Stage "LICENSE.txt")'),
    ]
    assert SCRIPT.count("Copy-Item") == 2
    assert 'if ($Client.Count -ne 1) { throw "cargo did not report exactly one freefall-windows executable" }' in SCRIPT
    assert "--message-format=json-render-diagnostics" in SCRIPT
    assert 'foreach ($Launcher in @("freefall.cmd", "freefall-brain.cmd", "bin\\freefall-brain.cmd"))' in SCRIPT
    assert '($Text -replace "`r?`n", "`r`n")' in SCRIPT, "launchers are written with CRLF"


def test_freefall_brain_cmd_works_by_name_from_path():
    """Public #1105: in a new CMD window, `freefall-brain.cmd` was "not
    recognized". The installer puts only bin\\ on PATH, and the brain launcher
    sits one folder up. bin\\freefall-brain.cmd runs it, and the install check
    finds both commands on the new PATH and starts the brain by name."""
    envs = [e for e in wxs().iter(f"{W}Environment") if e.get("Name") == "PATH"]
    assert [e.get("Value") for e in envs] == ["[INSTALLFOLDER]bin"], "PATH gets bin\\ and nothing else"
    # The machine PATH, taken away on uninstall (public #1131).
    assert envs[0].get("System") == "yes" and envs[0].get("Permanent") == "no"
    shim = (PKG / "bin" / "freefall-brain.cmd").read_text(encoding="utf-8")
    assert shim.isascii()
    code = [ln.strip() for ln in shim.splitlines() if ln.strip() and not ln.strip().lower().startswith("rem")]
    # The real launcher, one folder up, with every argument (--port and the like).
    assert code[0] == "@echo off" and '"%HERE%..\\freefall-brain.cmd" %*' in code and 'set "HERE=%~dp0"' in code
    brain = (PKG / "freefall-brain.cmd").read_text(encoding="utf-8")
    assert '"%~dp0brain\\python\\python.exe" -I -B -m' in brain, (
        "resolves from its own folder, wherever it is called from"
    )
    for needle in (
        '"bin\\freefall-brain.cmd"',
        '[Environment]::GetEnvironmentVariable("Path", "Machine")',
        "& where.exe $Name",
        '@("freefall-brain.cmd", "freefall-windows.exe")',
        'cmd.exe /d /c "freefall-brain.cmd --help"',
        "$env:Path = $OldPath",
        # Public #1131: bin\ is on the machine PATH and gone after uninstall;
        # by name, from a folder with no launcher, the installed copy answers.
        "machine PATH is missing $BinDir",
        "machine PATH still has $BinDir after uninstall",
        "Push-Location -LiteralPath $env:TEMP",
        "Pop-Location",
        "$Want = Join-Path $BinDir $Name",
    ):
        assert needle in CHECK, needle


def test_the_launcher_starts_the_brain_once_and_runs_tasks_in_dry_run():
    assert START.isascii()
    lines = [ln.strip() for ln in START.splitlines() if not ln.strip().lower().startswith(("rem", "echo"))]
    body = "\n".join(lines)
    # Start the brain only when no brain answers the connection check. The
    # check runs on fake backends: no input hooks, no screen frame, and no
    # sharing notice the user would never see (output goes to nul). Only exit
    # 0 is ready and only 1 starts a brain; any other code, negative ones
    # included, stops (see the cmd.exe run below).
    assert '"%CLIENT%" --fake >nul 2>&1\nset "CODE=%errorlevel%"\nif "%CODE%"=="0" goto ready' in body
    assert 'if not "%CODE%"=="1" goto client_failed' in body
    assert "if not errorlevel 1 goto ready" not in body, "a negative code is not ready"
    assert '"%CLIENT%" --fake >nul 2>&1 && goto ready' in body
    # Public #1826: Windows refusing to load the unsigned client (1073751882)
    # is named, at the first check and while waiting for the brain.
    assert 'if "%CODE%"=="1073751882" goto policy_block' in body
    assert "if errorlevel 1073751882 if not errorlevel 1073751883 goto policy_block" in body
    for phrase in ("Smart App Control", "no per app override", "CodeIntegrity", "event 3077"):
        assert phrase in START, phrase
    probes = re.findall(r'"%CLIENT%"[^\n]*>nul', body)
    assert len(probes) == 2 and all("--fake" in p for p in probes), probes
    # Says plainly, before anything, that the Windows preview does not act yet.
    notice = START.index("It does not click or type yet.")
    assert notice < START.index('"%CLIENT%"') and "plans each task and shows what it would do" in START
    assert 'start "Freefall brain" /min "%HERE%freefall-brain.cmd" --only-named-hosted' in body
    # The bundled Python asks for the tasks, not set /p (1023 characters per
    # line, public #1292) and cmd quoting (trailing backslashes, public #1061).
    assert 'set "PYTHON=%HERE%brain\\python\\python.exe"' in body
    assert '"%PYTHON%" -I -B -X utf8 -m freefall.windows_launcher "%CLIENT%"' in body
    assert "set /p" not in body.lower() and "--text" not in body
    assert "--mode" not in body, "the Start menu entry runs in the client's default mode, dry-run"


_FAKE_CLIENT = r"""@echo off
setlocal
set /a n=0
if exist "%~dp0count.txt" set /p n=<"%~dp0count.txt"
set /a n+=1
>"%~dp0count.txt" echo %n%
set "c="
if exist "%~dp0code%n%.txt" set /p c=<"%~dp0code%n%.txt"
if not defined c set /p c=<"%~dp0default.txt"
exit /b %c%
"""


@pytest.mark.skipif(sys.platform != "win32", reason="runs the launcher in cmd.exe")
def test_the_launcher_stops_when_the_client_fails_and_never_says_ready(tmp_path):
    """A missing client, exit 2 or a negative code (Windows could not load or
    stopped it) used to start the brain and print ready, or wait out every
    probe; a missing brain file did too. The launcher runs in cmd.exe from a
    folder with spaces, parentheses and &, with a .cmd stand-in for the client
    (called with call) that exits with the codes given, and the brain start
    and task prompt replaced, so nothing waits, opens or listens."""
    script = START.replace(r"bin\freefall-windows.exe", r"bin\freefall-windows.cmd")
    script = script.replace('"%CLIENT%" --fake', 'call "%CLIENT%" --fake')
    script = script.replace('start "Freefall brain" /min "%HERE%', 'call "%HERE%')
    prompt = '"%PYTHON%" -I -B -X utf8 -m freefall.windows_launcher "%CLIENT%"'
    assert prompt in script
    script = script.replace(prompt, "echo TASK-PROMPT& exit /b 0")
    # The owner token comes from the bundled Python; the stand-in prints a fixed one.
    token_call = 'call "%MISSING%" -I -B -c "import secrets; print(secrets.token_hex(32))"'
    assert token_call in script
    script = script.replace(token_call, "echo 0000000000000000000000000000000000000000000000000000000000000000")
    assert script.count('call "%CLIENT%" --fake') == 2 and "TASK-PROMPT" in script and 'start "' not in script

    def run(codes, default=0, *, client=True, brain=True, python=True, env=None):
        here = tmp_path / f"case {len(list(tmp_path.iterdir()))}" / "Free fall (x86) & co"
        (here / "bin").mkdir(parents=True)
        (here / "freefall.cmd").write_text(script, encoding="ascii")
        if client:
            (here / "bin/freefall-windows.cmd").write_text(_FAKE_CLIENT, encoding="ascii")
        for i, code in enumerate(codes, 1):
            (here / f"bin/code{i}.txt").write_text(f"{code}\n", encoding="ascii")
        (here / "bin/default.txt").write_text(f"{default}\n", encoding="ascii")
        if brain:
            # The brain records the owner token it was started with.
            brain_cmd = '@echo off\n>"%~dp0started.txt" echo %FREEFALL_OWNER_TOKEN% %FREEFALL_OWNER_BRAIN%\n'
            (here / "freefall-brain.cmd").write_text(brain_cmd, encoding="ascii")
        if python:
            (here / "brain/python").mkdir(parents=True)
            (here / "brain/python/python.exe").write_bytes(b"MZ")
        # stdin from nul: timeout and pause return at once.
        done = subprocess.run(
            ["cmd.exe", "/d", "/c", "call", str(here / "freefall.cmd")],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=120,
            env=None if env is None else {**os.environ, **env},
        )
        count = here / "bin/count.txt"
        probes = int(count.read_text().strip()) if count.exists() else 0
        started = here / "started.txt"
        if started.exists():
            assert started.read_text().split() == ["0" * 64, "ws://127.0.0.1:8765/v1/session"]
        return done.returncode, done.stdout, probes, started.exists()

    def stopped(result, *named):
        code, out, _, started = result
        assert code == 1 and "Freefall is ready" not in out and "TASK-PROMPT" not in out and not started, out
        for text in named:
            assert text in out, (text, out)

    client = "Free fall (x86) & co\\bin\\freefall-windows.cmd"
    stopped(run([], client=False), "client is missing", client)
    stopped(run([2]), "code 2:", client)
    stopped(run([-1073741515]), "code -1073741515:", client)
    # Public #1826: a policy block is named, first check or while waiting;
    # its neighbours stay generic failures.
    blocked = 1073751882
    stopped(run([blocked]), f"code {blocked}:", client, "Smart App Control", "event 3077")
    code, out, probes, _ = run([1, blocked])
    assert code == 1 and probes == 2 and "Smart App Control" in out and "Freefall is ready" not in out, out
    for other in (blocked - 1, blocked + 1):
        result = run([other])
        stopped(result, f"code {other}:", client)
        assert "Smart App Control" not in result[1], result[1]
    # Another Freefall's brain answers and serves only its own Freefall (exit 3):
    # say so at once instead of starting a brain that cannot get the port.
    stopped(run([3]), "Freefall is already running", '"Freefall brain" window')
    # An ERRORLEVEL variable in the environment must not stand in for the code.
    stopped(run([2], env={"ERRORLEVEL": "0"}), "code 2:", client)
    # A token left in the environment is cleared: only the fresh one reaches the brain.
    code, _, _, started = run([1, 0], env={"FREEFALL_OWNER_TOKEN": "stale" * 8})
    assert code == 0 and started
    stopped(run([1], brain=False), "Free fall (x86) & co\\freefall-brain.cmd")
    stopped(run([1], python=False), "Free fall (x86) & co\\brain\\python\\python.exe")
    # A brain that answers is reused without its own launcher, but the
    # bundled Python asks for the tasks: without it, stop before ready.
    stopped(run([0], brain=False, python=False), "Free fall (x86) & co\\brain\\python\\python.exe")
    code, out, probes, started = run([0], brain=False)
    assert code == 0 and "Freefall is ready" in out and "TASK-PROMPT" in out and probes == 1 and not started
    # Unchanged: one that starts is waited for, through a crash on a retry;
    # 61 probes then stop.
    code, out, probes, started = run([1, -1073741819])
    assert code == 0 and "Freefall is ready" in out and probes == 3 and started
    code, out, probes, started = run([], default=1)
    assert code == 1 and "within a minute" in out and "Freefall is ready" not in out and probes == 61 and started


def _windows_argv(cmdline: str) -> list[str]:
    """How CommandLineToArgvW and Rust's std::env::args on Windows split a
    command line (the rules since 2008): 2n backslashes and a quote are n
    backslashes and a quote that opens or closes; 2n+1 are n and a literal
    quote; "" inside quotes is a literal quote; other backslashes are
    literal; spaces and tabs outside quotes separate arguments."""
    args: list[str] = []
    arg, quoted, have, i = [], False, False, 0
    while i < len(cmdline):
        c = cmdline[i]
        if c == "\\":
            n = len(cmdline[i:]) - len(cmdline[i:].lstrip("\\"))
            i += n
            if i < len(cmdline) and cmdline[i] == '"':
                arg.append("\\" * (n // 2))
                if n % 2:
                    arg.append('"')
                    i += 1
            else:
                arg.append("\\" * n)
            have = True
            continue
        if c == '"':
            if quoted and cmdline[i + 1 : i + 2] == '"':
                arg.append('"')
                i += 1
            else:
                quoted = not quoted
            have = True
        elif c in " \t" and not quoted:
            if have:
                args.append("".join(arg))
            arg, have = [], False
        else:
            arg.append(c)
            have = True
        i += 1
    if have:
        args.append("".join(arg))
    return args


CLIENT_EXE = r"C:\Program Files\Freefall\bin\freefall-windows.exe"
# What users typed in public #1061 and #1292, and other text cmd.exe changes.
TYPED = [
    "open C:\\",
    "open C:\\Windows\\Temp\\",
    'open "C:\\Windows\\Temp\\"',
    "open C:\\a\\\\",
    "\\",
    '"',
    '""',
    "a\tb\\",
    " \ta\tb\\",
    ";hello",
    "set a=1 & echo b | findstr ^c <in >out",
    "a&b|c<d>e^f(g)h%PATH%!TEMP!=1*2?3\\",
    "caf\u00e9 \u4e2d\u6587 \U0001f600",
    "A" * 1023,
    "B" * 1024,
    "C" * 1120,
    "D" * 4096,
]


def test_the_old_cmd_quoting_is_what_mangled_the_tasks():
    """The model above reproduces what #1061 saw on Windows 11 through
    `"!CLIENT!" --text "!TASK!"` (quotes dropped first), so the round trip
    below checks the real rules."""

    def old(typed: str) -> str:
        return _windows_argv(f'"{CLIENT_EXE}" --text "{typed.replace(chr(34), "")}"')[2]

    assert old("open C:\\") == 'open C:"'
    assert old("open C:\\Windows\\Temp\\") == 'open C:\\Windows\\Temp"'
    assert old('open "C:\\Windows\\Temp\\"') == 'open C:\\Windows\\Temp"'
    assert old("open C:\\a\\\\") == "open C:\\a\\"


def test_each_typed_task_reaches_the_client_whole_and_as_typed():
    """Public #1061, #1292: the Start menu entry's task prompt runs one client
    per line, with the line as one argument. subprocess builds the Windows
    command line with list2cmdline; the client splits it as above."""
    from freefall import windows_launcher

    for typed in TYPED:
        argv = windows_launcher.client_argv(CLIENT_EXE, typed)
        assert argv == [CLIENT_EXE, "--seconds", "180", "--text", typed], "no --mode: dry-run"
        assert _windows_argv(subprocess.list2cmdline(argv)) == argv, typed[:40]

    seen: list[list[str]] = []
    blank = ["", "   ", "\t", " \t ", "\r"]
    stdin = io.StringIO("\r\n".join([*blank, *TYPED, *blank, "NEXT"]) + "\r\n")
    stdout, stderr = io.StringIO(), io.StringIO()
    code = windows_launcher.prompt_loop(
        CLIENT_EXE, stdin=stdin, stdout=stdout, stderr=stderr, run=lambda argv: seen.append(argv) or 0
    )
    assert code == 0 and stderr.getvalue() == ""
    assert seen == [[CLIENT_EXE, "--seconds", "180", "--text", t] for t in [*TYPED, "NEXT"]]
    # One prompt per line read, and one at the end of input.
    assert stdout.getvalue().count(windows_launcher.PROMPT) == 2 * len(blank) + len(TYPED) + 2


def test_the_task_prompt_survives_a_failed_start_and_stops_on_ctrl_c():
    from freefall import windows_launcher

    tried: list[str] = []

    def run(argv: list[str]) -> int:
        tried.append(argv[-1])
        if len(tried) == 1:
            raise OSError("The filename or extension is too long")
        return 2

    stderr = io.StringIO()
    code = windows_launcher.prompt_loop(
        CLIENT_EXE, stdin=io.StringIO("too long\nNEXT\n"), stdout=io.StringIO(), stderr=stderr, run=run
    )
    assert code == 0 and tried == ["too long", "NEXT"]
    assert "could not run the task: The filename or extension is too long" in stderr.getvalue()

    class CtrlC(io.StringIO):
        def readline(self, size: int = -1) -> str:
            raise KeyboardInterrupt

    assert windows_launcher.prompt_loop(CLIENT_EXE, stdin=CtrlC(), stdout=io.StringIO()) == 130

    def interrupted(argv: list[str]) -> int:
        raise KeyboardInterrupt

    code = windows_launcher.prompt_loop(CLIENT_EXE, stdin=io.StringIO("x\ny\n"), stdout=io.StringIO(), run=interrupted)
    assert code == 130
    assert windows_launcher.main([]) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows command line round trip")
def test_each_typed_task_survives_a_real_windows_command_line(tmp_path):
    from freefall import windows_launcher

    out = tmp_path / "argv.json"
    rec = tmp_path / "rec.py"
    rec.write_text(
        "import json, pathlib, sys\npathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]), encoding='utf-8')\n",
        encoding="utf-8",
    )
    for typed in TYPED:
        out.unlink(missing_ok=True)
        argv = [sys.executable, "-I", "-B", "-X", "utf8", str(rec), str(out)]
        argv += windows_launcher.client_argv("x", typed)[1:]
        assert windows_launcher.run_client(argv, inherit_stdin=False) == 0
        assert json.loads(out.read_text(encoding="utf-8")) == ["--seconds", "180", "--text", typed], typed[:40]


def _run_in_conpty(cmdline: str, inputs: list[str], cwd: str, env: dict[str, str]) -> int:
    import ctypes
    import ctypes.wintypes as w
    import threading
    import time

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class COORD(ctypes.Structure):
        _fields_ = [("X", w.SHORT), ("Y", w.SHORT)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cb", w.DWORD),
            ("lpReserved", w.LPWSTR),
            ("lpDesktop", w.LPWSTR),
            ("lpTitle", w.LPWSTR),
            ("dwX", w.DWORD),
            ("dwY", w.DWORD),
            ("dwXSize", w.DWORD),
            ("dwYSize", w.DWORD),
            ("dwXCountChars", w.DWORD),
            ("dwYCountChars", w.DWORD),
            ("dwFillAttribute", w.DWORD),
            ("dwFlags", w.DWORD),
            ("wShowWindow", w.WORD),
            ("cbReserved2", w.WORD),
            ("lpReserved2", ctypes.POINTER(w.BYTE)),
            ("hStdInput", w.HANDLE),
            ("hStdOutput", w.HANDLE),
            ("hStdError", w.HANDLE),
            ("lpAttributeList", ctypes.c_void_p),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", w.HANDLE),
            ("hThread", w.HANDLE),
            ("dwProcessId", w.DWORD),
            ("dwThreadId", w.DWORD),
        ]

    kernel32.CreatePipe.argtypes = [ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), ctypes.c_void_p, w.DWORD]
    kernel32.CreatePseudoConsole.argtypes = [COORD, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
    kernel32.CreatePseudoConsole.restype = ctypes.c_long
    kernel32.ClosePseudoConsole.argtypes = [w.HANDLE]
    kernel32.InitializeProcThreadAttributeList.argtypes = [
        ctypes.c_void_p,
        w.DWORD,
        w.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    kernel32.UpdateProcThreadAttribute.argtypes = [
        ctypes.c_void_p,
        w.DWORD,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    kernel32.CreateProcessW.argtypes = [
        w.LPCWSTR,
        w.LPWSTR,
        ctypes.c_void_p,
        ctypes.c_void_p,
        w.BOOL,
        w.DWORD,
        ctypes.c_void_p,
        w.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(PROCESS_INFORMATION),
    ]
    kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    kernel32.CloseHandle.argtypes = [w.HANDLE]
    kernel32.WriteFile.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    kernel32.ReadFile.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]

    in_r, in_w = w.HANDLE(), w.HANDLE()
    out_r, out_w = w.HANDLE(), w.HANDLE()
    assert kernel32.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0)
    assert kernel32.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0)
    hpc = w.HANDLE()
    assert kernel32.CreatePseudoConsole(COORD(120, 30), in_r, out_w, 0, ctypes.byref(hpc)) == 0
    kernel32.CloseHandle(in_r)
    kernel32.CloseHandle(out_w)

    size = ctypes.c_size_t(0)
    kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attr_buf = ctypes.create_string_buffer(size.value)
    assert kernel32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(size))
    assert kernel32.UpdateProcThreadAttribute(attr_buf, 0, 0x00020016, hpc, ctypes.sizeof(w.HANDLE), None, None)

    env_block = "\0".join(f"{k}={v}" for k, v in env.items()) + "\0\0"
    env_buf = ctypes.create_unicode_buffer(env_block)

    si = STARTUPINFOEXW()
    si.cb = ctypes.sizeof(STARTUPINFOEXW)
    si.dwFlags = 0x00000100  # STARTF_USESTDHANDLES: attach ConPTY instead of parent pipes
    si.lpAttributeList = ctypes.addressof(attr_buf)
    pi = PROCESS_INFORMATION()
    cmd_buf = ctypes.create_unicode_buffer(cmdline)
    ok = kernel32.CreateProcessW(
        None,
        cmd_buf,
        None,
        None,
        False,
        0x00080000 | 0x00000400,  # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        ctypes.addressof(env_buf),
        cwd,
        ctypes.byref(si),
        ctypes.byref(pi),
    )
    assert ok, f"CreateProcessW failed: {ctypes.get_last_error()}"

    ansi = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
    cond = threading.Condition()
    seen_text = [""]

    def drain() -> None:
        buf = ctypes.create_string_buffer(4096)
        read = w.DWORD()
        while kernel32.ReadFile(out_r, buf, 4096, ctypes.byref(read), None) and read.value > 0:
            chunk = buf.raw[: read.value].decode("utf-8", errors="replace")
            with cond:
                seen_text[0] += chunk
                cond.notify_all()

    t = threading.Thread(target=drain, daemon=True)
    t.start()

    def wait_for_prompts(count: int, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        with cond:
            while ansi.sub("", seen_text[0]).count("What should Freefall do?") < count:
                remaining = deadline - time.monotonic()
                assert remaining > 0, f"timed out waiting for prompt #{count}; output={seen_text[0][-300:]!r}"
                cond.wait(remaining)

    try:
        for idx, line in enumerate(inputs, 1):
            wait_for_prompts(idx)
            data = (line + "\r").encode("utf-8")
            for i in range(0, len(data), 256):
                chunk = data[i : i + 256]
                written = w.DWORD()
                kernel32.WriteFile(in_w, chunk, len(chunk), ctypes.byref(written), None)
                time.sleep(0.002)
        assert kernel32.WaitForSingleObject(pi.hProcess, 15000) == 0
        exit_code = w.DWORD()
        assert kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(exit_code))
        return int(exit_code.value)
    finally:
        kernel32.ClosePseudoConsole(hpc)
        kernel32.CloseHandle(in_w)
        kernel32.CloseHandle(out_r)
        kernel32.DeleteProcThreadAttributeList(attr_buf)
        kernel32.CloseHandle(pi.hThread)
        kernel32.CloseHandle(pi.hProcess)
        t.join(timeout=2.0)


@pytest.mark.skipif(sys.platform != "win32", reason="cmd.exe and ConPTY are Windows-only")
def test_freefall_cmd_reads_long_console_lines_without_splitting(tmp_path):
    """Public #1292: under a real Windows console (GetConsoleMode succeeds),
    freefall.cmd passes 1023-, 1024-, 1120-, and 2500-character lines each as
    one complete `--text` task instead of splitting at 1023 characters."""
    install = tmp_path / "Program Files" / "Freefall"
    (install / "bin").mkdir(parents=True)
    out_file = tmp_path / "calls.jsonl"
    rec = tmp_path / "record.py"
    rec.write_text(
        "import ctypes, json, os, pathlib, sys\n"
        "k32 = ctypes.windll.kernel32\n"
        "mode = ctypes.c_uint()\n"
        "is_con = bool(k32.GetConsoleMode(k32.GetStdHandle(-10), ctypes.byref(mode)))\n"
        "with pathlib.Path(os.environ['FREEFALL_TEST_OUT']).open('a', encoding='utf-8') as f:\n"
        "    f.write(json.dumps({'argv': sys.argv[1:], 'is_con': is_con}) + '\\n')\n",
        encoding="utf-8",
    )
    stub = install / "bin" / "stub.cmd"
    stub.write_bytes(
        (
            "@echo off\r\n"
            "setlocal DisableDelayedExpansion\r\n"
            'if "%~1"=="--fake" exit /b 0\r\n'
            '"%FREEFALL_TEST_PY%" -I -B -X utf8 "%FREEFALL_TEST_REC%" %*\r\n'
        ).encode("ascii")
    )
    # Stage freefall.cmd with CRLF like build-msi.ps1; only swap the client
    # binary and bundled python path for the test harness.
    patched = (
        START.replace(r"bin\freefall-windows.exe", r"bin\stub.cmd")
        .replace('"%CLIENT%" --fake', 'call "%CLIENT%" --fake')
        .replace(r'set "PYTHON=%HERE%brain\python\python.exe"', f'set "PYTHON={sys.executable}"')
    )
    launcher = install / "freefall.cmd"
    launcher.write_bytes(patched.replace("\r\n", "\n").replace("\n", "\r\n").encode("ascii"))

    env = os.environ.copy()
    env["FREEFALL_TEST_PY"] = sys.executable
    env["FREEFALL_TEST_REC"] = str(rec)
    env["FREEFALL_TEST_OUT"] = str(out_file)

    # 1. Real console (ConPTY, GetConsoleMode succeeds): 1023/1024/1120/2500 + blanks + NEXT + Ctrl+Z EOF.
    rc = _run_in_conpty(
        f'cmd.exe /d /c "{launcher}"',
        [
            "",
            "   ",
            " \t ",
            "A" * 1023,
            "B" * 1024,
            "C" * 1120,
            "D" * 2500,
            r"open C:\Windows\Temp" + "\\",
            "a\tb\\",
            "NEXT",
            "\x1a",
        ],
        str(install),
        env,
    )
    assert rc == 0
    rows = [json.loads(ln) for ln in out_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert rows and all(r["is_con"] for r in rows), "must run with a real Windows console handle"
    assert [r["argv"] for r in rows] == [
        ["--seconds", "180", "--text", "A" * 1023],
        ["--seconds", "180", "--text", "B" * 1024],
        ["--seconds", "180", "--text", "C" * 1120],
        ["--seconds", "180", "--text", "D" * 2500],
        ["--seconds", "180", "--text", r"open C:\Windows\Temp" + "\\"],
        ["--seconds", "180", "--text", "a\tb\\"],
        ["--seconds", "180", "--text", "NEXT"],
    ]

    # 2. Redirected CRLF stdin through real cmd.exe (including 45 consecutive blank lines).
    out_file.unlink(missing_ok=True)
    inp_file = tmp_path / "in.txt"
    redirected = ["", "   ", "\t", " \t "] * 12 + ["B" * 1024, "C" * 1120, ";hello", "NEXT"]
    inp_file.write_bytes(("\r\n".join(redirected) + "\r\n").encode("utf-8"))
    with inp_file.open("rb") as fh:
        res = subprocess.run(
            ["cmd.exe", "/d", "/c", str(launcher)], stdin=fh, capture_output=True, text=True, env=env, timeout=15
        )
    assert res.returncode == 0 and res.stderr == "", (res.returncode, res.stderr)
    redir_rows = [json.loads(ln) for ln in out_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert [r["argv"] for r in redir_rows] == [
        ["--seconds", "180", "--text", "B" * 1024],
        ["--seconds", "180", "--text", "C" * 1120],
        ["--seconds", "180", "--text", ";hello"],
        ["--seconds", "180", "--text", "NEXT"],
    ]


def test_start_menu_tasks_wait_longer_than_the_brain_lets_a_task_run():
    """Upstream #1386: the client gives up after 30 s by default while the
    brain lets a task run for max_seconds, so a Start menu task must end on
    the brain's limit, with its message, not on the client's shorter one."""
    from freefall import windows_launcher
    from freefall.config import Config

    argv = windows_launcher.client_argv(CLIENT_EXE, "x")
    assert argv[1] == "--seconds" and argv[3:] == ["--text", "x"]
    assert int(argv[2]) > Config().max_seconds


def test_ci_and_release_install_check_and_remove_the_msi():
    for name, text in WORKFLOWS.items():
        job = re.search(r"(?ms)^  msi:\n(.*?)(?=^  [\w-]+:\n|\Z)", text).group(1)
        assert job.index("build-msi.ps1") < job.index("check-msi.ps1"), name
    for needle in (
        'DisplayName -ceq "Freefall"',
        "Start Menu\\Programs\\Freefall.lnk",
        'Join-Path $InstallDir "freefall.cmd"',
        "/qn",
        "/l*v",
        "-notin @(0, 3010, 1641)",
        "still lists Freefall after uninstall",
        "is still there after uninstall",
        "import freefall.cli, pywintypes, win32api, win32con, win32job, mcp.os.win32.utilities",
    ):
        assert needle in CHECK, needle


def test_only_what_the_brain_runs_is_shipped():
    for name in ('"setuptools"', '"_distutils_hack"', '"distutils-precedence.pth"', '"pythonwin"', '"win32comext"'):
        assert name in SCRIPT, name
    assert '$Win32Keep = @("win32api.pyd", "win32job.pyd", "_win32sysloader.pyd")' in SCRIPT
    # The build proves the pruned pywin32 still loads what mcp imports.
    assert "import pywintypes, win32api, win32con, win32job, mcp.os.win32.utilities" in SCRIPT
    prune = SCRIPT.index("$Win32Keep")
    assert prune < SCRIPT.index("import pywintypes, win32api") and prune < SCRIPT.index("-m compileall")


def test_mcp_needs_no_more_of_pywin32_than_is_kept():
    import mcp

    utilities = Path(mcp.__file__).parent / "os" / "win32" / "utilities.py"
    imported = set(re.findall(r"^\s*import (\w+)", utilities.read_text(encoding="utf-8"), re.M))
    pywin32 = {m for m in imported if m.startswith(("win32", "pywin", "pythoncom"))}
    assert pywin32 == {"pywintypes", "win32api", "win32con", "win32job"}


def test_the_lock_tool_reads_and_writes_utf8():
    # The Windows build runs check-lock and check-report, where the default
    # encoding is the ANSI code page.
    tool = (ROOT / "scripts/dmg_brain.py").read_text(encoding="utf-8")
    calls = re.findall(r"\.(?:read|write)_text\((.*)", tool)
    assert len(calls) >= 8
    for call in calls:
        assert 'encoding="utf-8"' in call, call
