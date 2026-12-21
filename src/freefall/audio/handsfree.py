"""Hands-free listening on this Mac: the open microphone cut into utterances.

With hands-free on (client event `handsfree.set`), the client keeps the
microphone open and streams PCM16 24 kHz (media kind 2) as Live does, but
nothing goes to a Live model: this segmenter finds each utterance and the
session hands it to the same path a push-to-talk recording takes
(Session.listen: transcribe with the speech model on this Mac, drop noise
tags, a stop word stops, anything else supersedes the user's running task
and starts). The session turns it on only when speech-to-text stays on this
Mac, so no audio leaves it.

  Segmenter.feed(pcm)   the utterances that ended in this audio (PCM16 bytes)
  Segmenter.drop()      forget the open utterance (Freefall started speaking)

Energy VAD (audio/vad.py, adaptive noise floor, noise escape) over fixed
20 ms frames, so timing does not depend on the client's chunk size:
speech opens after START_MS above the noise floor, the utterance ends after
END_MS of quiet or at MAX_S, and one with less than MIN_SPEECH_MS of voiced
audio (a click, a cough, a door) is dropped.

Echo: the session drops the open utterance and feeds nothing while the
client reports that Freefall is speaking (client.state `speaking`) and for
ECHO_TAIL_S after, so Freefall's own voice never becomes a request.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .vad import EnergyVAD, rms_dbfs

RATE = 24_000
FRAME_MS = 20
START_MS = 120  # voiced audio needed to open an utterance
END_MS = 700  # quiet that ends it
MAX_S = 30.0  # longest utterance; it ends there and is transcribed
MIN_SPEECH_MS = 300  # less voiced audio than this is not a request
ECHO_TAIL_S = 0.4  # after Freefall stops speaking, still not listening for this long


def _vad() -> EnergyVAD:
    return EnergyVAD(rate=RATE, start_ms=START_MS, hangover_ms=END_MS, max_utterance_s=MAX_S)


@dataclass
class Segment:
    pcm: bytes  # the utterance, a little audio before it included
    speech_s: float  # voiced audio in it
    total_s: float  # its length


@dataclass
class Segmenter:
    vad: EnergyVAD = field(default_factory=_vad)
    min_speech_ms: int = MIN_SPEECH_MS
    _rest: bytearray = field(default_factory=bytearray)
    _voiced_frames: int = 0  # voiced frames of the open utterance (or the run before one)
    dropped_short: int = 0  # utterances under min_speech_ms, for the record

    @property
    def frame_bytes(self) -> int:
        return RATE * FRAME_MS // 1000 * 2

    def feed(self, pcm: bytes) -> list[Segment]:
        self._rest.extend(pcm)
        n = self.frame_bytes
        out: list[Segment] = []
        while len(self._rest) >= n:
            frame = bytes(self._rest[:n])
            del self._rest[:n]
            seg = self._frame(frame)
            if seg is not None:
                out.append(seg)
        return out

    def _frame(self, frame: bytes) -> Segment | None:
        v = self.vad
        # The same test EnergyVAD.feed makes, before it moves the noise floor.
        voiced = rms_dbfs(frame) > max(v.min_db, v.noise_db + v.margin_db)
        was_active = v.active
        if was_active:
            self._voiced_frames += voiced
        else:
            self._voiced_frames = self._voiced_frames + 1 if voiced else 0
        for ev in v.feed(frame, emit_speech=False):
            if ev.kind != "end":
                continue
            speech_ms = self._voiced_frames * FRAME_MS
            self._voiced_frames = 0
            if speech_ms < self.min_speech_ms:
                self.dropped_short += 1
                return None
            return Segment(ev.pcm, speech_ms / 1000, len(ev.pcm) / 2 / RATE)
        return None

    @property
    def open(self) -> bool:
        return self.vad.active

    def drop(self) -> None:
        """Forget the open utterance and the audio waiting for a full frame."""
        self.vad.drop()
        self._rest.clear()
        self._voiced_frames = 0
