#!/usr/bin/env python3
"""Redacted trace of one Freefall session, after a bad session.

    .venv/bin/python scripts/freefall_trace.py                 # the latest session
    .venv/bin/python scripts/freefall_trace.py --list          # recent sessions
    .venv/bin/python scripts/freefall_trace.py --session s_ab12 -o trace.jsonl
    .venv/bin/python scripts/freefall_trace.py --summary-only

Merges the brain's flight recorder (~/Library/Logs/Freefall/trace/*.jsonl,
written when diagnostics are on) with the Mac app's voice trace
(~/Library/Logs/Freefall Development/voice.jsonl or .../Freefall/voice.jsonl)
for the same session id, ordered on the shared monotonic clock `m`. Every
free-text field is reduced to its length and a short hash, and key-like
strings are masked, so the output can be shared. --keep-text keeps text that
was already written in a synthetic-text test session.

The summary at the end lists each turn: how it arrived, what was heard,
how it was routed or why it was refused, which actions were dispatched,
acknowledged and how they ended, approvals, cancellations, stuck snapshots
and speech scheduled versus played. Then each task: the turn that started it,
its actions and model requests, and its terminal state (task.end: status,
reason, who stopped it). Actions are listed under the turn of the task that
owns them, never the newest turn.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

HOME = Path.home()
BRAIN_DIR = HOME / "Library/Logs/Freefall/trace"
CLIENT_LOGS = [HOME / "Library/Logs/Freefall Development/voice.jsonl", HOME / "Library/Logs/Freefall/voice.jsonl"]
TEXT_KEYS = {
    "text", "recognized", "summary", "line", "lines", "message", "rule", "target", "query", "prose", "error_text", "detail",
}
# Free text only on some stages (a cancel's reason is a fixed word; a task's is not).
STAGE_TEXT_KEYS = {"task.end": {"reason"}}
KEYISH = re.compile(r"(sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}|ya29\.[0-9A-Za-z_-]+|Bearer\s+\S+)")


def red(v):
    if isinstance(v, str):
        v = KEYISH.sub("[key]", v)
        return {"chars": len(v), "h": hashlib.sha256(v.encode()).hexdigest()[:8]}
    if isinstance(v, list):
        return [red(x) for x in v]
    return v


def scrub(rec: dict, keep_text: bool) -> dict:
    out = {}
    text_keys = TEXT_KEYS | STAGE_TEXT_KEYS.get(rec.get("stage"), set())
    for k, v in rec.items():
        if k in text_keys and not keep_text:
            out[k] = red(v) if not (isinstance(v, dict) and "h" in v) else v
        elif isinstance(v, str):
            out[k] = KEYISH.sub("[key]", v)
        else:
            out[k] = v
    return out


def read_jsonl(path: Path):
    if not path.exists():
        return
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        if line:
            try:
                yield json.loads(line)
            except ValueError:
                continue


def sessions() -> list[tuple[str, Path]]:
    files = sorted(BRAIN_DIR.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    out = []
    for f in files:
        first = next(read_jsonl(f), None)
        if first:
            out.append((first.get("sid", "?"), f))
    return out


def client_records(rotated: bool = True):
    for base in CLIENT_LOGS:
        paths = [base.with_suffix(".jsonl.1"), base.parent / (base.name + ".1"), base] if rotated else [base]
        for p in paths:
            for r in read_jsonl(p):
                r.setdefault("source", "app")
                yield r


def merge(sid: str, brain_file: Path, keep_text: bool) -> list[dict]:
    # A brain record's own `source` (turn.start: typed, push_to_talk...;
    # stt.final: early, full, on_device) moves to `from`.
    brain = [dict({k: v for k, v in r.items() if k != "source"}, source="brain",
                  **({"from": r["source"]} if "source" in r else {})) for r in read_jsonl(brain_file)]
    if not brain:
        return []
    lo, hi = brain[0]["m"] - 2, brain[-1]["m"] + 5
    client = []
    for r in client_records():
        try:
            m = float(r.get("m", "nan"))
        except (TypeError, ValueError):
            continue
        if r.get("sid") == sid or (r.get("sid") is None and lo <= m <= hi):
            r["m"] = m
            r["stage"] = r.pop("event", r.get("stage"))
            client.append(r)
    rows = sorted(brain + client, key=lambda r: r["m"])
    t0 = rows[0]["m"]
    for r in rows:
        r["t_ms"] = round((r["m"] - t0) * 1000)
    return [scrub(r, keep_text) for r in rows]


def summary(rows: list[dict]) -> str:
    turns: dict[str, dict] = defaultdict(lambda: defaultdict(list))
    tasks: dict = defaultdict(lambda: defaultdict(list))
    order = []
    task_order = []
    act_turn = {}
    for r in rows:
        turn = r.get("turn")
        act = r.get("act")
        if act and turn:
            act_turn.setdefault(act, turn)
        turn = turn or act_turn.get(act) or "-"
        if turn not in turns:
            order.append(turn)
        t = turns[turn]
        st = r.get("stage", "")
        task = r.get("task") if r.get("source") == "brain" and st != "task" and not st.startswith("client.") else None
        if task is not None:
            if task not in tasks:
                task_order.append(task)
            k = tasks[task]
            k["turn"] = k.get("turn") or turn
            if st == "task.start":
                k["start"] = [r["t_ms"], r.get("kind"), turn]
            elif st == "task.end":
                k["end"] = (f"{r.get('status')} after {r.get('ms')} ms, turns={r.get('turns')} "
                            f"commands={r.get('commands')}"
                            + (f" stopped_by={r['stopped_by']}" if r.get("stopped_by") else "")
                            + (f" reason={r['reason']}" if r.get("reason") else ""))
            elif st == "action.dispatch":
                k["actions"].append(f"{act}:{r.get('verb')}@{r['t_ms']}ms")
            elif st == "action.ack":
                k["actions"].append(f"{act}:{'ok' if r.get('ok') else 'FAIL'}")
            elif st == "planner.provider_response":
                k["model"].append(f"{r.get('outcome')} headers={r.get('headers_ms')} first={r.get('first_token_ms')} "
                                  f"tokens={r.get('input_tokens')}/{r.get('output_tokens')} "
                                  f"finish={r.get('finish_reason')}"
                                  + (" (loopback: headers include prefill)" if r.get("loopback") else ""))
            elif st == "cancel":
                k["cancel"].append(f"{r.get('initiator')}/{r.get('reason')}")
        if st == "turn.start":
            t["start"] = [r["t_ms"], r.get("from", r.get("source"))]
        elif st == "stt.final":
            t["heard"].append(f"{r.get('from', r.get('source'))} {r.get('ms')}ms")
        elif st == "task.start":
            t["tasks"].append(f"task {r.get('task')} ({r.get('kind')})")
        elif st == "task.end":
            t["tasks"].append(f"task {r.get('task')} -> {r.get('status')}")
        elif st == "turn.refused":
            t["refused"].append(str(r.get("reason"))
                                + (f" (task {r['running_task']} of {r.get('running_turn')} running)"
                                   if r.get("running_task") is not None else ""))
        elif st == "route":
            t["route"].append(r.get("route") + (f":{r['intent']}" if r.get("intent") else ""))
        elif st == "action.dispatch":
            t["dispatch"].append(f"{act}:{r.get('verb')}@{r['t_ms']}ms frame_age={r.get('frame_age_ms')}")
        elif st == "action.ack":
            t["ack"].append(f"{act}:{'ok' if r.get('ok') else 'FAIL ' + str(r.get('error'))} via={r.get('via')} @{r['t_ms']}ms")
        elif st in ("approval.shown_requested", "approval.reply", "client.approval.received"):
            t["approval"].append(f"{st}@{r['t_ms']}ms {r.get('approved', '')}{r.get('overlay_visible', '')}")
        elif st in ("cancel", "client.halt", "cancel.requested"):
            t["cancel"].append(f"{st}:{r.get('initiator') or r.get('scope')}/{r.get('reason', '')}@{r['t_ms']}ms")
        elif st == "stuck":
            t["stuck"].append(f"waiting_for={r.get('waiting_for')} {r.get('waited_ms')}ms after {r.get('last_stage')}")
        elif st.startswith("speech."):
            t["speech"].append(f"{st} {r.get('played_ms') or r.get('generated_ms') or r.get('spoken_to') or ''}"
                               f"{(' dropped=' + str(r['dropped_ms'])) if r.get('dropped_ms') else ''}"
                               f"{(' reason=' + str(r['reason'])) if r.get('reason') else ''}")
        elif st.startswith("live.tool"):
            t["live"].append(f"{st} {r.get('tool', '')} ok={r.get('ok', '')} {r.get('note') or r.get('error') or ''}")
        elif st == "error":
            t["errors"].append(str(r.get("code")))
    lines = []
    for turn in order:
        t = turns[turn]
        head = f"turn {turn}"
        if t.get("start"):
            head += f" from {t['start'][1]} at {t['start'][0]} ms"
        lines.append(head)
        for k in ("heard", "route", "refused", "tasks", "dispatch", "ack", "approval", "live", "cancel", "stuck",
                  "speech", "errors"):
            if t.get(k):
                lines.append(f"  {k}: " + "; ".join(map(str, t[k][:12])))
    for task in task_order:
        k = tasks[task]
        head = f"task {task} of turn {k['start'][2] if k.get('start') else k.get('turn')}"
        if k.get("start"):
            head += f" ({k['start'][1]}) at {k['start'][0]} ms"
        lines.append(head)
        for key in ("actions", "model", "cancel"):
            if k.get(key):
                lines.append(f"  {key}: " + "; ".join(map(str, k[key][:12])))
        lines.append("  end: " + (k.get("end") or "NO task.end (still running when the trace ended?)"))
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--session", help="session id or a unique suffix of it (default: the latest)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("-o", "--out", help="write the merged JSONL here (default: stdout)")
    ap.add_argument("--keep-text", action="store_true", help="keep text already written by a synthetic-text session")
    ap.add_argument("--summary-only", action="store_true")
    a = ap.parse_args()
    found = sessions()
    if a.list:
        for sid, f in found[-20:]:
            print(sid, f)
        return
    if not found:
        sys.exit(f"no brain traces in {BRAIN_DIR}. Turn on Settings > Voice > Log voice diagnostics, "
                 "or create ~/Library/Application Support/Freefall/diagnostics.json with {\"enabled\": true}.")
    pick = [x for x in found if not a.session or x[0].endswith(a.session) or x[0] == a.session]
    if not pick:
        sys.exit(f"no session matching {a.session}")
    sid, f = pick[-1]
    rows = merge(sid, f, a.keep_text)
    if not a.summary_only:
        text = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
        if a.out:
            Path(a.out).write_text(text)
            print(f"wrote {len(rows)} records for {sid} to {a.out}", file=sys.stderr)
        else:
            sys.stdout.write(text)
    print(f"\n# session {sid} ({f.name}), {len(rows)} records\n" + summary(rows), file=sys.stderr)


if __name__ == "__main__":
    main()
