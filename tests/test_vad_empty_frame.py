from freefall.audio.vad import EnergyVAD


def test_empty_frame_does_not_reset_speech_onset_or_repeat_partial():
    vad = EnergyVAD(rate=1000, start_ms=20)
    pcm = b"\x00\x20" * 10

    assert vad.feed(pcm) == []
    assert vad.feed(b"") == []
    (start,) = vad.feed(pcm)
    assert (start.kind, start.t) == ("start", 0.02)
    assert vad.feed(b"") == []
    (end,) = vad.flush()
    assert end.pcm == pcm * 2


def test_short_frames_keep_the_entire_speech_onset():
    """Upstream #226: 5 ms blocks need 18 voiced frames to open; none of them is dropped."""
    vad = EnergyVAD(rate=1000)
    chunks = [bytes((sample, 32)) * 5 for sample in range(18)]
    for chunk in chunks[:-1]:
        assert vad.feed(chunk) == []
    (start,) = vad.feed(chunks[-1])
    assert (start.kind, start.t) == ("start", 0.09)
    (end,) = vad.flush()
    assert end.pcm == b"".join(chunks)
