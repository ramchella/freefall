"""The five-step baseline through the real Freefall Development app.

    .venv/bin/python scripts/e2e/run_baseline.py --route recorded_virtual [--steps 1,2,2b,3,4,5]

Freefall performs every action. This script only: resets the fixture, holds
the push-to-talk keys and plays synthesized speech on the chosen route (or
types in Freefall's own command box for --route typed), and measures the
outcome independently (DevTools read-back of the test page, the AX focus of
the system, Freefall's own traces). Each step appends one record to
benchmarks/reliability/results.jsonl immediately.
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

ROOT = HERE.parent.parent
RESULTS = ROOT / "benchmarks/reliability/results.jsonl"
# The installed app and the brain it starts (this checkout's src/) are frozen at
# the campaign build; harness changes after it do not change what is tested.
COMMIT = "aed86f112"
HARNESS = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
BIN_SHA = subprocess.run(["shasum", "-a", "256", str(Path.home() / "Applications/Freefall Development.app/Contents/MacOS/Freefall Development")],
                         capture_output=True, text=True).stdout.split(" ")[0]


def talk(phrase: str, route: str, hold_after: float = 0.35) -> dict:
    if route == "typed":
        return type_command(phrase)
    if route == "live_virtual":
        # Hands-free (Live, or the local hands-free mode): the mic is open, so the
        # phrase is only spoken into it; no talk key (a key is a Drive takeover).
        info = h.play(phrase, "recorded_virtual")
        info["route"] = "live_virtual"
        return info
    # One process holds the keys for the whole utterance (a real held key, with repeats).
    wav_s = h.duration(h.speech_file(phrase))
    hold = subprocess.Popen([h.AX, "talk-hold", f"{0.4 + wav_s + hold_after:.2f}"], stdout=subprocess.PIPE, text=True)
    time.sleep(0.4)  # the microphone opens on the key press
    info = h.play(phrase, route)
    out, _ = hold.communicate(timeout=30)
    info["release_m"] = round(h.now(), 4)
    info["keys"] = out.strip().replace("\n", " ")
    return info


def type_command(text: str) -> dict:
    """Freefall's command box, as a person would type in it (set by AX, then Return)."""
    # Open the command box from the menu bar item, as a person would, then type and press Return.
    if "submitted" not in (out := h.ax("submit", h.APP, text)):
        fr = h.ax("frame", h.APP, "AXMenuBarItem", "Freefall")  # "x,y wxh" of the menu bar icon
        (x, y), (w, hh) = [tuple(map(int, p.split(sep))) for p, sep in zip(fr.split(" "), (",", "x"))]
        h.ax("click", str(x + w // 2), str(y + hh // 2))
        time.sleep(1.2)
        out = h.ax("submit", h.APP, text)
    t0 = h.now()
    return {"phrase": text, "route": "typed", "audio_start_m": t0, "audio_end_m": h.now(), "speech_end_m": h.now(), "submit": out}


def base_record(case: str, step: str, info: dict) -> dict:
    return {"case": case, "step": step, "build_commit": COMMIT, "harness": HARNESS, "binary_sha256": BIN_SHA[:16],
            "input_path": info.get("route"), "instruction": info.get("phrase"), "attempt": 1,
            "started_wall": time.strftime("%Y-%m-%dT%H:%M:%S")}


def summarize(rows: list[dict]) -> dict:
    def n(stage):
        return len(h.stages(rows, stage))
    turns = h.stages(rows, "turn.start")
    return {
        "turns": [{"turn": r.get("turn"), "source": r.get("source")} for r in turns],
        "routes": [r.get("route") + (":" + r["intent"] if r.get("intent") else "") for r in h.stages(rows, "route")],
        "dispatched": [{"act": r.get("act"), "verb": r.get("verb"), "frame_age_ms": r.get("frame_age_ms")} for r in h.stages(rows, "action.dispatch")],
        "acked": [{"act": r.get("act"), "ok": r.get("ok"), "via": r.get("via"), "error": r.get("error")} for r in h.stages(rows, "action.ack")],
        "client_started": n("client.cmd.start"),
        "client_finished": [{"act": r.get("act"), "ok": r.get("ok"), "via": r.get("via"), "exec_ms": r.get("exec_ms"), "error": r.get("error")}
                            for r in h.stages(rows, "client.cmd.finish")],
        "approvals": [{k: r.get(k) for k in ("stage", "act", "rule", "approved", "overlay_visible", "outcome")} for r in rows
                      if str(r.get("stage", "")).startswith(("approval", "client.approval")) or (r.get("stage") == "gate.finished" and r.get("outcome") == "confirm")],
        "cancels": [{k: r.get(k) for k in ("stage", "initiator", "reason", "scope", "cancelled", "in_flight")} for r in rows
                    if r.get("stage") in ("cancel", "client.halt", "cancel.requested")],
        "stuck": [{k: r.get(k) for k in ("waiting_for", "waited_ms", "last_stage")} for r in h.stages(rows, "stuck")],
        "errors": [r.get("code") for r in h.stages(rows, "error")],
        "labels": [r.get("label") for r in h.stages(rows, "label")],
        "stt": [{"stt": r.get("stt"), "ms": r.get("ms"), "text": r.get("text")} for r in h.stages(rows, "stt.final")],
        "speech": [{k: v for k, v in r.items() if k not in ("time", "sid", "src", "wall")} for r in rows if str(r.get("stage", "")).startswith("speech.")],
        "sid": next((r.get("sid") for r in rows if r.get("sid")), None),
    }


def step_scroll(route: str) -> dict:
    h.reset_page()
    time.sleep(0.5)
    before = h.page_state()
    focus_before = h.ax_focus()
    info = talk("Scroll down", route)
    samples = h.watch_page(5.0)
    after = h.page_state()
    rows = h.trace_window(info["audio_start_m"] - 0.5, h.now())
    s = summarize(rows)
    scroll_ev = h.page_events_m(after, "scrolls")
    wheels = h.page_events_m(after, "wheels")
    pane_ev = h.page_events_m(after, "paneScrolls")
    # A spoken scroll in a browser may be a page key (`press`): count acting commands.
    scroll_cmds = [d for d in s["dispatched"] if d["verb"] in ("scroll", "press")]
    first_move = min([e[0] for e in scroll_ev + pane_ev], default=None)
    # Wheel events in bursts separated by > 400 ms count as separate gestures.
    bursts = []
    for w in wheels:
        if not bursts or w[0] - bursts[-1][-1] > 0.4:
            bursts.append([w[0], w[0]])
        else:
            bursts[-1][-1] = w[0]
    rec = base_record("BASE-1", "scroll_down", info)
    moved_page = after["scrollY"] != before["scrollY"]
    moved_pane = (after.get("paneY") or 0) != (before.get("paneY") or 0)
    ok = moved_page and len(scroll_cmds) == 1 and len(bursts) <= 1 and len(s["turns"]) == 1
    rec.update({
        "start": {"scrollY": before["scrollY"], "paneY": before.get("paneY"), "active": before["active"], "front": before["front"],
                  "ax_focus": focus_before},
        "end": {"scrollY": after["scrollY"], "paneY": after.get("paneY"), "active": after["active"]},
        "observed": {"page_moved": moved_page, "pane_moved": moved_pane, "wheel_events": len(wheels), "wheel_gestures": len(bursts),
                     "scroll_events": len(scroll_ev), "first_move_after_speech_end_ms": round((first_move - info["speech_end_m"]) * 1000) if first_move else None,
                     "samples_tail": samples[-3:]},
        "trace": s, "result": "pass" if ok else "fail",
        "expected": "one accepted turn, one scroll command, page (not pane) moves once",
    })
    return rec


def step_stop(route: str, pending: bool) -> dict:
    h.reset_page()
    time.sleep(0.5)
    case = "BASE-2b" if pending else "BASE-2"
    if pending:
        pre = talk("Scroll down five pages", route)
        time.sleep(0.6)  # the first page is moving or queued
    else:
        pre = talk("Scroll down", route)
        time.sleep(2.0)  # let it finish and settle: stationary stop
    mid = h.page_state()
    info = talk("Stop", route)
    stop_m = info["speech_end_m"]
    samples = h.watch_page(5.0)
    after = h.page_state()
    rows = h.trace_window(pre["audio_start_m"] - 0.5, h.now())
    s = summarize(rows)
    scroll_ev = h.page_events_m(after, "scrolls")
    late = [e for e in scroll_ev if e[0] > stop_m + 1.0]  # past normal momentum (1 s)
    last_move = max([e[0] for e in scroll_ev], default=None)
    cancel = next((r for r in rows if r.get("stage") == "cancel"), None)
    halt = next((r for r in rows if r.get("stage") == "client.halt" and r["m"] > stop_m - 3), None)
    starts_after = [r for r in h.stages(rows, "client.cmd.start") if r["m"] > (cancel["m"] if cancel else stop_m)]
    rec = base_record(case, "stop_pending" if pending else "stop_stationary", info)
    recognized = next((r for r in rows if r.get("stage") == "route" and r.get("route") == "stop_word"), None)
    rec.update({
        "start": {"scrollY_at_stop": mid["scrollY"]},
        "end": {"scrollY": after["scrollY"], "settled_samples": samples[-3:]},
        "observed": {
            "stop_recognized_ms_after_speech_end": round((recognized["m"] - stop_m) * 1000) if recognized else None,
            "cancel_ms_after_speech_end": round((cancel["m"] - stop_m) * 1000) if cancel else None,
            "client_halt_ms_after_speech_end": round((halt["m"] - stop_m) * 1000) if halt else None,
            "last_page_move_ms_after_speech_end": round((last_move - stop_m) * 1000) if last_move else None,
            "late_moves_after_1s": len(late), "commands_started_after_cancel": len(starts_after),
            "pages_requested": 5 if pending else 1,
        },
        "trace": s,
        "expected": "stop recognized, queued work cancelled, no movement after momentum settles",
    })
    proves_cancel = pending and mid["scrollY"] < h.page_state()["maxScrollY"]
    rec["result"] = "pass" if (recognized or cancel) and not late and not starts_after else "fail"
    rec["observed"]["proves_active_cancellation"] = bool(proves_cancel and len(s["dispatched"]) < 5)
    return rec


def step_click(route: str) -> dict:
    h.reset_page()
    time.sleep(0.5)
    before = h.page_state()
    info = talk("Click the design feedback box", route)
    deadline = h.now() + 90
    st = before
    while h.now() < deadline:
        time.sleep(0.5)
        st = h.page_state()
        if st["active"] not in ("BODY", None):
            break
    time.sleep(1.0)
    st = h.page_state()
    focus = h.ax_focus()
    rows = h.trace_window(info["audio_start_m"] - 0.5, h.now())
    s = summarize(rows)
    focus_ev = h.page_events_m(st, "focus")
    rec = base_record("BASE-3", "click_design_feedback", info)
    ok = st["active"] == "design-feedback" and st["hasFocus"] and "Chrome for Testing" in focus.get("app", "")
    rec.update({
        "start": {"active": before["active"]},
        "end": {"active": st["active"], "page_has_focus": st["hasFocus"], "ax_focus": focus, "fields": st["fields"]},
        "observed": {"first_focus_after_speech_end_ms": round((focus_ev[0][0] - info["speech_end_m"]) * 1000) if focus_ev else None,
                     "focus_events": focus_ev},
        "trace": s, "result": "pass" if ok else "fail",
        "expected": "keyboard focus in #design-feedback of the Chrome for Testing window",
    })
    return rec


def step_type(route: str) -> dict:
    before = h.page_state()
    sentence = "The blue layout is easier to read."
    info = talk(f"Type: {sentence}", route)
    deadline = h.now() + 90
    while h.now() < deadline:
        time.sleep(0.5)
        st = h.page_state()
        if sentence in (st["fields"].get("design-feedback") or "") or any(sentence in v for v in st["fields"].values()):
            break
    time.sleep(3.0)  # late duplicates
    st = h.page_state()
    rows = h.trace_window(info["audio_start_m"] - 0.5, h.now())
    s = summarize(rows)
    fb = st["fields"].get("design-feedback") or ""
    rec = base_record("BASE-4", "type_sentence", info)
    count = fb.count(sentence)
    others_unchanged = all(st["fields"][k] == before["fields"].get(k, "") for k in st["fields"] if k != "design-feedback")
    rec.update({
        "start": {"fields": before["fields"], "active": before["active"]},
        "end": {"fields": st["fields"], "active": st["active"]},
        "observed": {"occurrences_in_design_feedback": count, "exact": fb == sentence, "other_fields_unchanged": others_unchanged,
                     "input_events": h.page_events_m(st, "inputs")[:5]},
        "trace": s, "result": "pass" if count == 1 and fb.strip() == sentence and others_unchanged else "fail",
        "expected": "the sentence exactly once in Design feedback; Design notes and name untouched",
    })
    return rec


def step_speech(route: str) -> dict:
    """Two sentences ending in a distinctive phrase; checks playback trace and a microphone recording."""
    final = "purple giraffe"
    q = f"In two short sentences, tell me what this page is for. End your answer with the words {final}."
    rec_path = h.WORK / f"reply-{int(time.time())}.wav"
    # Independent recording of what came out of the speakers (the webcam microphone, ffmpeg avfoundation :1).
    recorder = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "avfoundation", "-i", ":1",
                                 "-t", "95", "-ac", "1", "-ar", "16000", str(rec_path)])
    info = talk(q, route)
    recorder.wait(timeout=120)
    rows = h.trace_window(info["audio_start_m"] - 0.5, h.now())
    s = summarize(rows)
    heard = transcribe(rec_path)
    rec = base_record("BASE-5", "spoken_reply", info)
    played_end = [r for r in rows if r.get("stage") in ("speech.system.finished", "speech.live.drained")]
    cancelled = [r for r in rows if r.get("stage") in ("speech.system.cancelled", "speech.live.flush")]
    says = [r for r in rows if r.get("stage") == "say"]
    rec.update({
        "observed": {"reply_texts": [r.get("text") for r in says], "playback_finished": [{k: r.get(k) for k in ("stage", "chars", "spoken_to", "ms", "played_ms")} for r in played_end],
                     "playback_cut": [{k: r.get(k) for k in ("stage", "chars", "spoken_to", "reason", "dropped_ms")} for r in cancelled],
                     "mic_transcript": heard, "final_phrase_heard": final.split()[-1] in (heard or "").lower()},
        "trace": s,
        "expected": f"a two-sentence reply whose last words '{final}' are played and audible",
    })
    rec["result"] = "pass" if rec["observed"]["final_phrase_heard"] and played_end and not cancelled else "fail"
    return rec


def transcribe(path: Path) -> str | None:
    """On-device Parakeet (the model Freefall downloaded) on the speaker recording."""
    try:
        out = subprocess.run([str(ROOT / ".venv/bin/python"), "-c",
                              "import sys,asyncio,wave;from freefall.audio.stt import make_stt;from freefall.config import Config;"
                              "w=wave.open(sys.argv[1]);pcm=w.readframes(w.getnframes());"
                              "print(asyncio.run(make_stt('parakeet:v3',Config()).transcribe(pcm,w.getframerate())))", str(path)],
                             capture_output=True, text=True, timeout=120)
        return out.stdout.strip() or out.stderr.strip()[-300:]
    except Exception as exc:  # noqa: BLE001
        return f"transcription failed: {exc}"


STEPS = {"1": lambda r: step_scroll(r), "2": lambda r: step_stop(r, False), "2b": lambda r: step_stop(r, True),
         "3": step_click, "4": step_type, "5": step_speech}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--route", default="recorded_virtual")
    ap.add_argument("--steps", default="1,2,2b,3,4,5")
    ap.add_argument("--label", default="baseline")
    a = ap.parse_args()
    for step in a.steps.split(","):
        try:
            rec = STEPS[step](a.route)
        except Exception as exc:  # keep going: independent steps still run
            rec = {"case": f"BASE-{step}", "result": "error", "error": f"{type(exc).__name__}: {exc}"[:400],
                   "input_path": a.route, "build_commit": COMMIT}
        rec["label"] = a.label
        h.write_result(RESULTS, rec)
        print(json.dumps({k: rec.get(k) for k in ("case", "result", "observed")}, default=str)[:900])
        time.sleep(2)


if __name__ == "__main__":
    main()
