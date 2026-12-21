"""What a push-to-talk recording asks for, before anything is planned.

  heard_speech(pcm, rate)   False for silence: nothing is transcribed (or sent
                            to a cloud speech service) for a recording without
                            a single loud enough moment
  clean_transcript(text)    drops the non-speech tags speech-to-text writes for
                            noise ("[BLANK_AUDIO]", "(coughing)", "[gunshot]", "♪")
  is_stop(text)             True when the whole utterance is a stop word
                            ("stop", "arrête", "توقف" ...): the session stops
                            the running task instead of starting a new one
  confirm_answer(text)      True for a spoken "yes" ("yes", "go ahead", "do
                            it"), False for a spoken "no" ("no", "cancel",
                            "stop"), None for anything else: while an approval
                            waits, the session answers it with this
                            (Session.voice_answer)
  bare_answer(text)         True for any short reply word with nothing to
                            do on its own ("yes", "no", "ok", "sure"): just
                            after an approval closed, the session ignores it
                            instead of starting a task named "yes"

Stop words and answers are whole utterances only, so "stop the timer" stays a
task and "yes, and then open Mail" is not an answer.
"""

from __future__ import annotations

import re
import unicodedata

from .vad import rms_dbfs

# Quieter than this in every 30 ms window: digital or near silence. Far below
# speech from any microphone (about -40 to -15 dBFS), so a quiet speaker
# still gets through; a noisy room does too and is left to the transcript check.
SILENCE_DBFS = -55.0
_WINDOW_S = 0.03


def heard_speech(pcm: bytes, rate: int) -> bool:
    step = max(2, int(rate * _WINDOW_S) * 2)
    return any(rms_dbfs(pcm[i : i + step]) > SILENCE_DBFS for i in range(0, len(pcm), step))


# [BLANK_AUDIO], [ Silence ], (coughs), (music), *laughs*, ♪ ... ♪
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|[♪♫]+")


def clean_transcript(text: str) -> str:
    """The spoken words only; "" when the transcript holds nothing but noise tags."""
    words = _TAGS.sub(" ", text or "")
    if not any(unicodedata.category(ch)[0] in "LN" for ch in words):
        return ""
    return " ".join(words.split())


def _norm(text: str) -> str:
    """Lower case, no punctuation except ' and -, no combining marks (Arabic
    short vowels, decomposed accents), single spaces."""
    s = unicodedata.normalize("NFD", text.replace("’", "'").lower())
    s = "".join(
        " " if unicodedata.category(ch)[0] == "P" and ch not in "'-" else ch
        for ch in s
        if unicodedata.category(ch) != "Mn"
    )
    return " ".join(s.split()).strip(" '-")


_STOP_WORDS = {
    # English
    "stop",
    "stop it",
    "stop now",
    "stop that",
    "stop stop",
    "cancel",
    "cancel that",
    "cancel it",
    "abort",
    "halt",
    "never mind",
    "nevermind",
    "freeze",
    # French
    "arrête",
    "arrete",
    "arrêtez",
    "arretez",
    "arrête-toi",
    "arrête toi",
    "arrête ça",
    "stoppe",
    "annule",
    "annuler",
    # Spanish, Portuguese
    "para",
    "pare",
    "detente",
    "alto",
    "cancela",
    "basta",
    "parar",
    # German
    "stopp",
    "abbrechen",
    "aufhören",
    "hör auf",
    # Arabic (with and without the article and hamza forms)
    "توقف",
    "وقف",
    "قف",
    "أوقف",
    "اوقف",
    "كفى",
    "إلغاء",
    "الغاء",
    "ألغ",
    "الغ",
    # Hindi, Chinese, Japanese, Korean, Russian
    "रुको",
    "बंद करो",
    "रुक जाओ",
    "停",
    "停止",
    "停下",
    "别动",
    "取消",
    "止めて",
    "やめて",
    "ストップ",
    "止まれ",
    "멈춰",
    "그만",
    "정지",
    "стоп",
    "остановись",
    "хватит",
    "отмена",
}
_STOP_WORDS = {_norm(w) for w in _STOP_WORDS}
_POLITE = r"hey|ok|okay|please|freefall|s'il te plait|por favor|bitte|من فضلك"
_LEAD = re.compile(rf"^(?:(?:{_POLITE})\s+)+")
_TRAIL = re.compile(rf"(?:\s+(?:{_POLITE}))+$")


def is_stop(text: str) -> bool:
    s = _norm(clean_transcript(text))
    s = _TRAIL.sub("", _LEAD.sub("", s)).strip()
    if s in _STOP_WORDS:
        return True
    # "stop, stop" / "arrête arrête"
    parts = s.split()
    return len(parts) in (2, 3) and len(set(parts)) == 1 and parts[0] in _STOP_WORDS


# Spoken answers to a waiting approval (the pill). Whole utterances only, after
# the polite words and fillers around them are dropped. Kept small and
# explicit on purpose: an approval lets a risky line run, so only words that
# mean nothing but "yes" count. A bare "ok" does not (it is also how people
# acknowledge what they just heard).
_APPROVE_WORDS = {
    "yes",
    "yeah",
    "yep",
    "yup",
    "yes please",
    "yes do it",
    "yes go ahead",
    "yeah do it",
    "yeah go ahead",
    "approve",
    "approved",
    "approve it",
    "i approve",
    "do it",
    "go ahead",
    "go for it",
    "confirm",
    "confirmed",
    "confirm it",
    "sure",
    "sure go ahead",
}
_DECLINE_WORDS = {
    "no",
    "nope",
    "nah",
    "no thanks",
    "no thank you",
    "no don't",
    "no do not",
    "cancel",
    "don't",
    "do not",
    "don't do it",
    "do not do it",
    "decline",
    "declined",
    "deny",
    "stop",
}
_APPROVE_WORDS = {_norm(w) for w in _APPROVE_WORDS}
_DECLINE_WORDS = {_norm(w) for w in _DECLINE_WORDS}
_FILLER = rf"{_POLITE}|um+|uh+|uhm|erm|er|hmm+|well"
_ANSWER_LEAD = re.compile(rf"^(?:(?:{_FILLER})\s+)+")
_ANSWER_TRAIL = re.compile(rf"(?:\s+(?:{_FILLER}))+$")


# Reply words that mean nothing on their own: after an approval closed they
# answer nothing (Session.voice_answer), and are never a task.
_BARE_WORDS = {
    "ok",
    "okay",
    "ok then",
    "okay then",
    "alright",
    "all right",
    "fine",
    "right",
    "correct",
    "sure thing",
    "of course",
    "thanks",
    "thank you",
}
_BARE_WORDS = {_norm(w) for w in _BARE_WORDS}


def _answer_core(text: str) -> str:
    """The utterance without fillers around it, a repeat ("yes yes") as one word."""
    s = _norm(clean_transcript(text))
    s = _ANSWER_TRAIL.sub("", _ANSWER_LEAD.sub("", s)).strip()
    # "yes yes", "no, no, no"
    parts = s.split()
    if len(parts) in (2, 3) and len(set(parts)) == 1:
        s = parts[0]
    return s


def bare_answer(text: str) -> bool:
    """True when the whole utterance is only a reply word: an answer
    (confirm_answer) or an acknowledgement ("ok", "sure thing", "thanks")."""
    return confirm_answer(text) is not None or _answer_core(text) in _BARE_WORDS


def confirm_answer(text: str) -> bool | None:
    """True: the whole utterance approves ("yes", "go ahead", "ok, do it").
    False: it declines ("no", "nope", "don't", or any stop word: "stop",
    "cancel", "arrête"). None: anything else, which is not an answer."""
    s = _answer_core(text)
    if not s:
        return None
    if s in _APPROVE_WORDS:
        return True
    if s in _DECLINE_WORDS or is_stop(text):
        return False
    return None
