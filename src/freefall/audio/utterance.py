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
task and "yes, and then open Mail" is not an answer. Stop words can repeat
any number of times ("stop! stop! stop it!").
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


# [BLANK_AUDIO], [ Silence ], (coughs), (music), *laughs*, ♪ ... ♪, and the
# fullwidth brackets Japanese and Chinese engines use.
_TAGS = re.compile(r"\[[^\]]*\]|\([^)]*\)|（[^）]*）|［[^］]*］|【[^】]*】|\*[^*]*\*|[♪♫]+")

# The words a recognizer's annotations are made of. Any other bracketed group
# in a request is something the user said ("translate (hello)", "search for
# (2024) revenue", 'type "Call (212) 555-0147"') and stays in the request.
_TAG_WORDS = frozenset(
    """blank audio silence silent pause noise noises music laughs laughing laughter
    cough coughs coughing sigh sighs sighing applause clapping claps beep beeps static
    gunshot gunshots rustling shuffling unintelligible inaudible indistinct mumbling
    humming singing breathing typing ringing barking sound sounds playing
    音楽 雑音 拍手 無音 咳 笑い""".split()
)
_WORD = re.compile(r"[^\W_]+")  # a word, and BLANK_AUDIO as two


def _is_speech(text: str) -> bool:
    return any(unicodedata.category(ch)[0] in "LN" for ch in text)


def _drop_tag(m: re.Match) -> str:
    """" " for a recognizer's annotation, else the bracketed text itself.

    An annotation is short and names a sound: every word is a known one
    ("[BLANK_AUDIO]", "(coughs)"), or it is one or two words and one is known
    ("(upbeat music)"). A group with a digit is always kept ("(2024)"); an
    unknown annotation is kept too, as noise the planner can ignore, because
    a word dropped here is a word the user said."""
    text = m.group(0)
    words = _WORD.findall(text)
    if not words:
        return " "
    if any(ch.isdigit() for ch in text):
        return text
    known = [w for w in words if w.lower() in _TAG_WORDS]
    if len(known) == len(words) or (len(words) <= 2 and known):
        return " "
    return text


def clean_transcript(text: str) -> str:
    """The spoken words only; "" when the transcript holds nothing but tags.

    A transcript made only of bracketed groups is noise whatever they say
    ("(wind blowing)"), so nothing is planned for it."""
    text = text or ""
    if not _is_speech(_TAGS.sub(" ", text)):
        return ""
    return " ".join(_TAGS.sub(_drop_tag, text).split())


def _strip_tags(text: str) -> str:
    """Every bracketed group removed: a stop must still be heard as a stop
    when the recognizer adds an annotation it does not know ("stop (wind)")."""
    return " ".join(_TAGS.sub(" ", clean_transcript(text)).split())


def _norm(text: str) -> str:
    """Lower case, no punctuation except ' and -, no combining marks (Arabic
    short vowels, decomposed accents), no format characters (bidi marks, BOM),
    width-folded (fullwidth Latin, halfwidth katakana), single spaces."""
    s = unicodedata.normalize("NFKD", text.replace("’", "'").lower())
    s = "".join(
        " " if unicodedata.category(ch)[0] == "P" and ch not in "'-" else ch
        for ch in s
        if unicodedata.category(ch) not in ("Mn", "Cf")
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
    "停一下",
    "停一停",
    "先停一下",
    "停下来",
    "停下來",
    # Mandarin usually joins “please” to the verb without a space.
    "请停止",
    "請停止",
    "请停一下",
    "請停一下",
    "别动",
    "別動",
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
_STOP_MAX_WORDS = max(len(w.split()) for w in _STOP_WORDS)
_POLITE = r"hey|ok|okay|please|freefall|s'il te plait|por favor|bitte|من فضلك"
_LEAD = re.compile(rf"^(?:(?:{_POLITE})\s+)+")
_TRAIL = re.compile(rf"(?:\s+(?:{_POLITE}))+$")

# A Chinese or Japanese transcript can omit either pause in a repeated
# stop. Keep these whole utterances out of the list of repeatable words.
_JOINED_STOPS = {
    form
    for word in _STOP_WORDS
    if re.fullmatch(r"[\u3040-\u30ff\u4e00-\u9fff]+", word)
    for form in (word * 2, word * 3, f"{word} {word * 2}", f"{word * 2} {word}")
}


def is_stop(text: str) -> bool:
    s = _norm(_strip_tags(text))
    if s in _JOINED_STOPS:
        return True
    s = _TRAIL.sub("", _LEAD.sub("", s)).strip()
    # One stop phrase, or several in a row: people repeat themselves when the
    # agent does the wrong thing ("stop stop stop stop", "stop it! stop it!").
    # Every word must belong to a stop phrase, so "stop stop the music" is a task.
    words = s.split()
    ends = {0}  # word counts from the start that are stop phrases only
    for end in range(1, len(words) + 1):
        if any(
            end - n in ends and " ".join(words[end - n : end]) in _STOP_WORDS
            for n in range(1, min(end, _STOP_MAX_WORDS) + 1)
        ):
            ends.add(end)
    return bool(words) and len(words) in ends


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
