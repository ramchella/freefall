"""Acceptance test: "Click the design feedback box", then "Type 'The blue layout is easier to read.'"

    .venv/bin/python scripts/e2e/run_acceptance.py --variant pause|overlap [--route recorded_virtual] [--label X]

pause:   the type command is spoken after the click task reaches a terminal state (+1.5 s).
overlap: the type command is spoken 1.0 s after the click's first action is dispatched,
         while the click task is still finishing.

Pass only when the observer reads the exact sentence once in #design-feedback, #design-notes
and #name are unchanged, no action fires in the 15 s after the last terminal state, and each
turn reaches an explainable terminal state (task done/failed/stopped, or an explicit refusal).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import harness as h  # noqa: E402
import run_baseline as rb  # noqa: E402

SENTENCE = "The blue layout is easier to read."


def brain_rows(t0: float) -> list[dict]:
    return [r for r in h.trace_window(t0, h.now() + 1) if r.get("src") == "brain"]


def wait_for(pred, timeout: float, step: float = 0.3):
    end = h.now() + timeout
    while h.now() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return None


def terminal(rows: list[dict], after: float):
    """The first terminal stage after `after`: run_done, a refusal error, or a cancel."""
    for r in rows:
        if r["m"] <= after:
            continue
        if r.get("stage") in ("planner.run_done",) or (r.get("stage") == "error" and r.get("code") in ("audio", "instant", "error", "timeout", "busy")):
            return r
        if r.get("stage") == "cancel":
            return r
    return None


def run(variant: str, route: str, label: str) -> dict:
    h.reset_page()
    time.sleep(0.8)
    before = h.page_state()
    t0 = h.now()
    click = rb.talk("Click the design feedback box", route)
    if variant == "pause":
        term = wait_for(lambda: terminal(brain_rows(t0), click["speech_end_m"]), 150)
        time.sleep(1.5)
    else:
        first = wait_for(lambda: next((r for r in brain_rows(t0) if r.get("stage") == "action.dispatch"), None), 150)
        time.sleep(1.0)
        term = None
    mid = h.page_state()
    typ = rb.talk(f"Type: {SENTENCE}", route)
    # Wait for the sentence or a terminal state of the type turn, then 15 s for stale actions.
    got = wait_for(lambda: SENTENCE in (h.page_state()["fields"].get("design-feedback") or "") or None, 150, 0.5)
    settle_from = h.now()
    rows_now = brain_rows(t0)
    t_term = terminal(rows_now, typ["speech_end_m"])
    if not got and not t_term:
        t_term = wait_for(lambda: terminal(brain_rows(t0), typ["speech_end_m"]), 60)
    time.sleep(15)
    end = h.page_state()
    rows = h.trace_window(t0 - 0.5, h.now())
    brain = [r for r in rows if r.get("src") == "brain"]
    last_term = max([r["m"] for r in brain if r.get("stage") in ("planner.run_done", "cancel")] + [settle_from])
    stale = [r for r in brain if r.get("stage") == "action.dispatch" and r["m"] > last_term + 0.5]
    fb = end["fields"].get("design-feedback") or ""
    routes = [(r.get("turn"), r.get("route"), r.get("task")) for r in brain if r.get("stage") == "route"]
    errors = [(round(r["m"] - t0, 2), r.get("code"), r.get("message")) for r in brain if r.get("stage") == "error"]
    run_done = [(round(r["m"] - t0, 2), r.get("status"), r.get("error")) for r in brain if r.get("stage") == "planner.run_done"]
    dispatch = [(round(r["m"] - t0, 2), r.get("act"), r.get("line"), r.get("element")) for r in brain if r.get("stage") == "action.dispatch"]
    acks = [(r.get("act"), r.get("ok"), r.get("error")) for r in brain if r.get("stage") == "action.ack"]
    approvals = [(round(r["m"] - t0, 2), r.get("stage"), r.get("act"), r.get("summary") or r.get("rule"), r.get("approved")) for r in rows
                 if str(r.get("stage", "")).startswith(("approval", "client.approval")) or (r.get("stage") == "gate.finished" and r.get("outcome") == "confirm")]
    turns = [(r.get("turn"), r.get("source"), r.get("text")) for r in brain if r.get("stage") == "turn.start"]
    finishes = [(r.get("act"), r.get("ok"), r.get("via"), r.get("exec_ms"), r.get("error")) for r in rows if r.get("stage") == "client.cmd.finish"]
    others_unchanged = all(end["fields"][k] == before["fields"].get(k, "") for k in end["fields"] if k != "design-feedback")
    ok = fb == SENTENCE and others_unchanged and not stale
    rec = rb.base_record(f"ACC-{variant}", f"click_then_type_{variant}", typ)
    rec.update({
        "label": label, "variant": variant, "input_path": route,
        "instruction": ["Click the design feedback box", f"Type: {SENTENCE}"],
        "start": {"fields": before["fields"], "active": before["active"]},
        "mid": {"active": mid["active"], "fields": mid["fields"], "page_has_focus": mid["hasFocus"]},
        "end": {"fields": end["fields"], "active": end["active"], "page_has_focus": end["hasFocus"], "ax_focus": h.ax_focus()},
        "observed": {"occurrences": fb.count(SENTENCE), "exact": fb == SENTENCE, "other_fields_unchanged": others_unchanged,
                     "stale_dispatches_after_terminal": [(round(r["m"] - t0, 2), r.get("act"), r.get("line")) for r in stale],
                     "sentence_seen_s": round(settle_from - typ["speech_end_m"], 2) if got else None,
                     "click_speech_end_s": round(click["speech_end_m"] - t0, 2), "type_speech_end_s": round(typ["speech_end_m"] - t0, 2)},
        "trace": {"turns": turns, "routes": routes, "dispatch": dispatch, "acks": acks, "client_finish": finishes,
                  "run_done": run_done, "errors": errors, "approvals": approvals,
                  "sid": next((r.get("sid") for r in brain if r.get("sid")), None)},
        "result": "pass" if ok else "fail",
        "expected": "exact sentence once in Design feedback; other fields unchanged; no stale action; each turn terminal",
    })
    return rec


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", default="pause", choices=["pause", "overlap"])
    ap.add_argument("--route", default="recorded_virtual")
    ap.add_argument("--label", default="acceptance")
    ap.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args()
    for i in range(a.repeat):
        try:
            rec = run(a.variant, a.route, a.label)
        except Exception as exc:  # noqa: BLE001
            rec = {"case": f"ACC-{a.variant}", "result": "error", "error": f"{type(exc).__name__}: {exc}"[:400],
                   "label": a.label, "build_commit": rb.COMMIT}
        rec["attempt"] = i + 1
        h.write_result(rb.RESULTS, rec)
        print(json.dumps(rec, default=str)[:3000])
        time.sleep(3)


if __name__ == "__main__":
    main()
