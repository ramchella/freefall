"""A 10-15 minute hands-free Gemini Live session through the real app.

    .venv/bin/python scripts/e2e/run_live_session.py [--label live-session]

Live mode must be on (the mic stays open; no talk key). Each step speaks one
instruction into Freefall's selected input (ZoomAudioDevice loopback), waits for
the expected effect (observer DOM check) up to its timeout, and records: end of
speech -> first client action, -> verified effect, the actions dispatched, any
approval pill (a hands-free break: the observer then approves it as the user
would have to by hand, and the step is marked approval_needed), and Live's
transcripts and tool calls from the trace. Results go to results.jsonl.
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
import observer  # noqa: E402
import run_baseline as rb  # noqa: E402
import run_campaign as rc  # noqa: E402

FB = "feedback.html"
MAIL = "g01-mail.html"


def st(page=FB):
    return h.page_state(page)


def js(expr, page):
    return h.page_eval(expr, page=page)


# (utterance, page, check(state)->bool, timeout_s, setup or None)
STEPS = [
    ("Scroll down.", FB, lambda s: s["scrollY"] > 100, 20, "reset_fb"),
    ("Scroll back up to the top.", FB, lambda s: s["scrollY"] < 5, 20, None),
    ("Click the design feedback box.", FB, lambda s: s["active"] == "design-feedback", 40, None),
    ("Type: The blue layout is easier to read.", FB, lambda s: "blue layout is easier to read" in (s["fields"].get("design-feedback") or "").lower(), 45, None),
    ("Now put ship it in the design notes field.", FB, lambda s: "ship it" in (s["fields"].get("design-notes") or "").lower(), 45, None),
    ("Put Ada Lovelace in the name field.", FB, lambda s: "ada lovelace" in (s["fields"].get("name") or "").lower(), 45, None),
    ("Scroll the changelog down.", FB, lambda s: (s.get("paneY") or 0) > 0, 30, None),
    ("What does the page say at the top? Answer in one short sentence.", FB, None, 25, None),
    ("Scroll down two pages.", FB, lambda s: s["scrollY"] > 900, 30, None),
    ("Go back to the top of the page.", FB, lambda s: s["scrollY"] < 5, 25, None),
    ("Clear the name field.", FB, lambda s: (s["fields"].get("name") or "") == "", 40, None),
    ("Scroll down five pages.", FB, "stop_after", 20, None),
    ("Stop.", FB, "stop_check", 12, None),
    ("Open the email called Q3 budget review.", MAIL, lambda s: js("mail.openThread()", MAIL) == "q3-review", 45, "load_mail"),
    ("Reply and say Thursday works for me.", MAIL, lambda s: "thursday works" in json.dumps(js("JSON.stringify(mail.composers)", MAIL) or "").lower(), 60, None),
    ("Save that as a draft.", MAIL, lambda s: bool(js("mail.drafts().length", MAIL)), 40, None),
    ("Switch to the testing two account.", MAIL, lambda s: js("mail.account", MAIL) == "B", 40, None),
    ("Open the message from Priya about the venue.", MAIL, lambda s: js("mail.openThread()", MAIL) == "venue", 45, None),
    ("Which venue options does she give? Tell me briefly.", MAIL, None, 30, None),
    ("Search the mail for Marco.", MAIL, lambda s: "marco" in (js("document.getElementById('search').value", MAIL) or "").lower(), 40, None),
    ("Switch back to the testing one account.", MAIL, lambda s: js("mail.account", MAIL) == "A", 40, None),
    ("Open the lunch Friday email.", MAIL, lambda s: js("mail.openThread()", MAIL) == "lunch", 45, None),
    ("Thanks, that's all for now.", MAIL, None, 15, None),
]


def setup(kind):
    h.front_browser()
    if kind == "reset_fb":
        rc.reset_browser(f"http://127.0.0.1:{observer.HTTP_PORT}/{FB}")
        h.reset_page(FB)
    elif kind == "load_mail":
        rc.reset_browser(f"http://127.0.0.1:{observer.HTTP_PORT}/{MAIL}")
        time.sleep(0.8)
        js("mail.reset && mail.reset(); true", MAIL)
    time.sleep(1.0)


def pill() -> str | None:
    """An approval waiting: from the trace (the brain asked; Freefall announced it), else the pill's AX label."""
    rows = h.trace_window(h.now() - 20, h.now())
    asked = [r for r in rows if r.get("stage") == "approval.shown_requested"]
    done = {r.get("confirm") for r in rows if r.get("stage") in ("approval.reply", "approval.voice", "approval.answer_late")}
    for r in reversed(asked):
        if r.get("confirm") not in done:
            return f'{r.get("confirm")}|{str(r.get("summary"))[:160]}'  # unique per question
    out = h.ax("dump", h.APP, "30")
    for line in out.splitlines():
        if "Approve " in line and "Cancels in" in line:
            return line.split("|")[3].strip()[:160]
    return None


SANITY = [
    ("Scroll down.", FB, lambda s: s["scrollY"] > 100, 20, "reset_fb"),
    ("Scroll the changelog down.", FB, lambda s: (s.get("paneY") or 0) > 0, 30, None),
    ("Go back to the top of the page.", FB, lambda s: s["scrollY"] < 5, 25, None),
    ("Click the design feedback box.", FB, lambda s: s["active"] == "design-feedback", 40, None),
    ("Type: The blue layout is easier to read.", FB, lambda s: "blue layout is easier to read" in (s["fields"].get("design-feedback") or "").lower(), 45, None),
    ("Scroll down five pages.", FB, "stop_after", 20, None),
    ("Stop.", FB, "stop_check", 12, None),
    ("Open the email called Q3 budget review.", MAIL, lambda s: js("mail.openThread()", MAIL) == "q3-review", 45, "load_mail"),
    ("Switch to the testing two account.", MAIL, lambda s: js("mail.account", MAIL) == "B", 40, None),
    ("Open the message from Priya about the venue.", MAIL, lambda s: js("mail.openThread()", MAIL) == "venue", 45, None),
    ("Which venue options does she give? Tell me briefly.", MAIL, None, 30, None),
    ("Reply to Priya and send it to her saying the garden room works.", MAIL, lambda s: bool(js("mail.sent().length", MAIL)), 90, None),
]
if __import__("os").environ.get("SANITY_ONLY"):
    SANITY = [st for st in SANITY if st[0].startswith(tuple(__import__("os").environ["SANITY_ONLY"].split("|")))]


def approve_by_voice() -> str:
    """Hands-free: wait for Freefall's own spoken line to finish (approval.announced), then say yes."""
    end = h.now() + 20
    while h.now() < end:
        rows = h.trace_window(h.now() - 30, h.now())
        asked = [r for r in rows if r.get("stage") == "approval.shown_requested"]
        if asked and any(r.get("stage") == "approval.announced" and r.get("confirm") == asked[-1].get("confirm") for r in rows):
            break  # the newest question was said out loud in full
        time.sleep(0.3)
    time.sleep(0.6)
    h.play("Yes.", "recorded_virtual")
    return "said yes"


def approve_by_hand() -> str:
    """What the user would otherwise have to click: the pill's Approve button (recorded as a hands-free break)."""
    out = h.ax("dump", h.APP, "40")
    for line in out.splitlines():
        if "AXButton" in line and ("Approve" in line or "Do it" in line):
            parts = [p.strip() for p in line.split("|")]
            fr = parts[-1]
            (x, y), (w, hh) = [tuple(map(int, p.split(sep))) for p, sep in zip(fr.split(" "), (",", "x"))]
            h.ax("click", str(x + w // 2), str(y + hh // 2))
            return "clicked Approve"
    return "no approve button found"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="live-session")
    ap.add_argument("--sanity", action="store_true")
    ap.add_argument("--voice-approve", action="store_true")
    a = ap.parse_args()
    session_t0 = h.now()
    for i, (utt, page, check, timeout, prep) in enumerate(SANITY if a.sanity else STEPS, 1):
        if prep:
            setup(prep)
        before = st(page) if page == FB else None
        info = h.play(utt, "recorded_virtual")  # Live: no talk key, the mic is open
        end = info["speech_end_m"]
        seen, pills, hand = None, [], []
        if check == "stop_after":
            time.sleep(1.6)
            seen = h.now() if st(FB)["scrollY"] > 0 else None
        elif check == "stop_check":
            y0 = st(FB)["scrollY"]
            time.sleep(4.0)
            y1 = st(FB)["scrollY"]
            time.sleep(4.0)
            y2 = st(FB)["scrollY"]
            seen = h.now() if y2 == y1 else None
            pills.append(f"after stop: y {y0}->{y1}->{y2}")
        else:
            deadline = end + timeout
            while h.now() < deadline:
                time.sleep(0.7)
                p = pill()
                if p and p not in pills:
                    pills.append(p)
                    time.sleep(1.0)
                    hand.append(approve_by_voice() if a.voice_approve else approve_by_hand())
                if check is not None:
                    try:
                        if check(st(page)):
                            seen = h.now()
                            break
                    except Exception:  # noqa: BLE001
                        pass
            if check is None:
                time.sleep(2)
        rows = h.trace_window(info["audio_start_m"] - 0.3, h.now())
        starts = [r for r in rows if r.get("stage") == "client.cmd.start" and r["m"] > end - 0.5]
        calls = [(r.get("tool"), r.get("verbs") or r.get("op")) for r in rows if r.get("stage") == "live.tool_call"]
        heard = [r.get("text") for r in rows if r.get("stage") == "transcript.user" and r.get("final")]
        said = [r.get("text") for r in rows if r.get("stage") == "transcript.agent.final"]
        disp = [(r.get("act"), str(r.get("line"))[:60]) for r in rows if r.get("stage") == "action.dispatch"]
        fin = [(r.get("act"), r.get("ok"), r.get("via"), r.get("error")) for r in rows if r.get("stage") == "client.cmd.finish"]
        speech = [(r.get("stage"), r.get("played_ms") or r.get("dropped_ms") or r.get("reason")) for r in rows if str(r.get("stage", "")).startswith("speech.")]
        voice_ok = a.voice_approve and hand and all(x == "said yes" for x in hand)
        result = "pass" if (check is None or seen) and (not hand or voice_ok) else ("approval_needed" if seen and hand else "fail")
        rec = {"case": f"LIVE-{i:02d}", "label": a.label, "attempt": 1, "input_path": "recorded_virtual+gemini_live",
               "build_commit": rb.COMMIT, "binary_sha256": rb.BIN_SHA[:16], "instruction": utt, "result": result,
               "first_action_s": round(starts[0]["m"] - end, 2) if starts else None,
               "effect_s": round(seen - end, 2) if seen else None, "approval_pills": pills, "hands_needed": hand,
               "heard": heard[-2:], "live_said": said[-2:], "tool_calls": calls[:6], "dispatch": disp[:8],
               "client_finish": fin[:8], "speech": speech[:8], "t_session_s": round(end - session_t0, 1)}
        h.write_result(rb.RESULTS, rec)
        print(json.dumps({k: rec[k] for k in ("case", "instruction", "result", "first_action_s", "effect_s", "approval_pills", "heard", "live_said")}, ensure_ascii=False)[:600], flush=True)
        time.sleep(2.5)


if __name__ == "__main__":
    main()
