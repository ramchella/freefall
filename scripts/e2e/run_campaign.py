"""Run the 300-scenario campaign through the real Freefall app, one case at a time.

    .venv/bin/python scripts/e2e/run_campaign.py --label campaign-final [--groups 1,4] [--ids S001,S076]
        [--route recorded_virtual] [--retry 1] [--first-per-group]

Resumable: a case that already has a first-attempt record under --label is skipped.
Each case: reset the fixture (observer), speak the utterances to Freefall on the chosen
route, apply observer perturbations, wait for the expected effect or the timeout, then
verify independently with the spec's check (DOM readback or native AX/file check).
Freefall performs the task; the observer never does. A failed first attempt stays
recorded; with --retry the case runs again from a fresh reset as attempt 2.
Cases whose `requires` names missing hardware/accounts are recorded as blocked.
"""

from __future__ import annotations

import argparse
import os
import importlib.util
import json
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402
import observer  # noqa: E402
import run_baseline as rb  # noqa: E402

MANIFEST = json.loads((HERE / "manifest.json").read_text())
UNAVAILABLE = {
    "mail_test_accounts", "second_display", "second_display_retina", "retina_display", "bluetooth_output",
    "second_output_device", "second_space", "numbers_app", "electron_test_app", "manual_judgement", "manual_lock",
    "manual_sleep", "physical_unplug", "quota_fixture", "notes_test_folder", "real_microphone_human",
    "display_settings_change",
}
BASE = f"http://127.0.0.1:{observer.HTTP_PORT}/"
APP_ID = "ai.freefall.app.development"


def load_specs() -> dict:
    specs = {}
    for f in sorted((HERE / "groups").glob("g[0-9][0-9].py")):
        spec = importlib.util.spec_from_file_location(f.stem, f)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        specs.update(getattr(mod, "SCENARIOS", {}))
    return specs


def done_ids(label: str) -> set:
    out = set()
    if rb.RESULTS.exists():
        for line in rb.RESULTS.read_text().splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("label") == label and r.get("attempt") == 1 and r.get("case", "").startswith("S"):
                out.add(r["case"])
    return out


# ---------------------------------------------------------------- browser
def page_targets() -> list[dict]:
    return observer.targets()


def reset_browser(url: str) -> None:
    """One tab, at url, loaded (observer setup)."""
    pages = page_targets()
    for t in pages[1:]:
        urllib.request.urlopen(f"http://127.0.0.1:{observer.CDP_PORT}/json/close/{t['id']}", timeout=3).read()
    h.page_eval(f"location.href = {json.dumps(url)}; true", page=pages[0]["url"].split("/")[-1] or None)
    end = time.time() + 20
    while time.time() < end:
        time.sleep(0.4)
        try:
            ok = h.page_eval("document.readyState === 'complete' && location.href", page=url.split("/")[-1].split("?")[0])
            if ok and url.split("#")[0] in ok:
                return
        except Exception:  # noqa: BLE001
            continue


def js(expr: str, page: str):
    """Evaluate a spec's script as written (they are expressions, usually self-invoking functions)."""
    return h.page_eval(expr, page=page)


# ----------------------------------------------------------- app scope
def current_private_app() -> str:
    return subprocess.run(["defaults", "read", APP_ID, "privateApp"], capture_output=True, text=True).stdout.strip()


def set_private_app(name: str) -> None:
    """Switch Freefall's Private capture to another app (setup between cases; relaunches the same binary)."""
    if current_private_app() == name:
        return
    subprocess.run(["osascript", "-e", f'tell application id "{APP_ID}" to quit'], capture_output=True)
    time.sleep(3)
    subprocess.run(["defaults", "write", APP_ID, "privateApp", "-string", name])
    subprocess.run(["open", str(Path.home() / "Applications/Freefall Development.app")])
    time.sleep(9)


# ------------------------------------------------------------------ run one
def run_case(sid: str, spec: dict, route: str, label: str, attempt: int) -> dict:
    man = next(m for m in MANIFEST if m["id"] == sid)
    rec = {"case": sid, "group": man["group"], "title": man["title"], "label": label, "attempt": attempt,
           "build_commit": rb.COMMIT, "harness": rb.HARNESS, "binary_sha256": rb.BIN_SHA[:16],
           "input_path": route, "instruction": spec.get("say"), "expected": man["expected_effect"],
           "coverage": spec.get("coverage"), "started_wall": time.strftime("%Y-%m-%dT%H:%M:%S")}
    req = spec.get("requires") or man.get("requires")
    if req and req in UNAVAILABLE:
        rec.update(result="blocked", blocked_by=req)
        return rec
    page = spec.get("page")
    native = page is None
    t0 = h.now()
    env = dict(os.environ, FF_E2E_T0=f"{t0:.4f}", FREEFALL_E2E_ROUTE=route)
    try:
        ensure_settings(spec.get("app_settings") or {})
        if native:
            app = spec.get("app") or (spec.get("notes") or "").split("needs capture scope change to ")[-1].strip(" .") or None
            if app and "needs capture scope change" in (spec.get("notes") or ""):
                set_private_app(app)
            for cmd in spec.get("setup_sh") or []:
                subprocess.run(cmd, shell=True, capture_output=True, timeout=60, env=env)
            time.sleep(1.5)
            hint = None
        else:
            set_private_app("Google Chrome for Testing")
            url = page if page.startswith("http") else BASE + page
            reset_browser(url)
            hint = url.split("/")[-1].split("?")[0] or None
            h.front_browser()
            if spec.get("setup_js"):
                js(spec["setup_js"], hint)
            for cmd in spec.get("setup_sh") or []:
                subprocess.run(cmd, shell=True, capture_output=True, timeout=60, env=env)
            time.sleep(0.6)
        says = spec.get("say") or []
        gap = spec.get("gap_s", 1.5)
        heard = []
        for i, utt in enumerate(says):
            if i and gap == "after_done":
                wait_terminal(t0, spec.get("timeout_s", 90))
            elif i:
                time.sleep(float(gap))
            heard.append(rb.talk(utt, route))
        speech_end = heard[-1]["speech_end_m"] if heard else h.now()
        for p in spec.get("during") or []:
            threading.Timer(float(p.get("after_s", 0)), perturb, args=(p, hint, env)).start()
        deadline = speech_end + float(spec.get("timeout_s", 60))
        reached = None
        while h.now() < deadline:
            time.sleep(1.0)
            if spec.get("done_js") and not native:
                try:
                    if js(spec["done_js"], hint):
                        reached = h.now()
                        break
                except Exception:  # noqa: BLE001
                    pass
            if spec.get("done_sh"):
                out = subprocess.run(spec["done_sh"], shell=True, capture_output=True, text=True, timeout=30, env=env).stdout
                if '"pass": true' in out or out.strip().lower() in ("true", "1", "done"):
                    reached = h.now()
                    break
            if terminal_after(t0, speech_end):
                reached = reached or h.now()
                break
        time.sleep(4.0)  # settle; stale actions after the terminal state show up here
        rows = h.trace_window(t0 - 0.5, h.now())
        if not native:
            try:
                js(f"window.__ffTrace = Object.assign(window.__ffTrace || {{}}, {json.dumps(trace_facts(rows))}); true", hint)
            except Exception:  # noqa: BLE001
                pass
        verify = spec.get("verify") or ("check_sh" if native else "check_js")
        verdicts = []
        if "check_js" in verify and spec.get("check_js") and not native:
            verdicts.append(js(spec["check_js"], hint) or {"pass": False, "detail": "check_js returned nothing"})
        if "check_sh" in verify and spec.get("check_sh"):
            out = subprocess.run(spec["check_sh"], shell=True, capture_output=True, text=True, timeout=120, env=env).stdout.strip()
            try:
                verdicts.append(json.loads(out.splitlines()[-1]) if out else {"pass": False, "detail": "check_sh printed nothing"})
            except ValueError:
                verdicts.append({"pass": False, "detail": "check_sh output not JSON: " + out[-200:]})
        if not verdicts:
            verdicts = [{"pass": False, "detail": "no verification ran"}]
        verdict = {"pass": all(v.get("pass") for v in verdicts),
                   "detail": " | ".join(str(v.get("detail"))[:300] for v in verdicts),
                   "effect": " | ".join(str(v.get("effect"))[:300] for v in verdicts if v.get("effect"))}
        rec.update(trace_summary(rows, t0, speech_end))
        rec.update(result="pass" if verdict.get("pass") else "fail", detail=verdict.get("detail"),
                   observed=verdict.get("effect"), duration_s=round(h.now() - t0, 1),
                   effect_seen_s=round(reached - speech_end, 2) if reached else None)
    except Exception as exc:  # noqa: BLE001
        rec.update(result="error", error=f"{type(exc).__name__}: {exc}"[:400], duration_s=round(h.now() - t0, 1))
    finally:
        for cmd in spec.get("teardown_sh") or []:
            subprocess.run(cmd, shell=True, capture_output=True, timeout=60, env=env)
    return rec


def trace_facts(rows: list[dict]) -> dict:
    """Trace evidence some checks need (approvals cannot be seen in the page)."""
    st = lambda n: [r for r in rows if r.get("stage") == n]  # noqa: E731
    shown = st("approval.shown_requested") + st("client.approval.received")
    return {"approval_shown": bool(shown), "prompt_count": len(st("approval.shown_requested")),
            "approval_replies": [r.get("approved") for r in st("approval.reply")],
            "dispatched_verbs": [r.get("verb") for r in st("action.dispatch")],
            "says": len(st("say")), "labels": [r.get("label") for r in st("label")][-12:],
            "cancels": [r.get("reason") for r in st("cancel")], "errors": [r.get("code") for r in st("error")]}


def ensure_settings(want: dict) -> None:
    """Freefall settings a scenario assumes (defaults); relaunch the same binary when one changes."""
    changed = False
    for k, v in want.items():
        cur = subprocess.run(["defaults", "read", APP_ID, k], capture_output=True, text=True).stdout.strip()
        val = ("1" if v else "0") if isinstance(v, bool) else str(v)
        if cur != val:
            if isinstance(v, bool):
                subprocess.run(["defaults", "write", APP_ID, k, "-bool", "true" if v else "false"])
            else:
                subprocess.run(["defaults", "write", APP_ID, k, "-string", str(v)])
            changed = True
    if changed:
        subprocess.run(["osascript", "-e", f'tell application id "{APP_ID}" to quit'], capture_output=True)
        time.sleep(3)
        subprocess.run(["open", str(Path.home() / "Applications/Freefall Development.app")])
        time.sleep(9)


def perturb(p: dict, hint, env=None) -> None:
    try:
        if p.get("js"):
            js(p["js"], hint)
        if p.get("sh"):
            subprocess.Popen(p["sh"], shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    except Exception:  # noqa: BLE001
        pass


def brain(t0: float) -> list[dict]:
    return [r for r in h.trace_window(t0, h.now() + 1) if r.get("src") == "brain"]


LIVE_QUIET_S = 6.0


def terminal_after(t0: float, after: float):
    """The task's own end after `after`: task.end (final build) or planner.run_done.
    Not a "Paused" label or an error line: in Drive the talk key itself is a user
    takeover that pauses briefly, and a refused line can be followed by a retry.
    Live answers most requests itself (no planner task): its final reply or tool
    answer followed by LIVE_QUIET_S of no further activity counts as the end."""
    rows = [r for r in brain(t0) if r["m"] > after]
    for r in rows:
        if r.get("stage") in ("task.end", "planner.run_done"):
            return r
    live = [r for r in rows if r.get("stage") in ("live.tool_reply", "transcript.agent.final")]
    active = [r for r in rows if r.get("stage") in ("live.tool_call", "action.dispatch", "transcript.agent.final", "live.tool_reply",
                                                    "speech.generated.first_chunk", "vad")]
    if live and active and h.now() - active[-1]["m"] >= LIVE_QUIET_S:
        return live[-1]
    return None


def wait_terminal(t0: float, timeout: float) -> None:
    end = h.now() + timeout
    start = h.now()
    while h.now() < end and not terminal_after(t0, start):
        time.sleep(0.5)


def trace_summary(rows: list[dict], t0: float, speech_end: float) -> dict:
    b = [r for r in rows if r.get("src") == "brain"]
    a = [r for r in rows if r.get("src") == "app"]
    disp = [r for r in b if r.get("stage") == "action.dispatch"]
    starts = [r for r in a if r.get("stage") == "client.cmd.start"]
    fin = [r for r in a if r.get("stage") == "client.cmd.finish"]
    last_term = max([r["m"] for r in b if r.get("stage") in ("task.end", "planner.run_done", "cancel")] or [0])
    return {
        "sid": next((r.get("sid") for r in b if r.get("sid")), None),
        "turns": [(r.get("turn"), r.get("source")) for r in b if r.get("stage") == "turn.start"],
        "routes": [(r.get("turn"), r.get("route"), r.get("intent") or r.get("provider")) for r in b if r.get("stage") == "route"],
        "dispatch": [(round(r["m"] - t0, 2), r.get("act"), str(r.get("line"))[:80]) for r in disp],
        "client_finish": [(r.get("act"), r.get("ok"), r.get("via"), r.get("error")) for r in fin],
        "approvals": [(round(r["m"] - t0, 2), r.get("stage"), r.get("rule") or r.get("summary"), r.get("approved")) for r in rows
                      if str(r.get("stage", "")).startswith(("approval", "client.approval"))],
        "errors": [(round(r["m"] - t0, 2), r.get("code"), str(r.get("message"))[:160]) for r in b if r.get("stage") == "error"],
        "stuck": [(r.get("waiting_for"), r.get("waited_ms")) for r in b if r.get("stage") == "stuck"],
        "first_action_s": round(starts[0]["m"] - speech_end, 2) if starts and starts[0]["m"] > speech_end else None,
        "late_dispatch_after_terminal": [(round(r["m"] - t0, 2), r.get("act")) for r in disp if last_term and r["m"] > last_term + 0.5],
        "dispatch_count": len(disp),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--groups", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--route", default="recorded_virtual")
    ap.add_argument("--retry", type=int, default=1)
    ap.add_argument("--first-per-group", action="store_true")
    a = ap.parse_args()
    specs = load_specs()
    order = [m["id"] for m in MANIFEST]
    if a.groups:
        gs = {int(g) for g in a.groups.split(",")}
        order = [i for i in order if next(m for m in MANIFEST if m["id"] == i)["group"] in gs]
    if a.ids:
        want = set(a.ids.split(","))
        order = [i for i in order if i in want]
    if a.first_per_group:
        seen, picked = set(), []
        for i in order:
            g = next(m for m in MANIFEST if m["id"] == i)["group"]
            if g not in seen and i in specs:
                seen.add(g)
                picked.append(i)
        order = picked
    done = done_ids(a.label)
    for sid in order:
        if sid in done:
            continue
        spec = specs.get(sid)
        if spec is None:
            h.write_result(rb.RESULTS, {"case": sid, "label": a.label, "attempt": 1, "result": "not_run",
                                        "detail": "no executable spec", "build_commit": rb.COMMIT})
            continue
        rec = run_case(sid, spec, a.route, a.label, 1)
        h.write_result(rb.RESULTS, rec)
        print(json.dumps({k: rec.get(k) for k in ("case", "result", "detail", "duration_s", "first_action_s")}, default=str), flush=True)
        if rec["result"] == "fail" and a.retry:
            rec2 = run_case(sid, spec, a.route, a.label, 2)
            h.write_result(rb.RESULTS, rec2)
            print(json.dumps({k: rec2.get(k) for k in ("case", "attempt", "result", "detail")}, default=str), flush=True)
        time.sleep(1.5)


if __name__ == "__main__":
    main()
