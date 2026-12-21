"""Opt-in flight recorder for one app session: where a request went and where it stopped.

Off by default. On when any of these holds:
  * the environment has FREEFALL_DIAG=1 (CLI and hand-started brains),
  * the file ~/Library/Application Support/Freefall/diagnostics.json exists
    with {"enabled": true} (app-started brains, which do not inherit a shell),
  * the client reports `voice_diagnostics: true` in client.state (the Mac
    app's Settings > Voice > Log voice diagnostics).

Each line is one JSON object:
  m      monotonic seconds (time.monotonic, the same clock the Mac client's
         ProcessInfo.systemUptime and the e2e observer use)
  wall   wall-clock ISO time, for matching to a human's memory of the session
  sid    session id, turn: turn id (t1, t2, ...), act: action id (= cmd_id)
  task   the task that owns an action, gate, approval or planner event
         (Session.current when it happened); `turn` on those is the turn
         that started that task, not the newest turn
  stage  what happened, fields: details

Every task ends in one `task.end` (status, reason, turns, commands, who
stopped it); a turn that started no task has a `turn.refused` with why
(busy: which task and turn held it). Each accepted utterance has one
`stt.final` (source early|full|on_device).

`planner.provider_request` has the request size; `planner.provider_response`
the times to response headers and first token, usage and finish reason. For
a model server on this computer (Ollama, LM Studio) the headers come after
model load and prompt prefill, so `headers_ms` is not network time there
(`loopback: true`; Ollama has answered headers only after 21 s of prefill).

The tap sits on Session.receive/emit/request, so every turn, command,
confirmation, result and Live event is seen without touching the planners.
It never writes keys, cookies, raw audio, screenshots or element contents:
text (transcripts, typed lines, summaries) is reduced to its length and a
short hash unless the opt-in "text": true is also set, which is meant for
synthetic test sessions only.

A watchdog emits one `stuck` snapshot per stall: the last completed stage,
what is awaited (provider, approval, executor acknowledgement, AX query),
for how long, and the outstanding action ids.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime as _dt
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

# (session id, turn) while a coroutine works for an older turn (Diag.for_turn).
_TURN: contextvars.ContextVar[tuple[str, str | None] | None] = contextvars.ContextVar("freefall_diag_turn", default=None)
STUCK_AFTER_S = float(os.environ.get("FREEFALL_DIAG_STUCK_S", "6"))
# An approval waits on the user, not on Freefall: it counts as stuck only past
# the pill's default countdown (30 s), so a person thinking for 7 s is not
# logged as a stall (final sanity run: four "stuck" records, all approvals).
APPROVAL_STUCK_S = float(os.environ.get("FREEFALL_DIAG_APPROVAL_STUCK_S", "35"))
MEDIA_SUMMARY_S = 5.0
_SETTINGS = Path.home() / "Library/Application Support/Freefall/diagnostics.json"
# Characters kept of each text field when "text": true: enough for a whole
# typed message or model reply, so a session can be tuned from its trace.
TEXT_LIMIT = 4000

# The verb of a command line, never its arguments: `type hello` -> `type`.
_VERB = re.compile(r"^\s*([a-z_]+)")
# Stages tagged with the task that owns them (and that task's turn).
_OWNED = ("action.", "gate.", "approval.", "planner.", "request.", "task.")
_KEY_LIKE = re.compile(r"(sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}|ya29\.[0-9A-Za-z_-]+|Bearer\s+\S+)")


def log_dir() -> Path:
    override = os.environ.get("FREEFALL_DIAG_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library/Logs/Freefall/trace"
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "Freefall" / "trace"


def settings() -> dict:
    env = os.environ.get("FREEFALL_DIAG")
    out: dict = {}
    with contextlib.suppress(OSError, ValueError):
        raw = json.loads(_SETTINGS.read_text())
        if isinstance(raw, dict):
            out = raw
    if env is not None:
        out["enabled"] = env.strip() not in ("", "0", "false", "off")
    if os.environ.get("FREEFALL_DIAG_TEXT") == "1":
        out["text"] = True
    return out


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:8]


_HTTP_STATUS = re.compile(r"\b([45]\d\d)\b")


def error_category(exc: BaseException) -> str:
    """The kind of a provider failure, never its text: timeout, connect,
    rate_limit, auth, http_5xx, http_4xx, no_text, invalid_reply, cancelled, other."""
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if isinstance(exc, TimeoutError) or "timeout" in name or "timed out" in text:
        return "timeout"
    if "connect" in name or "connection" in text or "refused" in text:
        return "connect"
    status = _HTTP_STATUS.search(text)
    code = int(status.group(1)) if status else 0
    if code == 429 or "rate limit" in text or "quota" in text:
        return "rate_limit"
    if code in (401, 403) or "api key" in text or "unauthorized" in text:
        return "auth"
    if code >= 500 or "overloaded" in text:
        return "http_5xx"
    if code >= 400:
        return "http_4xx"
    if "no text" in text:
        return "no_text"
    if "invalid" in text or "parse" in text:
        return "invalid_reply"
    return "other"


class Diag:
    def __init__(self, session_id: str):
        self.sid = session_id
        cfg = settings()
        self.enabled = bool(cfg.get("enabled"))
        self.text = bool(cfg.get("text"))
        self.path: Path | None = None
        self._fh = None
        self.turn_seq = 0
        self.turn: str | None = None
        self.turn_t: float | None = None
        self.turn_source: str | None = None
        self.last_stage: tuple[str, float] | None = None
        self.pending: dict[str, dict] = {}
        self.cmd_turn: dict[str, str] = {}  # cmd_id -> turn of the task that issued it
        self.cmd_task: dict[str, Any] = {}  # cmd_id -> task that issued it
        self.task_turn: dict[Any, str | None] = {}  # task id -> turn that started it
        self._task_t: dict[Any, float] = {}
        self._ended: set = set()
        self.confirm_act: dict[str, str] = {}  # confirm_id -> cmd_id it asks about
        self.stuck_reported: set = set()
        self.media = {"frames": 0, "frame_bytes": 0, "audio_bytes": 0, "agent_audio_bytes": 0, "agent_chunks": 0}
        self._media_t = time.monotonic()
        self._agent_audio_turn = 0  # agent PCM bytes since the agent last started speaking
        self._watch: asyncio.Task | None = None
        self.job_running = lambda: False
        self.status = lambda: ""
        self.task_of = lambda: None  # the session's running task id (Session.current)

    # ------------------------------------------------------------- switching
    def enable(self, why: str) -> None:
        if self.enabled and self._fh:
            return
        self.enabled = True
        self._open()
        self.ev("diag.enabled", reason=why, text=self.text)

    def _open(self) -> None:
        if self._fh or not self.enabled:
            return
        try:
            d = log_dir()
            d.mkdir(mode=0o700, parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            self.path = d / f"{stamp}-{self.sid[-12:]}.jsonl"
            fd = os.open(self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY, 0o600)
            self._fh = os.fdopen(fd, "a", encoding="utf-8")
        except OSError:
            self.enabled = False

    def start_watchdog(self) -> None:
        if self._watch is None:
            with contextlib.suppress(RuntimeError):
                self._watch = asyncio.get_running_loop().create_task(self._watchdog())

    def close(self) -> None:
        if self._watch:
            self._watch.cancel()
            self._watch = None
        if self._fh:
            self.ev("session.closed")
            self._fh.close()
            self._fh = None

    # ---------------------------------------------------------------- writing
    def red(self, text: Any) -> Any:
        """Text as written only in a synthetic-text session, else length and hash."""
        if not isinstance(text, str):
            return text
        text = _KEY_LIKE.sub("[key]", text)
        if self.text:
            return text[:TEXT_LIMIT]
        return {"chars": len(text), "h": digest(text)}

    def ev(self, stage: str, act: str | None = None, task: Any = None, **fields: Any) -> None:
        if not self.enabled:
            return
        self._open()
        if not self._fh:
            return
        now = time.monotonic()
        turn = self._override() or self.turn
        if stage.startswith(_OWNED):
            task, turn = self._owner(act, task, turn)
        rec = {
            "m": round(now, 4),
            "wall": _dt.datetime.now().isoformat(timespec="milliseconds"),
            "sid": self.sid,
            "turn": turn,
            "stage": stage,
        }
        if act:
            rec["act"] = act
        if task is not None:
            rec["task"] = task
        rec.update({k: v for k, v in fields.items() if v is not None})
        try:
            self._fh.write(json.dumps(rec, default=str, ensure_ascii=False) + "\n")
            self._fh.flush()
        except (OSError, ValueError):
            return
        if not stage.startswith(("media.", "stuck", "client.state")):
            self.last_stage = (stage, now)

    def _owner(self, act: str | None, task: Any, turn: str | None) -> tuple[Any, str | None]:
        """The task that owns an action and that task's turn: an action seen
        before keeps its owner; otherwise the given task, else the session's
        running task (a Live act outside a task keeps the newest turn)."""
        if act and act in self.cmd_turn:
            return self.cmd_task.get(act), self.cmd_turn[act]
        if task is None:
            with contextlib.suppress(Exception):
                task = self.task_of()
        if task is not None:
            turn = self.task_turn.get(task, turn)
        if act:
            self.cmd_turn[act] = turn
            if task is not None:
                self.cmd_task[act] = task
        return task, turn

    def _override(self) -> str | None:
        held = _TURN.get()
        return held[1] if held and held[0] == self.sid else None

    @contextlib.contextmanager
    def for_turn(self, turn: str | None):
        """Events (and tasks started) inside belong to `turn`, not the newest
        turn: a push to talk transcribed while another turn arrived. Held in a
        ContextVar, so it applies to this coroutine and the tasks it creates,
        never to other coroutines running meanwhile (review)."""
        token = _TURN.set((self.sid, turn))
        try:
            yield
        finally:
            _TURN.reset(token)

    def task_started(self, task: Any, kind: str, **fields: Any) -> None:
        if not self.enabled:
            return
        self.task_turn[task] = self._override() or self.turn
        self._task_t[task] = time.monotonic()
        self._ended.discard(task)
        self.ev("task.start", task=task, kind=kind, **fields)

    def task_ended(self, task: Any, status: str, reason: Any = None, *, turns: int | None = None,
                   commands: int | None = None, stopped_by: str | None = None) -> None:
        """One terminal record per task run: done, stuck, error, stopped,
        superseded, timeout... with who stopped it."""
        if not self.enabled or task is None or task in self._ended:
            return
        self._ended.add(task)
        t0 = self._task_t.get(task)
        # A fixed code (superseded_by_new_request, spoken_stop) is not user text: keep it readable.
        code = isinstance(reason, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,60}", reason) is not None
        self.ev("task.end", task=task, status=status, reason=(reason if code else self.red(reason)) if reason else None,
                turns=turns,
                commands=commands, stopped_by=stopped_by,
                ms=round((time.monotonic() - t0) * 1000) if t0 is not None else None)

    def refused(self, reason: str, **fields: Any) -> None:
        """This turn started no task: why (busy names the task and turn that held it)."""
        running = fields.pop("running_task", None)
        if running is not None:
            fields["running_task"] = running
            fields["running_turn"] = self.task_turn.get(running)
        self.ev("turn.refused", reason=reason, **fields)

    def new_turn(self, source: str, **fields: Any) -> str:
        self.turn_seq += 1
        self.turn = f"t{self.turn_seq}"
        self.turn_t = time.monotonic()
        self.turn_source = source
        self.ev("turn.start", source=source, **fields)
        return self.turn

    # ------------------------------------------------------------ the tap
    def inbound(self, kind: str, d: dict) -> None:
        if not self.enabled:
            if kind == "client.state" and d.get("voice_diagnostics") is True:
                self.enable("client voice_diagnostics")
            if not self.enabled:
                return
        match kind:
            case "media.frame.meta":
                return
            case "input.audio.end":
                self.new_turn(
                    "push_to_talk",
                    audio_bytes=self.media["audio_bytes"],
                    audio_ms=round(self.media["audio_bytes"] / 48, 1),  # PCM16 24 kHz mono
                )
                self.media["audio_bytes"] = 0
            case "input.text.append":
                spoken = d.get("spoken") is True
                if spoken:
                    self.new_turn("on_device_transcript", text=self.red(d.get("text")))
                else:
                    self.new_turn("replay" if d.get("replay") else "typed", text=self.red(d.get("text")))
            case "client.state":
                focus = d.get("ax_focus")
                summary = {
                    "front": d.get("frontmost_bundle") or d.get("frontmost_app"),
                    "focus_role": focus.get("role") if isinstance(focus, dict) else None,
                    "frames_held": d.get("frames_held"),
                    "held": d.get("held") or None,
                    "speaking": d.get("speaking") or None,
                }
                key = json.dumps(summary, sort_keys=True, default=str)
                if key != getattr(self, "_last_state", None):
                    self._last_state = key
                    self.ev("client.state", **summary)
            case "computer.command.results":
                for r in d.get("results", []):
                    if not isinstance(r, dict):
                        continue
                    cmd = r.get("cmd_id")
                    err = r.get("error")
                    obs = r.get("observed") if isinstance(r.get("observed"), dict) else {}
                    self.ev(
                        "action.ack",
                        act=cmd,
                        ok=r.get("ok"),
                        via=r.get("via"),
                        error=(err.split(":")[0][:60] if isinstance(err, str) else None),
                        client_at=r.get("at"),
                        observed={k: v for k, v in obs.items() if k.startswith(("scroll", "focus", "open", "verified"))}
                        or None,
                        waited_ms=self._waited(cmd),
                    )
            case "confirm.reply":
                self.ev("approval.reply", act=self.confirm_act.get(d.get("confirm_id")), confirm=d.get("confirm_id"),
                        approved=d.get("approved"), source="client", waited_ms=self._waited(d.get("confirm_id")))
            case "computer.input.nack":
                self.ev("cancel.requested", initiator="client_input", scope=d.get("scope"))
            case "handsfree.set":
                self.ev("client.handsfree.set", on=d.get("on"))
            case "live.start" | "live.stop" | "task.activate" | "task.dismiss" | "task.finish" | "answer.insert":
                self.ev("client." + kind, provider=d.get("provider"), task=d.get("task_id"))
            case "ax.result":
                self.ev("ax.result", query=d.get("query_id"), waited_ms=self._waited(d.get("query_id")))
            case "ax.elements":
                rows = d.get("elements") or d.get("rows")
                self.ev("ax.table", seq=d.get("seq") or d.get("frame_seq"),
                        rows=len(rows) if isinstance(rows, list) else None)

    def media_in(self, kind: int, size: int) -> None:
        if not self.enabled:
            return
        if kind == 2:  # PCM16 audio from the microphone
            self.media["audio_bytes"] += size
            self.media["audio_window"] = self.media.get("audio_window", 0) + size
        else:
            self.media["frames"] += 1
            self.media["frame_bytes"] += size
        self._media_summary()

    def media_out(self, kind: int, size: int) -> None:
        if not self.enabled:
            return
        if kind == 3:  # model voice
            if self._agent_audio_turn == 0:
                self.ev("speech.generated.first_chunk", bytes=size)
            self._agent_audio_turn += size
            self.media["agent_audio_bytes"] += size
            self.media["agent_chunks"] += 1

    def _media_summary(self) -> None:
        now = time.monotonic()
        if now - self._media_t >= MEDIA_SUMMARY_S:
            self.ev("media.summary", window_s=round(now - self._media_t, 2), frames=self.media["frames"],
                    frame_kb=round(self.media["frame_bytes"] / 1024),
                    mic_audio_ms=round(self.media.get("audio_window", 0) / 48))
            self.media["frames"] = self.media["frame_bytes"] = self.media["audio_window"] = 0
            self._media_t = now

    def outbound(self, kind: str, d: dict, ring=None, clock=None) -> None:
        if not self.enabled:
            return
        match kind:
            case "computer.commands":
                for item in d.get("cmds", []):
                    cmd = item.get("cmd_id")
                    frame_age = None
                    meta = {}
                    if ring is not None and clock is not None:
                        for f in ring.latest(64):
                            if f.seq == item.get("frame_seq"):
                                frame_age = round((clock.now() - f.t) * 1000)
                                meta = {k: f.meta.get(k) for k in ("display", "scale") if f.meta.get(k) is not None}
                                meta["frame_px"] = [f.width, f.height]
                                break
                    line = item.get("line") or ""
                    m = _VERB.match(line)
                    self.ev(
                        "action.dispatch",
                        act=cmd,
                        verb=m.group(1) if m else None,
                        line=self.red(line) if not self.text else line[:200],
                        mode=item.get("mode"),
                        target_px=item.get("target"),
                        element=item.get("element"),
                        ax_only=item.get("ax_only"),
                        frame_seq=item.get("frame_seq"),
                        frame_age_ms=frame_age,
                        ms_since_turn=round((time.monotonic() - self.turn_t) * 1000) if self.turn_t else None,
                        **meta,
                    )
            case "confirm.request":
                if d.get("confirm_id") and d.get("cmd_id"):
                    self.confirm_act[d["confirm_id"]] = d["cmd_id"]
                self.ev("approval.shown_requested", act=d.get("cmd_id"), confirm=d.get("confirm_id"),
                        summary=self.red(d.get("summary")), countdown_s=d.get("countdown_s"))
            case "computer.safety.started":
                self.ev("gate.started", act=d.get("cmd_id"), preview_px=d.get("target"))
            case "computer.safety.finished":
                self.ev("gate.finished", act=d.get("cmd_id"), outcome=d.get("outcome"), risk=d.get("risk"),
                        rule=self.red(d.get("reason")) if d.get("reason") else None, withdrawn=d.get("withdrawn"))
            case "computer.label.updated":
                self.ev("label", label=d.get("label"))
            case "error":
                self.ev("error", code=d.get("code"), message=self.red(d.get("message")))
            case "live.transcript":
                role = d.get("role")
                final = d.get("final") is True
                if role == "user":
                    self.ev("transcript.user", final=final, text=self.red(d.get("text")))
                    if final:
                        self.new_turn("live_speech", text=self.red(d.get("text")))
                else:
                    if final:
                        self.ev("transcript.agent.final", text=self.red(d.get("text")))
            case "live.activity":
                who, active = d.get("who"), d.get("active")
                if who == "agent" and active is False:
                    self.ev("speech.generated.end", generated_ms=round(self._agent_audio_turn / 48),
                            interrupted=d.get("interrupted"))
                    self._agent_audio_turn = 0
                else:
                    self.ev("vad", who=who, active=active, interrupted=d.get("interrupted"))
            case "live.diagnostic":
                self.ev("live." + str(d.get("stage")), **{k: v for k, v in d.items() if k != "stage" and k != "text"})
            case "live.state":
                self.ev("live.state", on=d.get("on"), provider=d.get("provider"),
                        error=self.red(d.get("error")) if d.get("error") else None)
            case "clock.report":
                self.ev("action.timing", act=d.get("cmd_id"), **{k: d.get(k) for k in
                                                                  ("obs", "net", "inf", "line", "disp", "app", "fb")})
            case "say":
                self.ev("say", text=self.red(d.get("text")))
            case "task.updated":
                for t in d.get("tasks", [])[:4] if isinstance(d.get("tasks"), list) else []:
                    if isinstance(t, dict) and t.get("active"):
                        self.ev("task", id=t.get("id"), status=t.get("status"))
            case "session.created":
                self.ev("session.created", provider=d.get("provider"), decider=d.get("decider"), stt=d.get("stt"),
                        voice_local=d.get("voice_local"))

    # ------------------------------------------------------ request tracking
    def request_started(self, key: str, kind: str, data: dict) -> None:
        if not self.enabled:
            return
        self.pending[key] = {"kind": kind, "t": time.monotonic(), "turn": self.turn, "cmd": data.get("cmd_id")}

    def request_finished(self, key: str, outcome: str) -> None:
        p = self.pending.pop(key, None)
        if p and self.enabled and outcome == "timeout":
            self.ev("request.timeout", act=p.get("cmd"), kind=p["kind"], key=key[:16],
                    waited_ms=round((time.monotonic() - p["t"]) * 1000))

    def _waited(self, key) -> int | None:
        p = self.pending.get(key) if isinstance(key, str) else None
        return round((time.monotonic() - p["t"]) * 1000) if p else None

    def cancel(self, initiator: str, reason: str, **fields: Any) -> None:
        running = None
        with contextlib.suppress(Exception):
            running = self.task_of()
        self.ev("cancel", task=running, initiator=initiator, reason=reason,
                outstanding=[{"kind": p["kind"], "act": p.get("cmd")} for p in self.pending.values()] or None,
                **fields)

    # ---------------------------------------------------------- watchdog
    def snapshot(self) -> dict:
        now = time.monotonic()
        waiting = None
        if self.pending:
            key, p = min(self.pending.items(), key=lambda kv: kv[1]["t"])
            waiting = {
                "confirm.request": "approval",
                "computer.commands": "executor_ack",
                "ax.query": "ax_query",
            }.get(p["kind"], p["kind"])
            waited = now - p["t"]
        elif self.job_running():
            waiting = "provider_or_planner"
            waited = now - (self.last_stage[1] if self.last_stage else now)
        else:
            return {}
        return {
            "waiting_for": waiting,
            "waited_ms": round(waited * 1000),
            "last_stage": self.last_stage[0] if self.last_stage else None,
            "last_stage_ms_ago": round((now - self.last_stage[1]) * 1000) if self.last_stage else None,
            "outstanding": [{"kind": p["kind"], "act": p.get("cmd"), "age_ms": round((now - p["t"]) * 1000)}
                            for p in self.pending.values()],
            "status_label": self.status(),
        }

    @staticmethod
    def stalled(snap: dict) -> bool:
        limit = APPROVAL_STUCK_S if snap.get("waiting_for") == "approval" else STUCK_AFTER_S
        return snap["waited_ms"] >= limit * 1000

    async def _watchdog(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            if not self.enabled:
                continue
            snap = self.snapshot()
            if not snap or not self.stalled(snap):
                continue
            key = (self.turn, snap["waiting_for"], snap["last_stage"])
            if key in self.stuck_reported:
                continue
            self.stuck_reported.add(key)
            self.ev("stuck", **snap)
