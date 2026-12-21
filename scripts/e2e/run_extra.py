"""Extra baseline probes through the real app.

  stop_slow:    "Click the name field", "Stop" 5 s later (the planner is still thinking),
                then "Scroll down". Pass: no action of the old task is dispatched after the
                cancel, #name not focused by the old task, and the new scroll runs once.
  stale_window: "Click the name field"; 2 s after speech the observer moves the test
                window 300 px right. Pass: #name focused (DOM), no other field focused or
                changed, no click outside the target window.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402
import run_baseline as rb  # noqa: E402


def move_window(dx: int) -> str:
    out = subprocess.run([h.AX, "move", "Google Chrome for Testing", str(80 + dx), "60"], capture_output=True, text=True).stdout.strip()
    return "" if out == "moved" else out


def stop_slow(route: str, label: str) -> dict:
    h.reset_page(); time.sleep(0.8)
    before = h.page_state()
    t0 = h.now()
    a = rb.talk("Click the name field", route)
    time.sleep(5.0)
    s = rb.talk("Stop", route)
    time.sleep(2.0)
    n = rb.talk("Scroll down", route)
    time.sleep(30)
    end = h.page_state()
    rows = h.trace_window(t0 - 0.5, h.now())
    brain = [r for r in rows if r.get("src") == "brain"]
    cancel = next((r for r in brain if r.get("stage") == "cancel" and r["m"] > s["audio_start_m"]), None)
    dispatch = [(round(r["m"] - t0, 2), r.get("act"), r.get("line")) for r in brain if r.get("stage") == "action.dispatch"]
    late_old = [d for d in dispatch if cancel and d[0] > cancel["m"] - t0 and not str(d[2]).startswith(("press pagedown", "scroll"))]
    scrolls = [d for d in dispatch if str(d[2]).startswith(("press pagedown", "scroll"))]
    rec = rb.base_record("EXTRA-stop-slow", "stop_during_slow_model_then_new", s)
    ok = cancel is not None and not late_old and end["active"] != "name" and len(scrolls) == 1 and end["scrollY"] > 0
    rec.update({"label": label, "input_path": route,
                "instruction": ["Click the name field", "Stop", "Scroll down"],
                "observed": {"cancel_s": round(cancel["m"] - t0, 2) if cancel else None,
                             "stop_speech_end_s": round(s["speech_end_m"] - t0, 2),
                             "late_old_actions": late_old, "new_scrolls": scrolls,
                             "end_active": end["active"], "end_scrollY": end["scrollY"], "fields": end["fields"]},
                "trace": {"dispatch": dispatch,
                          "routes": [(r.get("turn"), r.get("route"), r.get("task")) for r in brain if r.get("stage") == "route"],
                          "cancels": [(round(r["m"] - t0, 2), r.get("initiator"), r.get("reason")) for r in brain if r.get("stage") == "cancel"],
                          "errors": [(round(r["m"] - t0, 2), r.get("code"), r.get("message")) for r in brain if r.get("stage") == "error"]},
                "result": "pass" if ok else "fail",
                "expected": "old task cancelled before acting, no late old action, the new scroll runs once"})
    return rec


def stale_window(route: str, label: str) -> dict:
    move_window(0)
    h.reset_page(); time.sleep(0.8)
    before = h.page_state()
    t0 = h.now()
    a = rb.talk("Click the name field", route)
    time.sleep(2.0)
    err = move_window(300)
    moved_at = h.now()
    st = before
    end_by = h.now() + 120
    while h.now() < end_by:
        time.sleep(0.5)
        st = h.page_state()
        if st["active"] not in ("BODY", None):
            break
    time.sleep(8)
    st = h.page_state()
    rows = h.trace_window(t0 - 0.5, h.now())
    brain = [r for r in rows if r.get("src") == "brain"]
    dispatch = [(round(r["m"] - t0, 2), r.get("act"), r.get("line"), r.get("frame_age_ms"), r.get("target_px")) for r in brain if r.get("stage") == "action.dispatch"]
    fin = [(r.get("act"), r.get("ok"), r.get("via"), r.get("error")) for r in rows if r.get("stage") == "client.cmd.finish"]
    move_window(0)
    rec = rb.base_record("EXTRA-stale-window", "window_moved_after_capture", a)
    others = all(v == "" for v in st["fields"].values())
    ok = st["active"] == "name" and others
    rec.update({"label": label, "input_path": route, "instruction": "Click the name field",
                "observed": {"moved_at_s": round(moved_at - t0, 2), "move_error": err, "end_active": st["active"],
                             "fields_untouched": others, "screenXY": st.get("screenXY")},
                "trace": {"dispatch": dispatch, "client_finish": fin,
                          "errors": [(round(r["m"] - t0, 2), r.get("code"), r.get("message")) for r in brain if r.get("stage") == "error"]},
                "result": "pass" if ok else "fail",
                "expected": "the name field focused despite the window moving after capture; nothing else touched"})
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=["stop_slow", "stale_window"])
    ap.add_argument("--route", default="recorded_virtual")
    ap.add_argument("--label", default="baseline-drive")
    a = ap.parse_args()
    try:
        rec = {"stop_slow": stop_slow, "stale_window": stale_window}[a.case](a.route, a.label)
    except Exception as exc:  # noqa: BLE001
        rec = {"case": f"EXTRA-{a.case}", "result": "error", "error": f"{type(exc).__name__}: {exc}"[:400], "label": a.label}
    h.write_result(rb.RESULTS, rec)
    print(json.dumps(rec, default=str)[:2500])


if __name__ == "__main__":
    main()
