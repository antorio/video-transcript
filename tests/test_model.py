"""The real engine with the smallest Whisper. GitHub Actions runs it on Windows."""

import os

import httpx
import pytest

from video_transcript import audio, speech
from video_transcript.engine import Engine

pytestmark = pytest.mark.skipif(not os.environ.get("VIDEO_TRANSCRIPT_TEST_MODEL"), reason="needs a download and the model")

# "And so my fellow Americans, ask not what your country can do for you...", in the public domain.
SPEECH = "https://raw.githubusercontent.com/openai/whisper/v20240930/tests/jfk.flac"


@pytest.fixture(scope="module")
def engine(tmp_path_factory):
    made = Engine(tmp_path_factory.mktemp("data"))
    made.detect()
    made.load("tiny", lambda done, total: None)
    return made


def test_real_speech(engine, tmp_path):
    path = tmp_path / "jfk.flac"
    path.write_bytes(httpx.get(SPEECH, follow_redirects=True).raise_for_status().content)
    sound = audio.loudness(audio.decode(path))
    pieces = speech.find(sound)
    assert pieces and pieces[-1][1] <= len(sound) / 16000 + 0.5
    clips = [sound[round(a * 16000) : round(b * 16000)] for a, b in pieces]
    assert engine.language(clips) == "en"
    for temperature in (0.0, 0.2):
        found = engine.transcribe(clips, "en", "Kennedy", temperature)
        text = " ".join(s["text"] for attempt in found for s in attempt.segments).lower()
        assert "country" in text and "ask" in text
        for attempt, (a, b) in zip(found, pieces, strict=True):
            assert all(0 <= s["start"] <= s["end"] <= b - a + 0.01 for s in attempt.segments)
