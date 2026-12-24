"""Where in the sound people speak, cut into pieces for the model."""

import numpy as np

from . import SAMPLE_RATE

# Whisper hears 30 s at a time, and a paragraph of the transcript has to stay readable.
LONGEST = 20.0
# A longer pause starts a new piece, so the model does not have to listen to it: it tends to invent words there.
PAUSE = 2.0


def join(speech: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Joins neighbouring stretches of speech while the piece stays short and the pause between them is small."""
    pieces: list[tuple[float, float]] = []
    for start, end in speech:
        if pieces and start - pieces[-1][1] <= PAUSE and end - pieces[-1][0] <= LONGEST:
            pieces[-1] = (pieces[-1][0], end)
        else:
            pieces.append((start, end))
    return pieces


def find(sound: np.ndarray) -> list[tuple[float, float]]:
    """Start and end in seconds of every piece of speech."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(
        # Below the default 0.5: words over laughter or music count, and a piece too many costs less than a lost line.
        threshold=0.35,
        min_speech_duration_ms=200,
        max_speech_duration_s=LONGEST,
        min_silence_duration_ms=300,
        speech_pad_ms=200,
    )
    return join([(s["start"] / SAMPLE_RATE, s["end"] / SAMPLE_RATE) for s in get_speech_timestamps(sound, options)])
